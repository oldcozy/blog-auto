"""안내가 말하는 [버튼]이 그 화면에 정말 있는가(이슈 #198).

화면(tsx)의 안내·확인 창과 서버의 거절 까닭·error·note가 "[이름]을 눌러 주세요"라고 할 때, 그 이름의 버튼이 지금 볼 수 있는 곳에 있어야 한다.
CI의 백엔드 시험에는 node가 없어서 화면을 그리지 않고 이렇게 견준다.

1. BUTTONS: 어느 탭에 어느 버튼이 어떤 때 있는지. 조건은 tsx의 조건을 옮긴 것이고, pins가 tsx에 그 줄이 그대로 있는지 본다
   (버튼 이름이나 조건을 바꾸면 이 표도 고쳐야 시험이 통과한다).
2. walk: 편을 처음부터 끝까지 데려가며 상태마다(하는 중·실패·사람 확인·완성·되돌아온 뒤) 진짜 응답을 모은다. 느낌 × 분위기마다 한 번씩.
3. 상태마다 화면 안내(SAYS), 응답에 든 글, 그 상태에서 모든 버튼을 눌러 본 거절 까닭, 서버가 남기는 까닭(LEFT)을 읽어 길이 있는지 본다.
   길 = 지금 탭에 있다 / 글이 말한 탭에 있다 / 앞에 말한 버튼을 누른 뒤에 있다 / "끝나면·승인하면"처럼 나중이라고 말했고 나중 상태에 있다."""

import ast
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pytest
from sqlalchemy import delete, insert, select

from app import models as M
from app import users, worker
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import jobs
from tests.test_muse_feed import make_token
from tests.test_shortform_doll import _env as _doll_env  # noqa: F401
from tests.test_shortform_doll import _finish as finish
from tests.test_shortform_doll import _get as get
from tests.test_shortform_doll import _make as make
from tests.test_shortform_doll import _pump as pump
from tests.test_shortform_doll import claude, client, program, renders  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
SCREENS = ROOT / "frontend" / "app" / "shortform"
SERVER = ROOT / "backend" / "app" / "shortform"
NAME = re.compile(r"\[\s*(?=[^\]]*[가-힣])([가-힣A-Z][가-힣A-Za-z0-9 ·]{0,40}?)\s*\]")
TABS = ("topic", "script", "visual", "video", "share")
STAGE = {"assets_queued": "visual", "assets_working": "visual", "voice_wait": "visual", "voice_queued": "visual", "voice_working": "visual",
         "render_queued": "video", "rendering": "video", "final_review": "video", "approved": "share"}


# ---------- 화면의 조건(tsx를 옮긴 것) ----------

def stage(sf: dict) -> str:
    if sf["status"] == "cancelled":
        return "video" if sf["has_video"] else "visual" if sf["script_approved_at"] else "script"
    return STAGE.get(sf["status"], "topic" if sf["status"].startswith("topic") else "script")


def is_doll(sf: dict) -> bool:
    return bool((sf["motion"] or {}).get("doll"))


def absurd(sf: dict) -> bool:
    return sf["script_mood"] == "absurd"


def review(sf: dict) -> bool:
    return sf["status"] == "script_review"


def unfilled(sf: dict) -> bool:
    """붙여 넣은 대본(#211)에 그림 지시를 아직 못 채웠다: 승인 대신 [다시 하기]."""
    return bool(sf["pasted"]) and not sf["pasted"]["filled"]


def picking(sf: dict) -> bool:
    return sf["status"] == "voice_wait"


def watching(sf: dict) -> bool:
    return sf["status"] == "final_review"


def research(sf: dict) -> bool:
    return not sf["rewriting"] and sf["status"] in ("script_review", "voice_wait", "final_review", "approved") and bool(sf["scenes"])


def rewritable(sf: dict) -> bool:
    return research(sf) and sf["status"] != "approved" and (absurd(sf) or bool(sf["research"].get("claims")))


def own(sf: dict, visual: dict) -> bool:
    return is_doll(sf) and visual["asset_id"] is not None and visual["asset_kind"] != "doll"


def scene(test: Callable[[dict, dict], bool]) -> Callable[[dict], bool]:
    return lambda sf: any(test(sf, visual) for visual in sf["visuals"])


def redrawable(sf: dict) -> bool:
    return any(a["ai_generated"] and a["status"] in ("done", "failed") for a in sf["assets"])


def blanks(sf: dict) -> int:
    """화면의 aiFillable: 비었거나 AI 그림 만들기가 실패한 장면 수."""
    failed = {a["id"] for a in sf["assets"] if a["kind"] in ("gen_image", "doll") and a["status"] == "failed"}
    return sum(v["asset_id"] is None or v["asset_id"] in failed for v in sf["visuals"])


def by_me(sf: dict) -> bool:
    """대본을 "내가 올리기"로 승인한 편(#216)."""
    return sf["options"].get("own_pictures") is True


def filling(sf: dict) -> bool:
    """내가 올리기로 한 편의 빈 장면을 채울 차례: 주 버튼이 [영상 만들기]가 아니다. 파일을 고른 동안은 화면에만 있어 여기 없다."""
    return picking(sf) and by_me(sf) and blanks(sf) > 0


def nothing_new(sf: dict) -> bool:
    return bool((sf["undo"] or {}).get("unchanged"))


def awaiting_muse(sf: dict) -> bool:
    """뮤즈 목소리만 기다리는 때: 주 버튼이 없다([목소리 없이]를 고르면 나온다)."""
    return bool((sf["narration"] or {}).get("busy")) and not sf["has_voice"] and not (sf["options"].get("voice") or {}).get("source")


def drafting(sf: dict) -> bool:
    stage_ = (sf["finish"] or {}).get("stage") or ""
    return sf["has_video"] and (stage_ == "confirmed" or (stage_ == "draft" and not sf["old_video"]))


def back_from(tab: str) -> Callable[[dict], bool]:
    return lambda sf: (sf["status"] not in ("approved", "cancelled") and bool(sf["scenes"]) and not sf["working"]
                       and TABS.index(tab) < TABS.index(stage(sf)))


def narration(sf: dict, *states: str) -> bool:
    return (sf["narration"] or {}).get("state") in states


def can_send(sf: dict) -> bool:
    info = sf["narration"] or {}
    return bool(info) and not info["can_entrust"] and (not info["busy"] or info["status"] == "waiting")


def voice_card(sf: dict) -> bool:
    return bool(sf["script_approved_at"]) and not sf["rewriting"] and sf["status"] in ("assets_queued", "assets_working", "voice_wait")


@dataclass(frozen=True)
class Button:
    name: str
    tabs: tuple[str, ...]  # 빈 값이면 어느 탭에서나
    when: Callable[[dict], bool]
    file: str
    pins: tuple[str, ...]  # 그 파일에 이대로 있어야 하는 줄(이름과 조건). 빈칸·줄바꿈은 하나로 본다


V, S, W, P, U = "[id]/VisualStep.tsx", "[id]/ScriptStep.tsx", "[id]/RewriteCard.tsx", "[id]/page.tsx", "[id]/BulkUpload.tsx"
EDIT = ('const ASSET_EDIT = new Set(["voice_wait", "final_review"]);', 'const lookOnly = sf.status === "final_review";',
        "const canEdit = props.canEdit && !lookOnly;", "const editable = canEdit && ASSET_EDIT.has(sf.status);")
STAGES = ('["script_review", "voice_wait", "final_review"]', '[...STAGES, "approved"]')

BUTTONS = [
    Button("여기로 돌아가서 고치기", ("topic",), back_from("topic"), "[id]/StepBack.tsx",
           ("{sf.working ? ( <ConfirmButton", "여기로 돌아가서 고치기 </Button>", "stepIndex(step) >= stepIndex(stageOf(sf))) return null;")),
    Button("여기로 돌아가서 고치기", ("script",), back_from("script"), "[id]/StepBack.tsx", ()),
    Button("여기로 돌아가서 고치기", ("visual",), back_from("visual"), "[id]/StepBack.tsx", ()),
    Button("돌아가기 취소", (), lambda sf: bool(sf["undo"]) and (sf["finish"] or {}).get("stage") != "confirmed", "[id]/StepBack.tsx",
           ("if (!canEdit || !sf.undo) return null;", "돌아가기 취소 </Button>", 'label="돌아가기 취소"')),
    # 대본
    Button("대본 승인", ("script",), lambda sf: review(sf) and not unfilled(sf), S, ("{confirmable && !unfilled && ( <StepAction", 'label: "대본 승인"', "const confirmable = canEdit && reviewing;")),
    Button("다시 하기", ("script",), lambda sf: review(sf) and unfilled(sf), S,
           ("{confirmable && unfilled && ( <StepAction", 'label: "다시 하기"', "const unfilled = Boolean(sf.pasted && !sf.pasted.filled);")),
    Button("이 사실 빼기", ("script",), lambda sf: review(sf) and any(c.get("color") == "red" for c in sf["research"].get("claims") or []), S,
           ('{color === "red" && editable && (', 'label="이 사실 빼기"')),
    Button("뺀 장면 되살리기", ("script",), lambda sf: review(sf) and bool((sf["previous_script"] or {}).get("cut")), S,
           ("{confirmable && sf.previous_script?.cut && (", 'label="뺀 장면 되살리기"')),
    Button("다시 쓰기 그만두기", ("script",), lambda sf: bool(sf["rewriting"]) and not (sf["pasted"] or {}).get("filling"), W, ("if (sf.rewriting) { if (!canEdit) return null; if (sf.pasted?.filling) {", "다시 쓰기 그만두기 </Button>")),
    Button("대본만 다시 쓰기", ("script",), lambda sf: rewritable(sf) and not absurd(sf), W, ("{editable && ( <Button id=\"rewrite-open\"", "대본만 다시 쓰기 </Button>", *STAGES)),
    Button("대본 다시 쓰기", ("script",), lambda sf: research(sf) and absurd(sf), W, ('{absurd ? ( <ConfirmButton label="대본 다시 쓰기"',)),
    Button("다시 조사하고 대본 쓰기", ("script",), lambda sf: research(sf) and not absurd(sf), W, ('label="다시 조사하고 대본 쓰기"',)),
    Button("써 둔 대본 붙여 넣기", ("script",), lambda sf: research(sf) and sf["status"] != "approved", W,
           ("const swappable = canEdit && STAGES.includes(sf.status);", '{swappable && ( <Button id="paste-open"', "써 둔 대본 붙여 넣기 </Button>")),
    Button("더 예전 대본", ("script",), lambda sf: research(sf) and bool(sf["older_scripts"]), W, ("<summary>더 예전 대본 {older.length}개</summary>",)),
    # 그림·목소리
    # 장면마다 보이는 버튼은 하나이고 나머지는 그 옆 [더보기]를 누르면 나온다(More.tsx, #205)
    Button("다시 그리기", ("visual",), lambda sf: picking(sf) and not is_doll(sf) and scene(lambda s, v: v["asset_id"] is not None)(sf), V,
           (*EDIT, '{failed ? "다시 그리기" : "AI 그림"}', 'label="다시 그리기"', "{editable && !doll && aiOn && (visual.asset_id === null || failed ? (")),
    Button("이 장면 다시 짜기", ("visual",), lambda sf: picking(sf) and is_doll(sf) and scene(lambda s, v: not own(s, v))(sf), V,
           ("{editable && doll && !own && <RemakeScene",)),
    Button("이 장면 다시 짜기", ("video",), lambda sf: watching(sf) and is_doll(sf) and scene(lambda s, v: not own(s, v))(sf), "[id]/DollCard.tsx",
           ('const editable = canEdit && sf.status === "final_review";', "{editable && !ownPicture(sf, scene.n) && (", "이 장면 다시 짜기 </Button>")),
    Button("빼기", ("visual",), lambda sf: picking(sf) and scene(lambda s, v: v["asset_id"] is not None and (own(s, v) or not is_doll(s)))(sf), V,
           ("{editable && own && remove(", "{visual.asset_id !== null && remove(", 'label="빼기"')),
    Button("글자 빼고 그림만", ("visual",), lambda sf: picking(sf) and not is_doll(sf) and scene(lambda s, v: v["asset_kind"] == "card" or (v["asset_id"] is None and v["kind"] == "card"))(sf), V,
           ('const hasCard = isCard || (visual.asset_id === null && visual.kind === "card");', "const pictureOnly = editable && !doll && hasCard && (", 'label="글자 빼고 그림만"',
            'said.includes("글자 빼고 그림만")', "{pictureOnlyNamed && pictureOnly}", "{!pictureOnlyNamed && pictureOnly}")),
    Button("전부 다시 그리기", ("visual",), lambda sf: picking(sf) and sf["picture_look"]["look"] != "doll" and redrawable(sf), V,
           ('label="전부 다시 그리기"', "{canDraw && redrawable > 0 && !toDoll && (")),
    Button("인형 장면 전체 다시 짜기", ("visual",), lambda sf: picking(sf) and sf["picture_look"]["look"] == "doll" and redrawable(sf), V,
           ("{canDraw && redrawable > 0 && toDoll && (", 'const toDoll = sf.picture_look.look === "doll";')),
    Button("목소리 없이", ("visual",), voice_card, V, ("editable={canEdit && !sf.rewriting && !VOICE_LOCKED.has(sf.status)}", "목소리 없이 </button>",
           'const VOICE_LOCKED = new Set(["voice_queued", "voice_working", "render_queued", "rendering", "approved", "cancelled"]);')),
    Button("목소리 빼기", ("visual",), lambda sf: voice_card(sf) and (sf["has_voice"] or bool((sf["options"].get("voice") or {}).get("source"))), V,
           ("{editable && present && (", 'label="목소리 빼기"')),
    # 여러 개 올리기(#216). 파일을 고르면 [올릴 파일 고르기] 자리에 "올릴 순서" 목록이 나오고 주 버튼은 [영상 N개 올리기]가 된다
    Button("올릴 파일 고르기", ("visual",), lambda sf: picking(sf) and blanks(sf) > 0, V,
           ("{fillable > 0 && !picked && !asking && (", "올릴 파일 고르기 </Button>", "const asking = own && fillable > 0 && drawing === 0;",
            "const filling = editable && (bulk.ready > 0 || Boolean(bulk.going) || asking);", "{canRender && filling && ( <FillAction")),
    Button("올릴 파일 고르기", ("visual",), filling, U,
           ('label: "올릴 파일 고르기"', "{pick.label} </Button>", "button={byAi ? { label: `빈 장면 ${count}개는 AI가 만들기`, press: () => run(() => aiImageApi.missing(sf)) } : pick}")),
    Button("순서 고치기", ("visual",), lambda sf: picking(sf) and blanks(sf) > 0 and scene(lambda s, v: v["asset_kind"].startswith("upload") and v["has_file"])(sf), U,
           ("if (rows.length < 2 || !rows.some((row) => row.uploaded)) return null;", "순서 고치기 </Button>")),
    Button("영상 만들기", ("visual",), lambda sf: picking(sf) and not filling(sf) and not nothing_new(sf) and not awaiting_muse(sf), V,
           ('const canRender = sf.status === "voice_wait" && canEdit;', "{canRender && !filling && ( <StepAction", ': stopped || !waits.length ? { label: "영상 만들기"', "const waitingVoice = !voiceReady && Boolean(sf.narration?.busy);")),
    Button("예전 영상 그대로 쓰기", ("visual",), lambda sf: picking(sf) and nothing_new(sf), V, ('same ? { label: "예전 영상 그대로 쓰기", press: () => run(() => shortformApi.cancelBack(sf)) }',)),
    Button("그래도 다시 만들기", ("visual",), lambda sf: picking(sf) and nothing_new(sf), V, ("{same && ( <details", '<ConfirmButton label="그래도 다시 만들기"')),
    Button("그래도 만들기", ("visual",), lambda sf: picking(sf) and not nothing_new(sf) and bool(sf["voice_changed_scenes"]), V,
           ('confirm: changedLine ? { what: changedLine, label: "그래도 만들기" } : undefined', "const changedLine = voiceChanged.length ?")),
    Button("뮤즈에게 맡기기", ("visual",), can_send, "[id]/NarrationCard.tsx",
           ('const canSend = !info.can_entrust && (!info.busy || info.status === "waiting");', "뮤즈에게 맡기기 </Button>")),
    Button("이 목소리 쓰기", ("visual",), lambda sf: bool(((sf["narration"] or {}).get("candidate") or {}).get("can_use")) and not sf["narration"]["candidate"]["in_use"],
           "[id]/NarrationCard.tsx", ("{got && !got.in_use && got.can_use &&", "이 목소리 쓰기 </Button>", 'label="이 목소리 쓰기"')),
    Button("뮤즈 요청 취소", ("visual",), lambda sf: bool((sf["narration"] or {}).get("busy")), "[id]/NarrationCard.tsx", ("{info.busy && (", 'label="뮤즈 요청 취소"')),
    # 영상
    Button("그림 고치기", ("video",), lambda sf: watching(sf) and not sf["old_video"], "[id]/VideoStep.tsx",
           ("const deciding = reviewing && canEdit && sf.has_video && !sf.old_video;", '<Button disabled={busy} onClick={() => run(() => shortformApi.back(sf, "voice"))}> 그림 고치기 </Button>')),
    Button("대본 고치기", ("video",), lambda sf: watching(sf) and not sf["old_video"], "[id]/VideoStep.tsx",
           ("{deciding ? ( <StepAction", '<Button disabled={busy} onClick={() => run(() => shortformApi.back(sf, "script"))}> 대본 고치기 </Button>')),
    Button("고화질로 만들기", ("video",), lambda sf: watching(sf) and drafting(sf), "[id]/VideoStep.tsx",
           ('button={ draft ? { label: "고화질로 만들기"', 'const draft = sf.has_video && (stage === "confirmed" || (stage === "draft" && !sf.old_video));')),
    Button("최종 승인", ("video",), lambda sf: watching(sf) and not sf["old_video"] and not drafting(sf), "[id]/VideoStep.tsx",
           (': { label: "최종 승인"', 'confirm: { what: "이 영상을 완성본으로 정할까요? 승인하면 그림과 문장을 고칠 수 없어요.", label: "최종 승인하기" }')),
    Button("소리만 바꾸기", ("video",), lambda sf: bool(sf["sound"]) and not sf["sound"]["locked"] and sf["has_video"] and not sf["old_video"], "[id]/FinishCards.tsx",
           ("const editable = canEdit && !info.locked;", "const remix = sf.has_video && !sf.old_video;", '{remix ? "소리만 바꾸기" : "이렇게 넣기"} </Button>', "{(changed || made?.failed) && (")),
    Button("이렇게 넣기", ("video",), lambda sf: bool(sf["sound"]) and not sf["sound"]["locked"] and sf["has_video"] and bool(sf["old_video"]), "[id]/FinishCards.tsx", ()),
    Button("뮤즈에게 목소리 입히기", ("video",), lambda sf: sf["has_video"] and not sf["has_voice"] and bool(sf["muse_voice"]) and not sf["muse_voice"]["blocked"] and not sf["muse_voice"]["request"],
           "[id]/MuseVoiceCard.tsx", ("const canSend = !blocked && sf.has_video;", '{result ? "목소리 다시 입히기" : "뮤즈에게 목소리 입히기"}')),
]
# 그 밖에 이 시험이 기대는 줄: 속 그림 칸은 인형 편에 없고 버튼은 고칠 수 있을 때만 있다, 그림 느낌 안내는 가는 길부터 말한다
OTHER_PINS = [(V, "!(isDoll(sf) || !visual.reveal"), (V, "if (!editable || !(after || canMake)) return null;"), (V, "const canMake = aiOn && visual.ready;"), ("[id]/LookCard.tsx", "return `${wayToVisual(sf, true)}${button}를 눌러야")]
START = "시작"  # 새로 만들기 화면(new/page.tsx)에만 있는 버튼
LOGIN = "Codex 다시 로그인"  # 블로그 화면의 버튼. 숏폼에서는 LoginHint가 그 화면으로 가는 링크를 붙인다


def visible(sf: dict) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {tab: set() for tab in TABS}
    for button in BUTTONS:
        if button.when(sf):
            for tab in button.tabs or TABS:
                out[tab].add(button.name)
    return out


# ---------- 화면 안내 ----------

@dataclass(frozen=True)
class Say:
    file: str
    pin: str  # 화면 파일에 있는 그 글(조건까지)
    tab: str
    when: Callable[[dict], bool]
    text: Callable[[dict], str]


def way(sf: dict, here: bool) -> str:
    """ways.wayToVisual을 옮긴 것."""
    step = TABS.index(stage(sf)) - TABS.index("visual")
    if step < 0:
        return "대본을 승인하면 그림·목소리 탭에서 "
    if step == 0 and sf["status"] not in ("voice_queued", "voice_working"):
        return ("지금 하는 일이 끝나면 " if sf["working"] else "") + ("" if here else "그림·목소리 탭의 ")
    if sf["working"]:
        return "지금 하는 일이 끝나면 그림·목소리 탭에서 [여기로 돌아가서 고치기]를 누른 뒤 "
    return f"{'맨 위의 ' if here else '그림·목소리 탭 맨 위의 '}[여기로 돌아가서 고치기]를 누른 뒤 "


def reason(sf: dict, text: str, here: bool = True) -> str:
    """ways.reasonText를 옮긴 것."""
    if "[" not in text:
        return text
    if sf["status"] in ("approved", "cancelled"):
        return " ".join(part for part in re.split(r"(?<=[.!?])\s+", text) if "[" not in part)
    found = re.sub("탭의 $", "탭에서 ", way(sf, here))
    return f"{found}고쳐 주세요. {text}" if found else text


def look_line(sf: dict) -> str:
    button = "[인형 장면 전체 다시 짜기]" if sf["picture_look"]["look"] == "doll" else "[전부 다시 그리기]"
    return way(sf, True) + button


WAY_PINS = ("[id]/ways.ts", (
    'if (step < 0) return "대본을 승인하면 그림·목소리 탭에서 ";', 'if (step === 0 && sf.status !== "voice_queued" && sf.status !== "voice_working") return `${sf.working ? "지금 하는 일이 끝나면 " : ""}${here ? "" : "그림·목소리 탭의 "}`;',
    'if (sf.working) return "지금 하는 일이 끝나면 그림·목소리 탭에서 [여기로 돌아가서 고치기]를 누른 뒤 ";',
    'return `${here ? "맨 위의 " : "그림·목소리 탭 맨 위의 "}[여기로 돌아가서 고치기]를 누른 뒤 `;',
    'if (!can || sf.status === "approved" || sf.status === "cancelled") {', '.filter((sentence) => !sentence.includes("["))',
    'return way ? `${way}고쳐 주세요. ${text}` : text;'))

SAYS = [
    Say("[id]/DollCard.tsx", "{aiRedrawable(sf).length > 0 && <>{wayToVisual(sf)}[{REMAKE_ALL}]에서 바꿀 수 있어요.</>}", "visual", lambda sf: picking(sf) and is_doll(sf) and redrawable(sf), lambda sf: way(sf, False) + "[인형 장면 전체 다시 짜기]"),
    Say("[id]/DollCard.tsx", 'const REMAKE_ALL = "인형 장면 전체 다시 짜기";', "video", lambda sf: watching(sf) and is_doll(sf), lambda sf: way(sf, False) + "[인형 장면 전체 다시 짜기]"),
    Say("[id]/FinishCards.tsx", '{editable ? ` [${remix ? "소리만 바꾸기" : "이렇게 넣기"}]를 눌러', "video", lambda sf: bool(sf["sound"]) and not sf["sound"]["locked"] and sf["has_video"],
        lambda sf: "[이렇게 넣기]" if sf["old_video"] else "[소리만 바꾸기]"),
    Say("[id]/FinishCards.tsx", "그린 뒤 [영상 만들기]를 다시 눌러야 해요.", "video", lambda sf: watching(sf) and not is_doll(sf), lambda sf: "그린 뒤 [영상 만들기]"),
    Say("[id]/LookCard.tsx", '"[인형 장면 전체 다시 짜기]" : "[전부 다시 그리기]"', "visual", lambda sf: sf["status"] not in ("approved", "cancelled") and (review(sf) or redrawable(sf)), look_line),
    Say("[id]/NarrationCard.tsx", 'info.reuse === "received" && sf.status === "final_review" ? "받아 둔 목소리가 있어요. 맨 위의 [여기로 돌아가서 고치기]를 누르면', "visual", watching,
        lambda sf: "[여기로 돌아가서 고치기]"),
    Say(W, "[다시 조사하고 대본 쓰기]를 눌러 주세요.", "script", lambda sf: research(sf) and not absurd(sf), lambda sf: "[다시 조사하고 대본 쓰기]"),
    Say(S, "승인하기 전에는 [뺀 장면 되살리기]로 돌아올 수 있어요.", "script", lambda sf: review(sf) and bool((sf["previous_script"] or {}).get("cut")), lambda sf: "[뺀 장면 되살리기]"),
    Say("[id]/StepBack.tsx", '맨 아래 더보기의 [${sf.script_mood === "absurd" ? "대본 다시 쓰기" : "다시 조사하고 대본 쓰기"}]로 새로 쓸 수 있어요.', "script", lambda sf: sf["status"] == "approved",
        lambda sf: "[대본 다시 쓰기]" if absurd(sf) else "[다시 조사하고 대본 쓰기]"),
    Say("[id]/StepBack.tsx", "완성한 그대로 두려면 대본 탭의 [다시 쓰기 그만두기]를 눌러 주세요.", "topic", lambda sf: bool(sf["rewriting"] and sf["final_approved_at"]), lambda sf: "대본 탭의 [다시 쓰기 그만두기]"),
    Say("[id]/TitleEdit.tsx", '대본 탭의 [ {sf.script_mood === "absurd" ? "대본 다시 쓰기" : "대본만 다시 쓰기"}]를 권해요.', "", rewritable,
        lambda sf: "대본 탭의 [대본 다시 쓰기]" if absurd(sf) else "대본 탭의 [대본만 다시 쓰기]"),
    Say("[id]/VideoStep.tsx", '고치러 가도 이 영상은 남아 있어요. 거기서 [돌아가기 취소]를 누르면', "video", lambda sf: watching(sf) and not sf["old_video"], lambda sf: "[그림 고치기] 거기서 [돌아가기 취소]"),
    Say(V, "새 영상이 나오기 전에 [돌아가기 취소]를 하면 돌아와요.", "visual", lambda sf: voice_card(sf) and bool(sf["undo"]), lambda sf: "[돌아가기 취소]"),
    Say(V, "영상 탭의 [뮤즈에게 목소리 입히기]로", "visual", lambda sf: voice_card(sf) and not sf["has_voice"], lambda sf: "만든 뒤 영상 탭의 [뮤즈에게 목소리 입히기]"),
    Say(V, "다 되면 [영상 만들기]를 다시 눌러 주세요.", "visual", lambda sf: picking(sf) and is_doll(sf), lambda sf: "다 되면 [영상 만들기]"),
    Say(V, "다 그리면 [영상 만들기]를 다시 눌러 주세요.", "visual", lambda sf: picking(sf) and not is_doll(sf), lambda sf: "다 그리면 [영상 만들기]"),
    Say(V, '${editable ? "마음에 안 들면 [다시 그리기]를 누르거나', "visual", lambda sf: picking(sf) and not is_doll(sf) and not by_me(sf), lambda sf: "[다시 그리기]"),
    Say(V, '"뮤즈에게 목소리를 맡기거나 [목소리 없이]를 골라 주세요."', "visual", picking, lambda sf: "[목소리 없이]"),
    Say(P, "대본 탭의 [다시 쓰기 그만두기]를 누르면 완성한 그대로 돌아가요.", "", lambda sf: bool(sf["rewriting"] and sf["final_approved_at"]), lambda sf: "대본 탭의 [다시 쓰기 그만두기]"),
]


# ---------- 서버가 남기는 까닭 ----------

IMAGE = "asset"  # 그림 줄(asset.error)과 장면 안내: 화면이 ways.reasonText로 길을 붙인다
ERROR = "error"  # 편의 error: 모든 탭 위에 보인다
REFUSED = "refused"  # 눌렀을 때의 거절 까닭


@dataclass(frozen=True)
class Left:
    file: str
    text: str  # 서버 글의 앞부분(그 파일에 이대로 있다)
    where: str
    stops: str  # 이 글이 나올 수 있는 상태(walk의 이름에 든 말, |로 여러 개)
    looks: str = "photo|render3d|doll"
    moods: str = "plain|absurd"


PHOTO = "photo|render3d"
LEFT = [
    Left("providers.py", "Codex 로그인이 풀려", IMAGE, "그림 실패|영상 확인|완성", PHOTO),
    *(Left("providers.py", text, IMAGE, "그림 실패|영상 확인|완성", PHOTO) for text in ("Codex가 그림을 만들다 멈췄어요", "Codex 그림이 ", "Codex가 그림 파일을", "Codex가 만든 그림 파일을")),
    Left("refit.py", "글자 카드의 글자가 새 문장과", IMAGE, "목소리 고르기|그림 실패|영상 확인", PHOTO),
    Left("refit.py", "새 문장에 맞는 그림을", IMAGE, "목소리 고르기|그림 실패|영상 확인", PHOTO),
    Left("doll.py", "그 장면의 [이 장면 다시 짜기]로 바꾼 뒤", ERROR, "초안 확인|목소리 고르기|그림 실패", "doll"),
    Left("doll.py", "AI가 장면을 짜지 못했어요", IMAGE, "그림 실패", "doll"),
    Left("doll.py", "{}번 장면에는 그림·영상이", REFUSED, "내 그림 있음", "doll"),
    Left("jobs.py", "뮤즈에게 목소리를 맡기거나 [목소리 없이]", ERROR, "목소리 고르기"),
    Left("jobs.py", "목소리 파일이 없어요", ERROR, "목소리 있음"),
    Left("render.py", "목소리 파일이 없어요", ERROR, "목소리 있음"),
    Left("render.py", "목소리 파일을 읽지 못했어요", ERROR, "목소리 있음"),
    Left("voice.py", "녹음이 대본과 많이 달라요", ERROR, "목소리 있음"),
    Left("api.py", "받은 목소리가 이 영상에만", REFUSED, "영상 확인", PHOTO),
    Left("api.py", "완성한 편의 대본을 다시 쓰는", REFUSED, "완성 뒤 다시 쓰기"),
    Left("api.py", "뮤즈에게 목소리를 맡기거나", REFUSED, "목소리 고르기"),
    Left("api.py", "목소리를 받은 뒤 문장이 바뀐", REFUSED, "문장 바뀐 목소리"),
    Left("assets.py", "{}번 장면은 속 그림만", REFUSED, "목소리 고르기", PHOTO),
    Left("finish.py", "저화질 초안은 최종 승인할 수 없어요", REFUSED, "초안 확인", "doll"),
    Left("motion.py", "움직이는 인형 편이에요", REFUSED, "초안 확인|고화질 확인", "doll"),
    Left("narration.py", "영상을 만든 뒤예요", REFUSED, "초안 확인|고화질 확인|영상 확인"),
    Left("narration.py", "영상을 만든 뒤라 꽂지", REFUSED, "초안 확인|고화질 확인|영상 확인"),
    Left("narration.py", "영상을 만드는 중이라 꽂지", REFUSED, "영상 만드는 중"),
    Left("narration.py", "직접 올린 목소리가 있어", REFUSED, "받은 목소리"),
    Left("narration.py", "뮤즈가 이 숏폼 목소리를", REFUSED, "뮤즈 일하는 중"),
    Left("review.py", "빨강 사실이", REFUSED, "빨강 사실"),
    Left("rewrite.py", "올린 그림·목소리가 든 예전 대본을", REFUSED, "더 예전 대본"),
    Left("rewrite.py", "찾아 둔 사실이 없어요", REFUSED, "대본 확인", moods="plain"),
]
# 화면에 보이지 않는 것: 잘라 내는 표시, 명령줄 도구의 제목
NOT_SHOWN = {("after.py", "[다시 그리기]")}
NOT_SCREENS = ("try_script.py", "factcheck.py", "looked.py", "sources.py", "paste_fill.py")  # paste_fill은 Claude에게 주는 지시문


@cache
def server_texts(path: Path) -> list[str]:
    """그 파일의 글 가운데 [이름]이 든 것. 이어 붙인 글(f-string)의 빈칸은 {}로. 설명 글(docstring)은 뺀다."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip: set[int] = set()
    for node in ast.walk(tree):
        for item in getattr(node, "body", None) if isinstance(getattr(node, "body", None), list) else []:
            if isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant):
                skip.add(id(item.value))
        if isinstance(node, ast.JoinedStr):
            skip.update(id(value) for value in node.values)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            text = "".join(value.value if isinstance(value, ast.Constant) else "{}" for value in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            text = node.value
        else:
            continue
        if NAME.search(text):
            out.append(text)
    return out


def found_text(left: Left) -> str:
    texts = [text for text in server_texts(SERVER / left.file) if text.startswith(left.text)]
    assert texts, f"{left.file}에 '{left.text}'로 시작하는 글이 없다: 표(LEFT)를 고친다"
    return texts[0]


# ---------- 길 찾기 ----------

TAB_WORDS = {"영상 탭": "video", "그림·목소리 탭": "visual", "대본 탭": "script", "대본 단계": "script", "올리기 탭": "share", "주제 탭": "topic"}
ONE_TAP = {"그림 고치기": "visual", "대본 고치기": "script"}
LATER = re.compile(r"승인하면|다 되면|끝나면|끝난 뒤|그린 뒤|그리면|만든 뒤(?!예요|라)|바꾼 뒤|지운 뒤|돌아온 뒤")


def dead_ends(text: str, sf: dict, tab: str, later: list[dict], after_back: Callable[[str], dict] | None = None, returned: dict[str, dict] | None = None) -> list[str]:
    """text가 말하는 [버튼] 가운데 갈 길이 없는 것. later: 나중에 올 상태들, returned: 나중에 그 탭으로 돌아간 뒤의 상태."""
    out, last, now, here = [], 0, sf, tab or stage(sf)
    for found in NAME.finditer(text):
        name, before = found.group(1), text[last:found.start()]
        last = found.end()
        words = [(before.rfind(word), key) for word, key in TAB_WORDS.items() if word in before]
        here = max(words)[1] if words else here
        shown = visible(now)
        if name == LOGIN:
            if "블로그 화면" not in before:
                out.append(name)
        elif name in shown[here]:
            if name == "여기로 돌아가서 고치기" and after_back:
                now = after_back(here)
            elif name in ONE_TAP:  # 누르면 그 단계로 바로 돌아간다(#208)
                here = ONE_TAP[name]
                now = after_back(here) if after_back else now
        elif LATER.search(text[:found.start()]) and (then := next((one for one in later if name in visible(one)[here if words or stage(one) == stage(sf) else stage(one)]), None)):
            now = then  # 탭을 말하지 않았으면 그때 화면이 저절로 여는 탭에 있어야 한다(단계가 바뀔 때만 따라간다)
            if name == "여기로 돌아가서 고치기" and returned:
                now = returned[here]
        else:
            out.append(name)
    return out


# ---------- 한 편을 끝까지 ----------

TABLES = (M.Shortform, M.ShortformAsset, M.ShortformMotionRun, M.ShortformMotion, M.MuseRequest, M.MuseResult)


class Story:
    """상태마다 응답과 되돌릴 사본(줄과 파일)을 남긴다."""

    def __init__(self, client, sf_id: int, backup: Path):
        self.client, self.sf_id, self.backup, self.stops = client, sf_id, backup, []

    @property
    def folder(self) -> Path:
        return Path(get_settings().upload_dir) / "shortforms"

    def rows(self) -> dict:
        with SessionLocal() as session:
            return {table: [dict(row) for row in session.execute(select(table.__table__)).mappings()] for table in TABLES}

    def restore(self, stop: tuple) -> None:
        with SessionLocal() as session:
            for table in reversed(TABLES):
                session.execute(delete(table.__table__))
            for table in TABLES:
                if stop[2][table]:
                    session.execute(insert(table.__table__), stop[2][table])
            session.commit()
        shutil.rmtree(self.folder, ignore_errors=True)
        if stop[3].exists():
            shutil.copytree(stop[3], self.folder)

    def mark(self, name: str) -> tuple:
        kept = self.backup / str(len(self.stops))
        if self.folder.exists():
            shutil.copytree(self.folder, kept)
        stop = (name, get(self.client, self.sf_id), self.rows(), kept)
        self.stops.append(stop)
        return stop

    def patch(self, change: Callable[[M.Shortform], None]) -> None:
        with SessionLocal() as session:
            change(session.get(M.Shortform, self.sf_id))
            session.commit()

    def act(self, action: str, **data) -> dict:
        response = self.client.post(f"/api/shortforms/{self.sf_id}/{action}", json={"base_updated_at": get(self.client, self.sf_id)["updated_at"], **data})
        assert response.status_code == 200, f"{action}: {response.text}"
        return response.json()


CLAIMS = [{"id": "c1", "text": "개는 그릇을 민다", "color": "green", "used": True, "source_ids": []}]


def muse(story: Story, status: str, verdict: str = "") -> None:
    """목소리 먼저 요청 하나를 그 상태로."""
    story.act("narration")
    with SessionLocal() as session:
        item = session.scalars(select(M.MuseRequest).order_by(M.MuseRequest.id.desc())).first()
        item.status = status
        if verdict:
            item.spec = {**item.spec, "check": {**(item.spec.get("check") or {}), "verdict": verdict}}
        session.commit()


def walk(client, program, story: Story, look: str, absurd_: bool) -> None:
    sf_id, act, mark = story.sf_id, story.act, story.mark

    def first(sf):
        sf.scenes = [{**s, "visual": {**s["visual"], "kind": "gen_image" if s["n"] == 3 else s["visual"]["kind"]}} for s in sf.scenes]  # 올리는 장면은 사람이 채워야 한다
        sf.research = {"mood": "absurd"} if absurd_ else {"claims": CLAIMS, "story": {"hooks": ["개가 그릇을 밀어요"]}}
        sf.options = {**sf.options, **({"mood": "absurd"} if absurd_ else {})}

    story.patch(first)
    start = mark("대본 확인")
    story.patch(lambda sf: setattr(sf, "scenes", [{**sf.scenes[0], "n": n, "text": f"강아지가 {n}번 가요"} for n in range(1, 8)]))  # 여섯 장면보다 적게는 못 뺀다
    act("scenes/2/cut")
    mark("장면 뺀 대본 확인")
    story.restore(start)
    if not absurd_:
        story.patch(lambda sf: setattr(sf, "research", {**sf.research, "claims": [{**CLAIMS[0], "color": "red"}]}))
        mark("빨강 사실")
        story.restore(start)
    pasted = {"text": "\n".join(f"강아지가 {n}번 갑니다." for n in range(1, 8)), "title": "강아지", "mood": "absurd" if absurd_ else "plain"}
    act("paste", **pasted)
    mark("붙여 넣은 대본 채우는 중")
    act("rewrite/stop")
    mark("붙여 넣고 못 채운 대본")
    act("paste/fill")
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(jobs.paste_fill.writer, "_fake", lambda: True)  # 채우기만 가짜 답으로(Claude를 부르지 않는다)
        worker.process_shortform()
    act("picture-look", look=look)  # 새 대본에는 느낌을 새로 추천한다: 이 이야기의 느낌으로 이어 간다
    assert mark("붙여 넣은 대본")[1]["pasted"]["filled"]
    story.restore(start)
    act("approve-script", pictures="own")
    mark("내가 올리기")

    def one(sf):
        path = jobs.shortform_dir(sf.id) / "mine.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        sf.assets.append(M.ShortformAsset(scene_no=1, kind=M.SF_ASSET_UPLOAD, status=M.SF_ASSET_DONE, path=jobs._relative(path)))

    story.patch(one)
    mark("하나 올린 뒤")
    story.restore(start)
    act("approve-script")
    mark("그림 만드는 중(줄)")
    worker.process_shortform()
    mark("그림 만드는 중")
    for _ in range(20):
        if get(client, sf_id)["status"] == "voice_wait":
            break
        pump(program, sf_id) if look == "doll" else worker.process_shortform()
    ready = mark("목소리 고르기")
    assert ready[1]["status"] == "voice_wait", ready[1]["error"]

    def fail(sf):
        for asset in sf.assets:
            asset.status, asset.path = M.SF_ASSET_FAILED, ""

    story.patch(fail)
    mark("그림 실패")
    story.restore(ready)
    if look == "doll":
        def mine(sf):
            sf.assets[0].kind = M.SF_ASSET_UPLOAD

        story.patch(mine)
        mark("내 그림 있음")
        story.restore(ready)
    muse(story, M.MUSE_WAITING)
    mark("뮤즈 기다리는 중")
    story.restore(ready)
    muse(story, M.MUSE_TAKEN)
    mark("뮤즈 일하는 중")
    story.restore(ready)

    def voiced(sf):
        path = jobs.shortform_dir(sf.id) / "voice.mp3"
        path.write_bytes(b"x")
        sf.voice_path, sf.voice_seconds = jobs._relative(path), 2.0
        sf.options = {**sf.options, "voice": {"mode": "upload", "name": "내 목소리", "source": jobs._relative(path)}}

    story.patch(voiced)
    mark("목소리 있음")
    story.restore(ready)

    act("render", voice_mode="none", again=True)
    mark("영상 만드는 중")
    finish(client, program, sf_id)
    watch = mark("초안 확인" if look == "doll" else "영상 확인")
    assert watch[1]["status"] == "final_review", watch[1]["error"]
    act("back", to="script")
    mark("대본으로 되돌아옴")
    act("scenes/1/text", text="강아지가\n그릇을 밀어요")
    mark("되돌아와 고친 대본")
    story.restore(watch)
    act("back", to="voice")
    mark("그림으로 되돌아옴")
    story.restore(watch)
    if look != "doll":
        act("scenes/1/redraw")
        for _ in range(20):
            if get(client, sf_id)["status"] == "voice_wait":
                break
            worker.process_shortform()
        mark("영상 확인에서 다시 그린 뒤")
        story.restore(watch)
    if look == "doll":
        act("high-quality")
        mark("고화질 만드는 중")
        finish(client, program, sf_id)
        watch = mark("고화질 확인")
        assert watch[1]["finish"]["can_approve"], watch[1]["error"]
    act("cancel")
    mark("그만둠")
    story.restore(watch)
    act("approve-final")
    mark("완성")
    act("rewrite" if absurd_ else "research", **({"mood": "absurd"} if absurd_ else {}))
    mark("완성 뒤 다시 쓰기")


# 그 상태에서 눌러 보는 것 전부. 화면에 없는 버튼이라도(다른 창에서 상태가 바뀐 사이) 까닭은 읽힌다
ACTIONS = [("approve-script", {}), ("approve-script", {"pictures": "own"}), ("scenes/1/swap", {"other": 2}), ("scenes/2/swap", {"other": 3}), ("research", {}), ("rewrite", {}), ("rewrite", {"mood": "absurd"}), ("render", {}), ("render", {"voice_mode": "none"}),
           ("render", {"voice_mode": "ai"}), ("narration", {}), ("narration/use", {}), ("muse-voice", {}), ("approve-final", {}), ("high-quality", {}),
           ("motion", {"redo": [1]}), ("motion", {"off": [1]}), ("sound", {}), ("scenes/1/remake", {}), ("scenes/1/redraw", {}), ("scenes/1/after/redraw", {}),
           ("scenes/1/picture-only", {}), ("scenes/1/remove", {}), ("scenes/1/card", {}), ("scenes/1/cut", {}), ("scenes/1/text", {"text": "강아지가 가요"}),
           ("images", {}), ("images/redraw-all", {}), ("back", {"to": "topic"}), ("back", {"to": "script"}), ("back", {"to": "voice"}), ("back/cancel", {}),
           ("cancel", {}), ("title", {"title": "새 제목"}), ("picture-look", {"look": "photo"}), ("visual-style", {"text": "수채"}), ("previous-script", {}), ("recheck", {}),
           ("paste", {"text": "한 줄"}), ("paste", {"text": "\n".join("가나다라마바사")}), ("paste/fill", {}), ("rewrite/stop", {})]


def told(value, path: str = "") -> list[tuple[str, str]]:
    """응답에 든 글 가운데 [이름]이 든 것."""
    if isinstance(value, dict):
        return [found for key, item in value.items() for found in told(item, f"{path}.{key}")]
    if isinstance(value, list):
        return [found for item in value for found in told(item, path)]
    return [(path, value)] if isinstance(value, str) and NAME.search(value) else []


@pytest.fixture
def pictures_on(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(get_settings(), "shortform_image_provider", "fake")
    with SessionLocal() as session:
        users.local_user(session)
    monkeypatch.setattr(users, "adopt", lambda *args, **kwargs: None)  # 요청마다 주인 없는 줄을 찾는다(계정이 없는 시험 환경에서만). 여기서는 늘 없다
    yield
    with SessionLocal() as session:
        session.execute(delete(M.MuseResult))
        session.execute(delete(M.MuseRequest))
        session.commit()


@pytest.mark.parametrize("mood", ["plain", "absurd"])
@pytest.mark.parametrize("look", ["photo", "render3d", "doll"])
def test_every_named_button_can_be_reached(client, program, claude, renders, pictures_on, tmp_path, look, mood):  # noqa: F811
    make_token(client)
    story = Story(client, make(3, look_=look), tmp_path / "kept")
    walk(client, program, story, look, mood == "absurd")
    problems = []
    by_name = {one[0]: one[1] for one in story.stops}
    returned = {"script": by_name["되돌아와 고친 대본"], "visual": by_name["그림으로 되돌아옴"]}
    for index, stop in enumerate(story.stops):
        name, sf = stop[0], stop[1]
        later = [one[1] for one in story.stops[index + 1:] if "되돌아" not in one[0]]  # 돌아가야 있는 버튼은 돌아가라고 말해야 한다
        if sf["undo"] or sf["rewriting"]:  # 되돌아왔거나 새 대본을 쓰는 중이면 앞의 상태를 다시 지난다
            later = [one[1] for one in story.stops]

        def after_back(tab: str) -> dict:
            story.restore(stop)
            out = story.act("back", to="voice" if tab == "visual" else tab)
            story.restore(stop)
            return out

        def look_at(source: str, text: str, tab: str) -> None:
            for dead in dead_ends(text, sf, tab, later, after_back, returned):
                problems.append(f"{name}: [{dead}] 갈 길 없음 ← {source}: {text[:120]}")

        for say in SAYS:
            if say.when(sf):
                look_at(say.file, say.text(sf), say.tab)
        for path, text in told(sf):
            look_at(f"응답{path}", reason(sf, text) if "warnings" in path or path.startswith(".assets") else text, "visual" if path.startswith((".visuals", ".assets", ".narration")) else "")
        for left in LEFT:
            if look in left.looks.split("|") and mood in left.moods.split("|") and any(part == name for part in left.stops.split("|")):
                text = found_text(left)
                look_at(left.file, reason(sf, text) if left.where == IMAGE else text, "visual" if left.where == IMAGE else "")
        story.restore(stop)
        for action, data in ACTIONS:
            if action == "scenes/1/after/redraw" and (look == "doll" or not picking(sf) or not sf["visuals"][0]["ready"]):
                continue  # 속 그림 칸의 버튼은 그림을 고칠 때, 앞 그림이 있는 장면에만 있다(OTHER_PINS)
            response = client.post(f"/api/shortforms/{story.sf_id}/{action}", json={"base_updated_at": sf["updated_at"], **data})
            if response.status_code < 400:
                story.restore(stop)
            elif isinstance(response.json().get("detail"), str):
                look_at(f"거절 {action}", response.json()["detail"], "")
    assert not problems, "\n" + "\n".join(dict.fromkeys(problems))


# ---------- 표가 빠짐없는가 ----------

def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def screen_source(path: Path) -> str:
    """주석을 뺀 화면 파일."""
    text = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
    return flat(re.sub(r"(?m)(^|\s)//.*$", "", text))


def test_the_tables_match_the_screens():
    """이름·조건을 화면에서 바꾸면 여기서 걸린다."""
    sources = {path.relative_to(SCREENS).as_posix(): flat(path.read_text(encoding="utf-8")) for path in SCREENS.rglob("*.ts*")}
    pins = [(button.file, pin) for button in BUTTONS for pin in button.pins] + [(say.file, say.pin) for say in SAYS] + [(WAY_PINS[0], pin) for pin in WAY_PINS[1]] + OTHER_PINS
    missing = [f"{file}: {pin}" for file, pin in pins if flat(pin) not in sources[file]]
    assert not missing, "화면이 바뀌었다. 이 시험의 표를 맞춘다:\n" + "\n".join(missing)


def test_every_name_on_the_screens_is_in_the_table():
    """화면 글에 새 [이름]이 생기면 SAYS에 적어야 한다."""
    known = {button.name for button in BUTTONS} | {LOGIN}
    listed: dict[str, set[str]] = {}
    for say in SAYS:
        listed.setdefault(say.file, set()).update(name for name in known if name in say.pin)
    listed[WAY_PINS[0]] = {"여기로 돌아가서 고치기"}
    listed["[id]/LoginHint.tsx"] = {LOGIN}
    unknown = []
    for path in sorted(SCREENS.rglob("*.ts*")):
        file = path.relative_to(SCREENS).as_posix()
        names = set(NAME.findall(screen_source(path)))
        if file == "new/page.tsx":
            names.discard(START)
            assert "시작" in path.read_text(encoding="utf-8")
        unknown += [f"{file}: [{name}]" for name in sorted(names - listed.get(file, set()))]
    assert not unknown, "표(SAYS·BUTTONS)에 없는 이름:\n" + "\n".join(unknown)


def test_every_name_the_server_says_is_in_the_table():
    """서버 글에 새 [이름]이 생기면 LEFT에 적어야 한다. 이름은 화면에 있는 버튼이어야 한다."""
    known = {button.name for button in BUTTONS} | {LOGIN}
    unknown = []
    for path in sorted(SERVER.glob("*.py")):
        if path.name in NOT_SCREENS:
            continue
        for text in server_texts(path):
            if (path.name, text) in NOT_SHOWN:
                continue
            if not any(left.file == path.name and text.startswith(left.text) for left in LEFT):
                unknown.append(f"{path.name}: {text[:80]}")
            unknown += [f"{path.name}: 화면에 없는 이름 [{name}]" for name in NAME.findall(text) if name not in known]
    for text in server_texts(SERVER.parent / "muse.py"):  # 뮤즈 공용 파일에서 숏폼 화면으로 보내는 글
        if "숏폼 화면" in text:
            unknown += [f"muse.py: 화면에 없는 이름 [{name}]" for name in NAME.findall(text) if name not in known]
    assert not unknown, "\n".join(unknown)


def test_a_wrong_name_is_caught():
    """이 시험이 정말 잡는가: 예전에 틀렸던 글들."""
    sf = {"status": "final_review", "script_mood": "plain", "working": False, "has_video": True, "has_voice": False, "old_video": False, "undo": None,
          "rewriting": "", "scenes": [{"n": 1}], "script_approved_at": "x", "final_approved_at": None, "finish": None, "motion": None, "sound": None, "muse_voice": None,
          "narration": None, "options": {}, "assets": [], "research": {"claims": CLAIMS}, "older_scripts": [], "previous_script": None, "voice_changed_scenes": [],
          "picture_look": {"look": "photo"}, "visuals": []}
    back = {**sf, "status": "voice_wait", "undo": {"unchanged": False}}
    assert dead_ends("영상을 만든 뒤예요. [그림·목소리로 돌아가 고치기]를 눌러 주세요", sf, "", []) == ["그림·목소리로 돌아가 고치기"]
    assert dead_ends("[여기로 돌아가서 고치기]를 누른 뒤 맡겨 주세요", sf, "", []) == ["여기로 돌아가서 고치기"]  # 영상 탭에는 없다
    assert dead_ends("그림·목소리 탭의 [여기로 돌아가서 고치기]를 누른 뒤 맡겨 주세요", sf, "", []) == []
    assert dead_ends("영상을 만든 뒤예요. 그림·목소리 탭의 [영상 만들기]를 눌러 주세요", sf, "", [back]) == ["영상 만들기"]
    assert dead_ends("그림·목소리 탭의 [영상 만들기]를 눌러 주세요", sf, "", [back]) == ["영상 만들기"]  # 먼저 돌아가야 한다는 말이 없다
    assert dead_ends("그림·목소리 탭의 [여기로 돌아가서 고치기]를 누른 뒤 [영상 만들기]", sf, "", [], lambda tab: back) == []


def test_closing_a_form_keeps_what_was_typed():
    """글 적는 칸의 [닫기]는 적던 글을 지우지 않는다. 저장된 글로 되돌리는 길은 [적던 글 지우기]다(#205)."""
    forms = {"[id]/TitleEdit.tsx": 1, "[id]/ScriptStep.tsx": 1, "[id]/DollCard.tsx": 2, V: 1}
    for file, count in forms.items():
        source = (SCREENS / file).read_text(encoding="utf-8")
        assert source.count("<DraftClear ") == count, file
        closing = re.findall(r"<Button\b(?:(?!<Button\b).)*?>\s*닫기\s*</Button>", source, re.S)
        assert len(closing) >= count and not any(".clear()" in button for button in closing), file
    assert 'onClose={() => setCardOpen(false)}' in (SCREENS / V).read_text(encoding="utf-8")


def test_the_screen_asks_for_pictures_only_when_a_person_can_add_them():
    """차례를 기다리는 동안에는 모든 장면이 비어 있다. "모두 채우면"은 지금 할 일 칸(그림·목소리 고르기에서 주인에게만, #208)에서만 말한다(#205)."""
    source = flat((SCREENS / V).read_text(encoding="utf-8"))
    said = source[source.index("if (missing.length > 0 && !waitingPictures) {"):source.index("const toVoice =")]
    assert source.count("에 그림이 없어요") == said.count("에 그림이 없어요") == 2  # 칸의 글과 띠의 한 줄
    card = source[source.index("{canRender && !filling && ( <StepAction"):]
    assert "blocked={same ? undefined : stopped}" in card and source.count("missing_pictures") == 1
    assert flat('const canRender = sf.status === "voice_wait" && canEdit;') in source
    # 못 그린 인형 장면의 까닭은 다른 장면을 짜는 중에도 보이고, 할 일은 고칠 수 있는 편에만
    assert flat("<FailedDolls sf={sf} />") in source and flat('const canFix = sf.can_edit && sf.status !== "cancelled";') in source
