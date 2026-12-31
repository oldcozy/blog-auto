"""숏폼 API(/api/shortforms, docs/tasks/shortform-design.md 3-4·3-5·5절). 화면은 이슈 #6.

- 목록은 scope=all|mine|others(기본 mine), 다른 사람 것은 보기만(바꾸려 하면 403). 클립과 같다.
- 상태 바꾸기는 모두 app/shortform/states.py 규칙을 탄다(할 수 없으면 409). 바꾸는 요청은 base_updated_at이 다르면 409.
- 승인 ① 주제(기본: 만들 때 주제 한 줄로 바로 [시작], 고르면 AI 후보) → 조사·대본·검증(0원) → 승인 ② 대본·사실 → 그림·목소리(돈이 들 수 있다) → [영상 만들기] → 승인 ③.
- 새로 만들기는 하루 편 수 상한(앱 전체), 승인 ②·[영상 만들기]는 월 상한(앱 전체)을 본다(app/shortform/budget.py).
  확인은 budget.lock 안에서 한다(두 요청이 동시에 확인하고 둘 다 넘어가지 않게, #84). 지운 편도 하루 편 수에 센다.
- 파일을 바꾸는 요청은 DB 커밋 뒤에 예전 파일을 지우고, 커밋이 실패하면 새 파일을 지운다(_commit_files, #82·#84).
- 클립 표·API(app/clips/)는 건드리지 않는다(설계 3-2).
- 뮤즈 목소리(12-21 #95): 목소리 없이 만든 완성 영상을 뮤즈에게 맡겨 목소리 판(with_voice)을 받는다(app/muse.py, 클립과 같은 요청·결과 표).
  숏폼 상태는 바꾸지 않는다(뮤즈가 늦어도 목소리 없는 영상으로 승인 ③·내려받기를 그대로 할 수 있다).
- 목소리 먼저(12-23 #122): 승인 ② 뒤 대본만 뮤즈에게 맡겨 소리를 먼저 받고 영상을 목소리에 맞춘다(app/shortform/narration.py).
"""

import shutil
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, defer, load_only, selectinload

from app import models, muse
from app.ai import examples
from app.ai import story as stories
from app.auth import current_user
from app.config import get_settings
from app.db import get_session
from app.routes_common import _check_not_stale, _scope_filter, logger
from app.schemas import HomeSummary, HomeTodo, OwnerOut
from app.social import uploads as social_uploads
from app.shortform import accent, assets, budget, cards, cut, depends, description, doll, example_book, final_review, finish, jobs, kept, limits, look, mood, motion, narration, pace, paste, providers, refit, review, rewrite, self_fix, soundtrack, states, thumbs, undo, voice
from app.timeutil import now

router = APIRouter(prefix="/api")


def _log(shortform_id: int, stage: str) -> dict:
    return {"job_id": f"shortform-{shortform_id}", "stage": stage}


# ---------- 형식 ----------

INTERESTS_MAX = 10  # ai/shortform.interests_of와 같다
INTEREST_MAX = 60


Mood = Literal["plain", "absurd"]  # mood.LABELS: 담백하게 / 병맛(#180)


class ShortformCreate(BaseModel):
    """새로 만들기. 기본 길(12-21 사용자 결정)은 떠오른 주제 한 줄(seed)을 넣고 [시작] = 승인 ① → 바로 조사(research_queued).
    suggest=true면 seed를 방향으로 AI 주제 후보부터 받는다(topic_queued, 비워도 됨)."""
    seed: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=100)  # 비우면 seed 앞 100자
    angle: Literal["", "myth", "fact", "why", "how"] = ""
    suggest: bool = False
    # AI 후보를 낼 관심 분야(12-21 사용자 결정, 이슈 #85 [메인] 1안). suggest=true일 때만 options["interests"]에 넣는다.
    # 규칙은 ai/shortform.interests_of와 같다(최대 10개·각 60자). 비우면 처음 목록(DEFAULT_INTERESTS)
    interests: list[Annotated[str, Field(max_length=INTEREST_MAX)]] = Field(default_factory=list, max_length=INTERESTS_MAX)
    mood: Mood = "plain"  # 이야기 분위기(#180). absurd(병맛)면 조사·사실 확인 없이 지어낸 이야기 대본을 쓴다


def _clean_interests(items: list[str]) -> list[str]:
    """띄어쓰기를 정리하고 빈 것·겹친 것을 뺀다."""
    out: list[str] = []
    for item in items:
        text = " ".join(str(item or "").split())
        if text and text not in out:
            out.append(text)
    return out


class Action(BaseModel):
    base_updated_at: str | None = None


class TopicApprove(Action):
    """승인 ①. candidate(후보 번호, 1부터)를 주면 그 후보의 제목·유형을 바탕으로, topic·title·angle을 주면 그 값으로.
    후보를 기다리는 중(topic_queued·topic_working)에도 직접 쓴 주제로 시작할 수 있다(그 후보 결과는 버린다)."""
    candidate: int | None = Field(default=None, ge=1, le=limits.CANDIDATES)
    topic: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=100)
    angle: Literal["", "myth", "fact", "why", "how"] = ""
    mood: Mood | None = None  # 이야기 분위기(#180). 안 보내면 이 편에 골라 둔 것
    detach: bool = False  # 이어서 만든 편을 앞 편과 잇지 않고 새 이야기로 쓴다(#183). 이때는 주제가 같아도 새로 쓴다


class RenderRequest(Action):
    """[영상 만들기]: 목소리 방식(upload = 올린 파일, ai = AI 음성, none = 목소리 없이 자막만)."""
    voice_mode: Literal["upload", "ai", "none"] = "upload"
    again: bool = False  # 영상 확인에서 돌아온 뒤 바뀐 것이 없어도 다시 만든다(안 주면 예전 영상 그대로 영상 확인으로, #145)
    motion: bool | None = None  # [그림에 움직임 넣기](이슈 #128). 안 보내면 지난 선택(처음은 켬)
    keep_voice: bool = False  # 목소리를 받은 뒤 문장이 바뀐 장면이 있어도 [그래도 만들기](#152)


class MotionRequest(Action):
    """영상 확인에서 장면마다 [움직임 다시](redo)·[움직임 빼기](off). 여러 장면을 한 번에 골라 영상을 한 번만 다시 만든다."""
    redo: list[int] = Field(default_factory=list, max_length=60)
    off: list[int] = Field(default_factory=list, max_length=60)


class SoundRequest(Action):
    """[소리](이슈 #147): 켜기/끄기, 배경음, 크기."""
    on: bool = True
    bed: Literal["auto", "bright", "calm", "tense", "none"] = "auto"
    volume: Literal["small", "normal", "big"] = "normal"


class RemakeRequest(Action):
    """[이 장면 다시 짜기](이슈 #179): wish는 사용자가 적은 바람 한 줄(비워도 된다)."""
    wish: str = Field(default="", max_length=doll.WISH_MAX)


class MuseVoiceRequest(Action):
    """[뮤즈에게 목소리 입히기]: voice는 뮤즈 목소리 이름(muse_spec.SHORTFORM_VOICES, 비우면 이 편에 맡긴 목소리, 없으면 muse_spec.SHORTFORM_DEFAULT_VOICE), note는 뮤즈에게 남길 메모."""
    voice: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=muse.NOTE_MAX)


class ScriptApprove(Action):
    """[대본 승인]: muse_narration은 "승인하면 목소리도 바로 맡기기" 체크(#122). 안 보내면(체크가 숨겨짐) 고른 것으로 세지 않는다."""
    muse_narration: bool | None = None
    pictures: Literal["ai", "own"] = "ai"  # 장면 영상·그림을 AI가 만들기 / 내가 올리기(이슈 #216)


class BackRequest(Action):
    to: Literal["topic", "script", "voice"]


class AssetOut(BaseModel):
    id: int
    scene_no: int
    kind: str
    status: str
    error: str
    provider: str
    model: str
    prompt: str
    has_file: bool
    seconds: float  # 영상 조각 길이(그림은 0)
    cost_usd: float
    ai_generated: bool
    width: int  # 올린 그림·영상의 해상도(모르면 0)
    height: int
    quality_warnings: list[str]  # 세로가 아님·1080×1920보다 작음(받기는 한다)
    created_at: datetime


class SceneVisualOut(BaseModel):
    """장면마다 그림·영상 칸(이슈 #75): [지시문 복사], 지금 붙은 것, 경고, 영상 조각 길이 맞추기 계획."""
    n: int
    kind: str  # 대본이 바라는 종류(upload_video | upload | card | gen_image)
    prompt: str  # 장면 지시문(visual.prompt)
    full_prompt: str  # [지시문 복사]: 장면 지시문 + 한 편 공통 화풍 + 고정 문구(9:16·기준 그림 유지·글자 없음). 카드면 빈 값
    scene_seconds: float
    asset_id: int | None
    asset_kind: str  # 지금 붙은 것의 종류(없으면 빈 값)
    file_v: str = ""  # 파일 주소의 v(파일이 바뀌면 달라진다, thumbs.version)
    has_file: bool
    ready: bool
    clip_seconds: float  # 영상 조각 길이
    video_plan: dict | None  # {scene_seconds, take_seconds, freeze_seconds, trimmed_seconds}
    quality_warnings: list[str]
    card: dict | None  # 글자 카드면 {main, sub}
    # 속이 드러나는 장면(이슈 #140): 두 번째 그림에서 보일 것(없으면 빈 값), 그 그림의 상태 {asset_id, status, error, has_file}
    reveal: str = ""
    after: dict | None = None
    change: str = ""  # 그 장면에서 달라지는 것 한 줄 "A → B"(#159, 예전 장면은 빈 값)
    # 인형 장면을 그림을 보고 고쳤으면(#186) 짧은 한 줄과, 펼치면 보일 지적들(고칠 방법은 뺀다. #191)
    looked: str = ""
    looked_more: list[str] = []


class ShortformOut(BaseModel):
    id: int
    status: str
    status_label: str
    next_action: str  # 사람 차례면 "주제 고르기"·"대본 확인"·"그림·목소리 고르기"·"영상 확인", 아니면 빈 값
    working: bool  # 워커 차례(대기·하는 중)
    queue_ahead: int | None = None  # 줄에 서 있을 때 앞에 있는 편 수(하는 중 포함, 이슈 #154)
    error: str
    seed: str
    candidates: list[dict]
    topic: str
    title: str
    angle: str
    target_seconds: int
    research: dict
    scenes: list[dict]  # 각 장면의 accent는 예전 편도 채워 보낸다(저장값이 없으면 낱말 규칙, accent.with_accents)
    accents: list[dict]  # 강조 색 여섯 가지(name·rgb·label·use)
    options: dict
    assets: list[AssetOut]
    picture_look: dict  # 그림 느낌(이슈 #140): {look, suggested, why, drawn, stale, custom}(look.view)
    visual_style: str  # 한 편 공통 화풍 문구([지시문 복사]에 붙는다)
    visuals: list[SceneVisualOut]  # 장면마다 그림·영상 칸
    voice_changed_scenes: list[int] = Field(default_factory=list)  # 목소리를 받은 뒤 문장이 바뀐 장면(#152)
    missing_pictures: list[int]  # 그림·영상 조각이 준비되지 않은 장면 번호
    cut_drop_note: str = ""
    cut_refusals: dict[int, str] = {}  # 대본 확인에서 [이 장면 빼기]를 할 수 없는 장면 → 까닭(#167)
    script_blockers: list[str]  # 승인 ②를 막는 까닭
    approve_line_own: str = ""  # "내가 올리기"를 골랐을 때의 한 줄(jobs.approve_line_own, 이슈 #216)
    approve_line: str = ""  # 승인 ②를 누르면 무엇이 만들어지는지 한 줄(jobs.approve_line, 이슈 #198), 대본 확인에서 주인에게만
    voice_seconds: float
    has_voice: bool
    video_seconds: float
    has_video: bool
    description: str
    topic_approved_at: datetime | None
    script_approved_at: datetime | None
    final_approved_at: datetime | None
    cost_estimate_krw: int
    cost_usd: float
    owner: OwnerOut | None
    can_edit: bool
    created_at: datetime
    updated_at: datetime
    # 뮤즈 목소리(12-21 #95, 한 편 보기에만): {request, result, stale, blocked, last}(muse.shortform_voice_view)
    muse_voice: dict | None = None
    # 목소리 먼저(12-23 #122, 한 편 보기에서 주인에게만): narration.view
    narration: dict | None = None
    finish: dict | None = None  # 초안 → 확정 → 고화질(이슈 #179): {stage, label, can_confirm, can_approve}(finish.view). 그 차례를 쓰지 않는 편은 null
    motion: dict | None = None  # 그림 움직임(이슈 #128, 한 편 보기에만): motion.view
    sound: dict | None = None  # 소리(이슈 #147): soundtrack.view
    voice_pace: dict | None = None  # 목소리 빠르기(이슈 #147): pace.view
    final_review: dict | None = None  # 완성본 검수(이슈 #147): {items: [{n, at, why}], checked, opening: {still, stay, why}}, 영상 확인에서만
    rewriting: bool = False  # [대본만 다시 쓰기] 중(#142). scenes·research는 아직 예전 대본
    rewriting_change: str = ""  # 다시 쓰는 까닭: script | research | topic(depends.CHANGES)
    pasted: dict | None = None  # 직접 써서 붙여 넣은 대본이면(#211) {filled, filling, error}(paste.view)
    previous_script: dict | None = None  # 되돌릴 수 있는 이전 대본 {first, scenes, at}(rewrite.previous_view)
    older_scripts: list[dict] = []  # 올린 파일·목소리가 들어 남겨 둔 더 예전 대본 [{key, first, scenes, at, topic, uploads, voice}](rewrite.older_view)
    script_topic: dict | None = None  # 지금 대본이 다른 주제의 것이면 그 {topic, title, angle}(새 주제로 조사하는 중이거나 실패함)
    old_video: bool = False  # has_video의 영상이 예전 것이다: 돌아가 고치는 중이고 새 영상이 나오면 바뀐다(#145)
    undo: dict | None = None  # [돌아가기 취소]를 할 수 있으면 {at, unchanged}(undo.view)
    mood: str = "plain"  # 고른 이야기 분위기 plain | absurd(#180). 지금 대본의 것은 script_mood(바꿔 쓰는 동안 다르다)
    script_mood: str = "plain"
    continues: dict | None = None  # [이어서 만들기]로 만든 편이면 앞 편 {id, title}
    can_continue: bool = False  # [이어서 만들기]를 할 수 있다(병맛 대본을 승인한 뒤)
    changes: dict[str, dict] = {}  # 바꿀 것마다 {remake, keep}(depends.preview): 누르기 전에 보여 준다


class ListThumb(BaseModel):
    """목록 줄의 작은 그림: 그림 파일이 있는 첫 장면(올린 영상 조각은 빼고). 주소는 /scenes/{n}/file?v={file_v}."""
    n: int
    file_v: str


class ListDollWaiting(BaseModel):
    waiting: str


class ListMotion(BaseModel):
    """motion.view에서 목록의 '지금 하는 일' 한 줄이 읽는 것만."""
    working: bool
    waiting_turn: bool
    eta_seconds: float
    agent_state: str
    doll: ListDollWaiting | None


class ListFinish(BaseModel):
    stage: str


class ListPasted(BaseModel):
    filling: bool


class ShortformListItem(BaseModel):
    """목록 한 줄: 목록 화면(frontend/app/shortform/page.tsx)이 읽는 칸만(이슈 #223). 대본·그림 칸·조사 자료는 한 편 보기에서만 보낸다."""
    id: int
    status: str
    status_label: str
    next_action: str
    working: bool
    queue_ahead: int | None
    error: str  # 앞 LIST_ERROR_MAX자(화면은 첫 줄을 두 줄까지만 보인다)
    seed: str
    topic: str
    title: str
    mood: str
    rewriting: bool
    pasted: ListPasted | None
    scene_count: int
    scene_texts: list[str]  # 앞 두 장면의 글
    thumb: ListThumb | None
    video_seconds: float
    has_video: bool
    motion: ListMotion | None  # 일하는 인형 편에만
    finish: ListFinish | None
    owner: OwnerOut | None
    can_edit: bool
    created_at: datetime


LIST_ERROR_MAX = 300


class UsageOut(BaseModel):
    """화면 위 "이번 달 쓴 돈 ○○원 / 상한 ○○원"과 새로 만들기·AI 그림·AI 음성을 쓸 수 있는지."""
    month_spent_krw: int
    month_spent_mine_krw: int
    budget_krw: int
    left_krw: int
    image_off: str  # 비면 AI 그림을 만들 수 있다
    tts_off: str  # 비면 AI 음성을 만들 수 있다
    paid_on: bool = False  # 돈 드는 제공자를 쓸 수 있거나 이번 달 쓴 돈이 있을 때만 True(화면이 쓴 돈 칸을 보일지)


def _asset_out(sf: models.Shortform, asset: models.ShortformAsset) -> AssetOut:
    meta = assets.meta_of(sf, asset.id)
    prompt = "" if asset.kind == models.SF_ASSET_DOLL else asset.prompt  # 인형 장면의 설명(JSON 수천 자)은 화면이 쓰지 않는다
    return AssetOut(
        id=asset.id, scene_no=asset.scene_no, kind=asset.kind, status=asset.status, error=doll.plain(asset.error) if asset.kind == models.SF_ASSET_DOLL else asset.error,
        provider=asset.provider, model=asset.model, prompt=prompt, has_file=bool(asset.path), seconds=asset.seconds,
        cost_usd=asset.cost_usd, ai_generated=asset.ai_generated, width=int(meta.get("width") or 0),
        height=int(meta.get("height") or 0), quality_warnings=list(meta.get("warnings") or []), created_at=asset.created_at,
    )


def _status_label(sf: models.Shortform, moving: dict | None) -> str:
    if moving:
        return moving.get("label") or f"움직임 만드는 중 {moving['done']}/{moving['total']}"
    return paste.FILLING if paste.filling(sf) else states.label(sf.status)


def _working(sf: models.Shortform) -> bool:
    return sf.status in states.QUEUED or sf.status in states.WORKING


def shortform_out(sf: models.Shortform, user: models.User, muse_voice: dict | None = None,
                  narration_view: dict | None = None, motion_view: dict | None = None,
                  moving: dict | None = None, queue_ahead: int | None = None) -> ShortformOut:
    owner = sf.owner
    mine = sf.owner_id == user.id
    blockers = review.script_blockers(sf) if sf.status == models.SF_SCRIPT_REVIEW else []
    return ShortformOut(
        id=sf.id, status=sf.status, status_label=_status_label(sf, moving), next_action=states.NEXT_ACTION.get(sf.status, ""),
        working=_working(sf), queue_ahead=queue_ahead, error=doll.plain(sf.error), seed=sf.seed,
        candidates=list(sf.candidates or []), topic=sf.topic, title=sf.title, angle=sf.angle,
        target_seconds=sf.target_seconds, research=dict(sf.research or {}), scenes=refit.with_stale(accent.with_accents(sf.scenes)), accents=accent.palette_out(),
        options=_shown_options(sf), assets=[_asset_out(sf, a) for a in sf.assets],
        picture_look=look.view(sf), visual_style=assets.style_of(sf), visuals=[SceneVisualOut(**v) for v in assets.scene_visuals(sf)],
        missing_pictures=jobs.missing_pictures(sf) if sf.scenes else [],
        voice_changed_scenes=jobs.changed_since_voice(sf),
        cut_refusals=cut.refusals(sf), cut_drop_note=cut.drop_note(sf),
        script_blockers=blockers, approve_line=jobs.approve_line(sf) if mine and sf.status == models.SF_SCRIPT_REVIEW and not blockers else "",
        approve_line_own=jobs.approve_line_own(sf) if mine and sf.status == models.SF_SCRIPT_REVIEW and not blockers else "",
        voice_seconds=sf.voice_seconds, has_voice=bool(sf.voice_path), video_seconds=sf.video_seconds,
        has_video=bool(sf.video_path), description=sf.description, topic_approved_at=sf.topic_approved_at,
        script_approved_at=sf.script_approved_at, final_approved_at=sf.final_approved_at,
        cost_estimate_krw=sf.cost_estimate_krw, cost_usd=sf.cost_usd,
        owner=OwnerOut(id=owner.id, display_name=owner.display_name) if owner else None, can_edit=mine,
        created_at=sf.created_at, updated_at=sf.updated_at, muse_voice=muse_voice, narration=narration_view,
        finish=finish.view(sf), motion=motion_view, sound=soundtrack.view(sf), final_review=final_review.view(sf), voice_pace=pace.view(sf),
        rewriting=bool(rewrite.marker(sf)), pasted=paste.view(sf), previous_script=rewrite.previous_view(sf),
        rewriting_change=str(rewrite.marker(sf).get("change") or "") if rewrite.marker(sf) else "", older_scripts=rewrite.older_view(sf),
        script_topic=rewrite.topic_of(sf) if (sf.options or {}).get(rewrite.TOPIC_KEY) else None,
        old_video=bool(sf.video_path) and sf.status not in (models.SF_FINAL_REVIEW, models.SF_APPROVED, models.SF_CANCELLED),
        mood=mood.wanted(sf), script_mood=mood.written(sf), can_continue=mine and not mood.continue_refusal(sf),
        continues={"id": before.get("id"), "title": before.get("title")} if (before := mood.previous_episode(sf)) else None,
        undo=undo.view(sf), changes=depends.preview(sf) if sf.scenes else {},
    )


def _query():
    return select(models.Shortform).options(selectinload(models.Shortform.owner), selectinload(models.Shortform.assets))


def _fresh(session: Session, shortform_id: int, user: models.User) -> ShortformOut:
    session.expire_all()
    sf = session.scalars(_query().where(models.Shortform.id == shortform_id)).one()
    # 뮤즈 목소리 칸은 주인에게만(요청·메모는 주인 것: 다른 사람에게는 보이지 않는다)
    moving = dict(motion_view=motion.view(session, sf), moving=motion.progress(session, sf),
                  queue_ahead=jobs.queue_ahead(session, sf))
    if sf.owner_id != user.id:
        return shortform_out(sf, user, **moving)
    return shortform_out(sf, user, muse.shortform_voice_view(session, sf), narration.view(session, sf), **moving)


def _get(shortform_id: int, session: Session, user: models.User, *, write: bool = True) -> models.Shortform:
    # 잠글 때는 새로 읽는다(같은 세션에 이미 읽은 행이 있으면 잠가도 옛 값이 남는다)
    sf = session.get(models.Shortform, shortform_id, with_for_update=write, populate_existing=write)
    if sf is None:
        raise HTTPException(404, "숏폼을 찾을 수 없어요")
    if write and sf.owner_id != user.id:
        raise HTTPException(403, "다른 사람 숏폼은 볼 수만 있어요")
    return sf


def _for_action(shortform_id: int, data: Action, session: Session, user: models.User) -> models.Shortform:
    sf = _get(shortform_id, session, user)
    _check_not_stale(sf, data.base_updated_at)
    return sf


def _move(sf: models.Shortform, new: str) -> None:
    try:
        states.move(sf, new)
    except states.StateError as exc:
        raise HTTPException(409, str(exc))


def _lock_budget(session: Session) -> None:
    try:
        budget.lock(session)
    except budget.LockBusy as exc:
        raise HTTPException(503, str(exc))


def _shown_options(sf: models.Shortform) -> dict:
    """화면에 줄 options. 다시 쓰기용 사본과 원본 목소리의 낱말 시간(수백 줄)은 뺀다."""
    options = {k: v for k, v in (sf.options or {}).items() if k not in (*rewrite.PRIVATE_KEYS, mood.CONTINUE_KEY)}
    if isinstance(options.get("voice"), dict):
        options["voice"] = {k: v for k, v in options["voice"].items() if k != pace.RAW}
    options.pop(doll.KEY, None)  # 등장인물표와 대본 사본(이슈 #179). 걸린 시간은 motion.doll로 보낸다
    return options


def _commit_files(session: Session, sf: models.Shortform, user: models.User, stage: str, old: list[str],
                  new_files: list[str] = ()) -> ShortformOut:
    """커밋하고 버린 파일을 지운다(커밋한 뒤에: 실패해 되돌려도 예전 파일은 남게). 커밋이 실패하면 새로 만든 파일을 지운다.
    파일은 업로드 폴더 기준이고 숏폼 폴더 안 것만 지운다(jobs.unlink_files). 아직 쓰는 것과 치워 둔 것이 쥔 것은 빼고(kept.unused, #145)."""
    shortform_id, old = sf.id, kept.unused(sf, old)
    try:
        doll.close_left(session, sf)
        session.commit()
    except BaseException:
        session.rollback()
        jobs.unlink_files(new_files)
        raise
    logger.info("shortform %s", stage, extra=_log(shortform_id, f"shortform_{stage}"))
    jobs.unlink_files(old)
    return _fresh(session, shortform_id, user)


def _commit(session: Session, sf: models.Shortform, user: models.User, stage: str) -> ShortformOut:
    doll.close_left(session, sf)
    session.commit()
    logger.info("shortform %s", stage, extra=_log(sf.id, f"shortform_{stage}"))
    return _fresh(session, sf.id, user)


# ---------- 목록·보기·만들기 ----------

@router.get("/shortforms/usage", response_model=UsageOut)
def shortform_usage(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> UsageOut:
    spent = budget.month_spent_krw(session)
    return UsageOut(
        month_spent_krw=spent, month_spent_mine_krw=budget.month_spent_krw(session, owner_id=user.id),
        budget_krw=budget.budget_krw(), left_krw=budget.budget_left_krw(session),
        image_off=providers.image_off_reason(), tts_off=providers.tts_off_reason(),
        paid_on=providers.paid_on() or spent > 0,
    )


@router.get("/shortforms", response_model=list[ShortformListItem])
def list_shortforms(
    scope: Literal["all", "mine", "others"] = "mine",
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> list[ShortformListItem]:
    query = _query().where(_scope_filter(models.Shortform, scope, user)).order_by(models.Shortform.id.desc())
    # 목록이 안 쓰는 큰 칸은 DB에서 읽지 않는다
    query = query.options(defer(models.Shortform.research), defer(models.Shortform.candidates), defer(models.Shortform.description))
    return [_list_item(session, sf, user) for sf in session.scalars(query)]


def _list_item(session: Session, sf: models.Shortform, user: models.User) -> ShortformListItem:
    owner = sf.owner
    moving = motion.progress(session, sf)
    scenes = sf.scenes or []
    return ShortformListItem(
        id=sf.id, status=sf.status, status_label=_status_label(sf, moving), next_action=states.NEXT_ACTION.get(sf.status, ""),
        working=_working(sf), queue_ahead=jobs.queue_ahead(session, sf), error=doll.plain(sf.error)[:LIST_ERROR_MAX],
        seed=sf.seed, topic=sf.topic, title=sf.title, mood=mood.wanted(sf), rewriting=bool(rewrite.marker(sf)),
        pasted=ListPasted(filling=True) if paste.filling(sf) else None,
        scene_count=len(scenes), scene_texts=[str(scene.get("text") or "") for scene in scenes[:2]], thumb=_list_thumb(sf),
        video_seconds=sf.video_seconds, has_video=bool(sf.video_path), motion=_list_motion(session, sf),
        finish=ListFinish(stage=finish.of(sf)) if sf.status in finish.SHOWN and finish.of(sf) else None,
        owner=OwnerOut(id=owner.id, display_name=owner.display_name) if owner else None, can_edit=sf.owner_id == user.id,
        created_at=sf.created_at,
    )


def _list_thumb(sf: models.Shortform) -> ListThumb | None:
    """장면 순서로 첫 그림 파일. 고르는 법은 assets.scene_visuals의 has_file·asset_kind·file_v와 같다(파일은 열지 않는다)."""
    live = jobs.live_assets(sf)
    for index, scene in enumerate(sf.scenes or [], start=1):
        n = int(scene.get("n") or index)
        asset = live.get(n)
        if asset is not None and asset.path and asset.kind != models.SF_ASSET_UPLOAD_VIDEO:
            return ListThumb(n=n, file_v=thumbs.version(asset.id, asset.path))
    return None


def _list_motion(session: Session, sf: models.Shortform) -> ListMotion | None:
    """목록에서도 인형 편이 무엇을 기다리는지 말한다(이슈 #198): 노트북 프로그램이 꺼져 있는데 'AI 그림을 만들고 있어요'라고 하지 않게.
    일하는 인형 편만 읽는다(나머지 줄에는 쓸 곳이 없다)."""
    if not (_working(sf) and look.is_doll(sf)):
        return None
    return ListMotion.model_validate(motion.view(session, sf))  # 모르는 칸(장면별 진행 등)은 버린다


HOME_SHORTFORMS_TODO_LIMIT = 4
HOME_SHORTFORM_DETAILS = {
    models.SF_TOPIC_WAIT: "주제를 고를 차례예요",
    models.SF_SCRIPT_REVIEW: "대본을 확인할 차례예요",
    models.SF_VOICE_WAIT: "그림과 목소리를 고를 차례예요",
    models.SF_FINAL_REVIEW: "영상이 다 됐어요, 확인해 주세요",
}


@router.get("/home/shortforms", response_model=HomeSummary)
def home_shortforms(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> HomeSummary:
    """홈 '오늘 할 일'의 숏폼(docs/tasks/home.md). 로그인한 사용자 자기 편만, 요약 카드는 없어 stats는 비운다.

    todos: 사람 차례(states.NEXT_ACTION)인 편을 최근 것부터 합쳐 최대 4개. 영상 확인 13, 오류가 남은 편 15, 나머지 18.
    """
    sf = models.Shortform
    query = (
        select(sf)
        .options(load_only(sf.status, sf.title, sf.topic, sf.seed, sf.error, raiseload=True))  # 큰 칸은 읽지 않는다
        .where(sf.owner_id == user.id, sf.status.in_(list(states.NEXT_ACTION)))
        .order_by(sf.updated_at.desc(), sf.id.desc())
        .limit(HOME_SHORTFORMS_TODO_LIMIT)
    )
    todos: list[HomeTodo] = []
    for row in session.scalars(query):
        error = doll.plain(row.error).strip()
        name = (row.title or row.topic or row.seed).strip() or f"숏폼 {row.id}번"
        priority = 15 if error else 13 if row.status == models.SF_FINAL_REVIEW else 18
        todos.append(HomeTodo(key=f"shortform-{row.id}", title=name,
                              detail=error.splitlines()[0][:60] if error else HOME_SHORTFORM_DETAILS[row.status], href=f"/shortform/{row.id}",
                              action="확인하기", priority=priority))
    return HomeSummary(todos=todos, updated_at=now())


@router.post("/shortforms", status_code=201, response_model=ShortformOut)
def create_shortform(data: ShortformCreate, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> ShortformOut:
    seed = data.seed.strip()
    if not data.suggest and not seed:
        raise HTTPException(422, "주제를 한 줄 적어 주세요")
    _lock_budget(session)  # 확인하고 새 줄을 넣기까지(커밋) 다른 새로 만들기를 기다리게 한다
    sf = models.Shortform(
        owner_id=user.id, seed=seed, target_seconds=limits.TARGET_SECONDS, options={},
        status=models.SF_TOPIC_QUEUED if data.suggest else models.SF_TOPIC_WAIT,
    )
    interests = _clean_interests(data.interests)
    if data.suggest and interests:
        sf.options = {"interests": interests}
    mood.put(sf, data.mood)
    if not data.suggest:  # [시작] = 승인 ①
        sf.topic, sf.title, sf.angle = seed, (data.title.strip() or seed)[:100], data.angle
        states.approve(sf, "topic")
    session.add(sf)
    session.flush()
    return _commit(session, sf, user, "created")


@router.get("/shortforms/{shortform_id}", response_model=ShortformOut)
def get_shortform(shortform_id: int, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)) -> ShortformOut:
    _get(shortform_id, session, user, write=False)
    return _fresh(session, shortform_id, user)


@router.delete("/shortforms/{shortform_id}", status_code=204)
def delete_shortform(shortform_id: int, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> None:
    """숏폼과 파일(업로드 폴더의 shortforms/<id>/)을 지운다. 워커가 하는 중이면 409(먼저 그만두거나 되돌린다).
    ai_usage(이미 쓴 돈)는 남긴다(월 상한에 계속 센다). 지운 편도 그날 하루 편 수에 남게 표시 줄을 하나 적는다(#84)."""
    sf = _get(shortform_id, session, user)
    if sf.status in states.WORKING:
        raise HTTPException(409, f"지금 상태({states.label(sf.status)})에서는 지울 수 없어요. 그만둔 뒤 지워 주세요")
    if reason := social_uploads.refuse_delete(session, sf.id):
        raise HTTPException(409, reason)
    budget.record_deleted(session, sf)
    motion.forget_shortform(session, sf.id)
    social_uploads.forget(session, sf.id)
    muse_ids = muse.drop_requests(session, muse.shortform_requests(session, sf.id), user.id)  # 뮤즈 목소리 요청·결과도
    session.delete(sf)
    session.commit()
    shutil.rmtree(jobs.shortform_dir(shortform_id), ignore_errors=True)
    muse.remove_request_disk(muse_ids)
    logger.info("shortform deleted", extra=_log(shortform_id, "shortform_delete"))


# ---------- 주제(승인 ①) ----------

class TopicsRequest(Action):
    mood: Mood | None = None  # 분위기를 바꿔 다시 받기(#180). 안 보내면 골라 둔 것
    seed: str | None = Field(default=None, max_length=200)  # 방향을 바꿔 다시 받기


@router.post("/shortforms/{shortform_id}/topics", response_model=ShortformOut)
def request_topics(shortform_id: int, data: TopicsRequest, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> ShortformOut:
    """주제 후보 다시 받기(지금 후보와 다른 것으로)."""
    sf = _for_action(shortform_id, data, session, user)
    if sf.status != models.SF_TOPIC_WAIT:
        raise HTTPException(409, f"지금 상태({states.label(sf.status)})에서는 주제 후보를 다시 받을 수 없어요")
    if data.mood is not None:
        if data.mood != mood.wanted(sf):
            sf.candidates = []  # 다른 분위기의 후보는 섞지 않는다
        mood.put(sf, data.mood)
    if data.seed is not None:
        sf.seed = data.seed.strip()
    _move(sf, models.SF_TOPIC_QUEUED)
    sf.error = ""
    return _commit(session, sf, user, "topics")


@router.post("/shortforms/{shortform_id}/approve-topic", response_model=ShortformOut)
def approve_topic(shortform_id: int, data: TopicApprove, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)) -> ShortformOut:
    sf = _for_action(shortform_id, data, session, user)
    picked: dict = {}
    if data.candidate is not None:
        candidates = list(sf.candidates or [])
        if data.candidate > len(candidates):
            raise HTTPException(422, "없는 후보예요")
        picked = candidates[data.candidate - 1] or {}
    title = (data.title or str(picked.get("title") or "")).strip()[:100]
    topic = (data.topic or str(picked.get("summary") or "") or title).strip()[:200]
    angle = data.angle or str(picked.get("angle") or "")
    if not topic or not title:
        raise HTTPException(422, "주제와 제목을 적어 주세요")
    wanted = data.mood or mood.wanted(sf)
    written = rewrite.topic_of(sf) if sf.scenes else {}
    whole = wanted == mood.written(sf) and (wanted == mood.ABSURD or bool((sf.research or {}).get("claims") or paste.of(sf)))
    mood.put(sf, wanted)
    if data.detach and mood.previous_episode(sf):
        kept.put(sf, mood.CONTINUE_KEY, None)
        whole = False
    if written and (topic, title) == (written["topic"], written["title"]) and whole:
        # 지금 대본의 주제 그대로: 다시 만들 것이 없다. 조사부터 다시 하려면 대본 단계의 [다시 조사]
        _review_call(lambda: states.approve(sf, "topic"))
        rewrite.put_topic(sf, {"topic": written})
        states.restore(sf, models.SF_SCRIPT_REVIEW)
        sf.error = ""
        return _commit(session, sf, user, "topic_kept")
    if written:  # 지금 대본은 새 대본이 될 때까지 남고, 그 뒤 이전 대본 자리로 간다(#145)
        kept.put(sf, rewrite.TOPIC_KEY, written)
        rewrite.set_wish(sf, "")  # 예전 주제에 넣어 달라던 이야기를 새 주제에 끼우지 않는다
    sf.topic, sf.title, sf.angle = topic, title, angle if angle in ("myth", "fact", "why", "how") else ""
    _review_call(lambda: states.approve(sf, "topic"))
    if written:
        _review_call(lambda: rewrite.start_absurd(sf, "topic") if wanted == mood.ABSURD else rewrite.start_research(sf, "topic"))
    sf.error = ""
    return _commit(session, sf, user, "topic_approved")


class ContinueRequest(BaseModel):
    seed: str = Field(default="", max_length=200)  # 이번에 벌어질 일(비우면 앞 편의 마지막 상황에서 알아서)


@router.post("/shortforms/{shortform_id}/continue", status_code=201, response_model=ShortformOut)
def continue_story(shortform_id: int, data: ContinueRequest, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> ShortformOut:
    """[이어서 만들기](#180): 대본을 승인했거나 완성한 병맛 편의 등장인물과 마지막 상황을 이어받은 새 편. 바로 대본을 쓴다. 앞 편은 그대로."""
    before = _get(shortform_id, session, user)
    if reason := mood.continue_refusal(before):
        raise HTTPException(409, reason)
    _lock_budget(session)
    title = (before.title or before.topic).strip()
    seed = data.seed.strip()
    sf = models.Shortform(owner_id=user.id, seed=seed, target_seconds=limits.TARGET_SECONDS, status=models.SF_TOPIC_WAIT,
                          options={mood.CONTINUE_KEY: mood.continue_from(before)})
    mood.put(sf, mood.ABSURD)
    sf.topic = seed or f"{title} 다음 이야기"
    sf.title = sf.topic[:100]
    sf.angle = ""
    states.approve(sf, "topic")
    session.add(sf)
    session.flush()
    return _commit(session, sf, user, "continued")


# ---------- 대본·사실(승인 ②) ----------

class WishAction(Action):
    """wish는 "꼭 넣을 이야기"(#159): 조사와 대본 지시문에 같이 들어간다. 안 보내면 적어 둔 그대로, 빈 글이면 지운다."""
    wish: str | None = Field(default=None, max_length=stories.WISH_MAX)


@router.post("/shortforms/{shortform_id}/research", response_model=ShortformOut)
def request_research(shortform_id: int, data: WishAction, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> ShortformOut:
    """[다시 조사하고 대본 쓰기]: 조사부터 다시(0원). 대본 확인·그림·목소리 고르기·영상 확인·완성에서(#159). 새 대본이 다 될 때까지 지금
    대본·그림·영상·승인은 그대로 두고, 바뀐 뒤에도 대본은 이전 대본으로, 영상은 새 영상이 나올 때까지 남긴다. 지어낸 이야기(병맛)에는
    조사가 없어 409(담백하게로 바꾸는 것은 /rewrite의 mood)."""
    sf = _for_action(shortform_id, data, session, user)
    if sf.scenes and mood.written(sf) == mood.ABSURD:
        raise HTTPException(409, "지어낸 이야기에는 조사할 사실이 없어요. 대본을 다시 쓰거나 담백하게로 바꿔 주세요")
    _review_call(lambda: rewrite.start_research(sf))
    rewrite.set_wish(sf, data.wish)
    return _commit(session, sf, user, "research_again")


class RewriteRequest(WishAction):
    """[대본만 다시 쓰기]. hook은 후보 가운데 하나나 직접 적은 첫마디(비우면 첫마디 후보부터 다시). 길이는 rewrite.start가 본다(넘으면 422)."""
    hook: str = Field(default="", max_length=limits.TEXT_MAX * 3)
    mood: Mood | None = None  # 이야기 분위기를 바꿔 다시 쓰기(#180). 안 보내면 지금 대본의 분위기 그대로


@router.post("/shortforms/{shortform_id}/rewrite", response_model=ShortformOut)
def rewrite_script(shortform_id: int, data: RewriteRequest, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> ShortformOut:
    """[대본만 다시 쓰기](#142, 0원): 찾아 둔 사실은 그대로 두고 대본 쓰기 → 사실 확인만 다시. 대본 확인·그림·목소리 고르기·영상 확인에서.
    새 대본이 다 될 때까지 아무것도 지우지 않는다. 완성·그만둔 편, 하는 중, 사실이 없는 편은 409.
    mood(#180): absurd면 조사·사실 확인 없이 병맛 대본을(완성한 편도), 병맛 편에서 plain이면 조사부터 다시 해 담백한 대본을 쓴다."""
    sf = _for_action(shortform_id, data, session, user)
    now = mood.written(sf)
    if (data.mood or now) == mood.ABSURD:
        _review_call(lambda: rewrite.start_absurd(sf))
    elif now == mood.ABSURD:
        _review_call(lambda: rewrite.start_research(sf))
    else:
        _review_call(lambda: rewrite.start(sf, data.hook))
    rewrite.set_wish(sf, data.wish)
    return _commit(session, sf, user, "script_rewrite")


@router.post("/shortforms/{shortform_id}/rewrite/stop", response_model=ShortformOut)
def stop_rewrite(shortform_id: int, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> ShortformOut:
    """[다시 쓰기 그만두기]: 시작한 단계로 그대로 돌아간다(워커가 쓰던 결과는 버린다). 다시 쓰는 중이 아니면 409.
    붙여 넣은 대본을 채우던 중이면(#211) 채우기만 멈추고 대본은 그대로 둔다.
    워커가 걸음마다 시각을 바꾸므로 base_updated_at은 보지 않는다."""
    sf = _get(shortform_id, session, user)
    _review_call(lambda: paste.halt(session, sf) if paste.filling(sf) else rewrite.stop(session, sf))
    return _commit(session, sf, user, "script_rewrite_stopped")


class PasteRequest(BaseModel):
    """써 둔 대본 붙여 넣기(#211). 한 줄이 장면 하나. 줄 길이·줄 수·제목 길이는 paste.parse가 줄 번호와 함께 말한다(422, 자르지 않는다)."""
    text: str = Field(max_length=paste.TEXT_LIMIT)
    title: str = Field(default="", max_length=paste.TEXT_LIMIT)  # 비우면 첫 줄
    mood: Mood = "plain"


class PasteOver(PasteRequest, Action):
    pass


@router.post("/shortforms/paste", status_code=201, response_model=ShortformOut)
def create_pasted(data: PasteRequest, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)) -> ShortformOut:
    """써 둔 대본으로 새 편(#211): 주제 고르기·조사·대본 쓰기 없이 붙여 넣은 줄이 그대로 대본이 된다. 이어서 워커가 그림 지시만 채운다."""
    _lock_budget(session)
    sf = models.Shortform(owner_id=user.id, seed="", target_seconds=limits.TARGET_SECONDS, status=models.SF_TOPIC_WAIT, options={})
    _review_call(lambda: paste.put(session, sf, data.text, data.title, data.mood))
    session.add(sf)
    session.flush()
    return _commit(session, sf, user, "pasted")


@router.post("/shortforms/{shortform_id}/paste", response_model=ShortformOut)
def paste_script(shortform_id: int, data: PasteOver, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> ShortformOut:
    """이미 있는 편의 대본을 써 둔 것으로 바꾼다(#211). 주제를 고르던 편이면 그 편의 첫 대본이 된다. 지금 대본은 이전 대본으로 남는다."""
    sf = _for_action(shortform_id, data, session, user)
    _refuse_closed(sf)
    _review_call(lambda: paste.put(session, sf, data.text, data.title, data.mood))
    return _commit(session, sf, user, "pasted")


@router.post("/shortforms/{shortform_id}/paste/fill", response_model=ShortformOut)
def fill_pasted(shortform_id: int, data: Action, session: Session = Depends(get_session),
                user: models.User = Depends(current_user)) -> ShortformOut:
    """[다시 하기](#211): 붙여 넣은 대본에 그림 지시·말하는 이를 다시 채운다(0원). 문장은 바꾸지 않는다."""
    sf = _for_action(shortform_id, data, session, user)
    _refuse_closed(sf)
    _review_call(lambda: paste.again(sf))
    return _commit(session, sf, user, "paste_fill")


class TitleChoice(Action):
    accept: bool


@router.post("/shortforms/{shortform_id}/new-title", response_model=ShortformOut)
def choose_new_title(shortform_id: int, data: TitleChoice, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> ShortformOut:
    """대본이 제안한 좁힌 제목(research.story.new_title, #159)을 받아들이거나(accept) 지금 제목으로 둔다. 대본 확인에서만, 제안이 없으면 409."""
    sf = _for_action(shortform_id, data, session, user)
    _review_call(lambda: review.choose_title(sf, data.accept))
    return _commit(session, sf, user, "title_chosen")


class TitleRequest(Action):
    title: str = Field(max_length=rewrite.TITLE_MAX * 2)


@router.post("/shortforms/{shortform_id}/title", response_model=ShortformOut)
def edit_title(shortform_id: int, data: TitleRequest, session: Session = Depends(get_session),
               user: models.User = Depends(current_user)) -> ShortformOut:
    """[제목 고치기](#167, 0원): 대본 확인·그림과 목소리 고르기·영상 확인에서. 상태·승인·대본·그림·목소리·영상은 그대로 두고 숫자 대조만
    다시 한다. 설명란은 볼 때마다 만들어 새 제목을 따른다."""
    sf = _for_action(shortform_id, data, session, user)
    changed: list[bool] = []
    _review_call(lambda: changed.append(rewrite.set_title(sf, data.title)))
    if changed[0] and sf.scenes:
        review.recheck(sf)
    return _commit(session, sf, user, "title_edited")


class PreviousScript(Action):
    key: str = Field(default="", max_length=40)


@router.post("/shortforms/{shortform_id}/previous-script", response_model=ShortformOut)
def restore_previous_script(shortform_id: int, data: PreviousScript, session: Session = Depends(get_session),
                            user: models.User = Depends(current_user)) -> ShortformOut:
    """[이전 대본으로 되돌리기](#142, key를 주면 더 예전 대본 하나로 #145): 다시 쓰기 전 대본과 지금 대본을 맞바꾸고 대본 확인으로(승인 ②·③ 풀림). 함께 치워 둔 그림·목소리도
    돌아온다. 이전 대본이 없거나 완성·그만둔 편, 하는 중이면 409."""
    sf = _for_action(shortform_id, data, session, user)
    _review_call(lambda: rewrite.revert(session, sf, data.key))
    return _commit(session, sf, user, "script_reverted")


@router.post("/shortforms/{shortform_id}/approve-script", response_model=ShortformOut)
def approve_script(shortform_id: int, data: ScriptApprove, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> ShortformOut:
    """승인 ②: 빨강·확인 안 한 노랑·검증 안 한 사실이 있거나, AI 그림 장면이 있는데 그림 제공자가 꺼져 있거나,
    예상 값이 월 상한을 넘으면 409. 승인하면 그림 단계로(올린 그림·글자 카드뿐이면 0원으로 바로 그림·목소리 고르기).
    pictures가 own이면(이슈 #216) 아무것도 만들지 않고 바로 그림·목소리 고르기로 간다. 승인을 막는 조건은 같다."""
    sf = _for_action(shortform_id, data, session, user)
    if sf.status != models.SF_SCRIPT_REVIEW:
        raise HTTPException(409, f"지금 상태({states.label(sf.status)})에서는 승인할 수 없어요")
    blockers = review.script_blockers(sf)
    if blockers:
        raise HTTPException(409, " · ".join(blockers))
    # 그림 지시를 못 맞춘 채 만든 영상은 '그대로'가 아니다: 다시 맞춘다(이슈 #170)
    if undo.unchanged(sf) and not any(refit.stale(scene) for scene in sf.scenes or []):  # 영상 확인에서 돌아와 아무것도 바꾸지 않았다: 영상까지 그대로(#145)
        return _commit_files(session, sf, user, "video_kept", undo.resume(session, sf))
    usd = review.estimate_usd(sf)
    _lock_budget(session)
    reason = budget.spend_reason(session, usd)
    if reason:
        raise HTTPException(409, reason)
    sf.cost_estimate_krw = budget.usd_to_krw(usd)
    refit.clear_notes(sf)  # 지난번에 그림 지시를 못 맞춘 장면은 다시 해 본다(이슈 #170)
    try:
        states.approve(sf, "script")
    except states.StateError as exc:
        raise HTTPException(409, str(exc))
    sf.error = ""
    kept.put(sf, jobs.OWN_PICTURES_KEY, data.pictures == "own")
    if data.pictures == "own":
        _drop_pending_assets(sf)
        refit.leave_pictures(sf)
        _move(sf, models.SF_VOICE_WAIT)
    # 고른 것을 남긴다(다음 편의 기본값). 이미 목소리가 있어 저절로 꺼 둔 체크를 그대로 둔 것은 고른 것으로 세지 않는다
    if data.muse_narration is not None and (data.muse_narration or not narration.voice_ready(session, sf)):
        sf.options = {**(sf.options or {}), narration.AUTO_KEY: data.muse_narration}
    stale, fresh = narration.on_approved(session, sf)  # 대본이 그대로면 받은 목소리를 이어 쓴다(#136)
    # 뮤즈가 이미 이 대본을 읽고 있으면 두 번 맡기지 않는다. 행을 잠근 지금 정한다(커밋한 뒤에는 그 결과가 막 끝났을 수 있다)
    entrust = bool(data.muse_narration) and narration.live_request(session, sf) is None
    out = _commit_files(session, sf, user, "script_approved", stale, fresh)
    return _narration_after_approve(shortform_id, session, user) if entrust else out


def _narration_after_approve(shortform_id: int, session: Session, user: models.User) -> ShortformOut:
    """승인이 커밋된 뒤 목소리도 맡긴다(#122). 실패해도 승인은 그대로 두고 까닭만 options에 적어 보인다."""
    try:
        sf = _get(shortform_id, session, user)
        narration.entrust(session, sf, user, muse.shortform_default_voice(session, sf))
    except Exception as exc:
        session.rollback()
        if not isinstance(exc, HTTPException):
            logger.exception("muse narration not entrusted on approval", extra=_log(shortform_id, "shortform_narration"))
        reason = str(exc.detail) if isinstance(exc, HTTPException) else "서버 오류가 났어요"
        sf = _get(shortform_id, session, user)
        sf.options = {**(sf.options or {}), narration.NOTE_KEY: f"대본은 승인했지만 목소리는 맡기지 못했어요. {reason}"}
        session.commit()
    return _fresh(session, shortform_id, user)


class SceneTextRequest(Action):
    """[문장 고치기]: 장면 글. 길이 검사(강조 표시 빼고 limits.TEXT_MAX자)는 review.edit_scene_text가 한다(넘으면 422)."""
    text: str = Field(max_length=limits.TEXT_MAX * 3)


class ConfirmRequest(Action):
    """노랑 [직접 확인함] 켜기·끄기. item_id는 사실(c…)·대본 확인할 곳(p…)의 id, url은 사람이 확인한 출처(선택)."""
    item_id: str = Field(min_length=1, max_length=40)
    checked: bool = True
    url: str = Field(default="", max_length=1000)


def _refuse_closed(sf: models.Shortform) -> None:
    """완성·그만둔 편은 대본을 다시 열지 않는다(#88 되돌리기와 같은 까닭, 409)."""
    reason = states.back_refusal(sf)
    if reason:
        raise HTTPException(409, reason)


def _review_call(action) -> None:
    """review 함수의 StateError는 409, ValueError는 422로(StateError가 ValueError를 물려받으므로 먼저 본다)."""
    try:
        action()
    except states.StateError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/text", response_model=ShortformOut)
def edit_scene_text(shortform_id: int, scene_no: int, data: SceneTextRequest, session: Session = Depends(get_session),
                    user: models.User = Depends(current_user)) -> ShortformOut:
    """[문장 고치기]: 장면 글을 고치고 코드 대조만 다시 한다(AI 호출 없음). 승인 ② 뒤에 고치면 대본 확인으로 돌아가
    승인 ②·③이 풀린다. 만든 영상은 새 영상이 나올 때까지 예전 영상으로 둔다(#145). 완성·그만둔 편·하는 중이면 409, 비었거나 길면 422."""
    sf = _for_action(shortform_id, data, session, user)
    _refuse_closed(sf)
    before = sf.status
    _review_call(lambda: review.edit_scene_text(sf, scene_no, data.text))
    if sf.status != before:  # 대본 확인으로 되돌아갔으면 아직 만들지 않은 AI 그림은 버린다(/back과 같다)
        _drop_pending_assets(sf)
    return _commit(session, sf, user, "scene_text")


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/cut", response_model=ShortformOut)
def cut_scene(shortform_id: int, scene_no: int, data: Action, session: Session = Depends(get_session),
              user: models.User = Depends(current_user)) -> ShortformOut:
    """[이 장면 빼기](#167, 0원): 대본 확인에서만. 첫·마지막 장면, 그 자리의 하나뿐인 장면, 최소 장면 수면 409와 까닭. 빼기 전 대본은
    이전 대본으로 남는다([뺀 장면 되살리기] = /previous-script)."""
    sf = _for_action(shortform_id, data, session, user)
    _refuse_closed(sf)
    _review_call(lambda: cut.cut(session, sf, scene_no))
    return _commit(session, sf, user, "scene_cut")


@router.post("/shortforms/{shortform_id}/confirm", response_model=ShortformOut)
def confirm_item(shortform_id: int, data: ConfirmRequest, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> ShortformOut:
    """노랑 [직접 확인함](대본 확인 단계에서만). 빨강·초록은 409, 없는 번호·잘못된 주소는 422."""
    sf = _for_action(shortform_id, data, session, user)
    _refuse_closed(sf)
    _review_call(lambda: review.confirm(sf, data.item_id, data.checked, data.url))
    return _commit(session, sf, user, "confirm")


@router.post("/shortforms/{shortform_id}/claims/{claim_id}/remove", response_model=ShortformOut)
def remove_claim(shortform_id: int, claim_id: str, data: Action, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> ShortformOut:
    """[이 사실 빼기]: 빨강 사실을 빼고 코드 대조만 다시(0원). 대본 확인 단계에서만. 빨강이 아니면 409, 없는 번호는 422."""
    sf = _for_action(shortform_id, data, session, user)
    _refuse_closed(sf)
    _review_call(lambda: review.remove_claim(sf, claim_id))
    return _commit(session, sf, user, "claim_remove")


@router.post("/shortforms/{shortform_id}/recheck", response_model=ShortformOut)
def recheck(shortform_id: int, data: Action, session: Session = Depends(get_session),
            user: models.User = Depends(current_user)) -> ShortformOut:
    """[다시 확인]: AI 호출 없이 코드 대조·색만 다시(0원). 대본 확인 단계에서만."""
    sf = _for_action(shortform_id, data, session, user)
    _refuse_closed(sf)
    if sf.status != models.SF_SCRIPT_REVIEW:
        raise HTTPException(409, f"지금 상태({states.label(sf.status)})에서는 다시 확인할 수 없어요")
    review.recheck(sf)
    return _commit(session, sf, user, "recheck")


# ---------- 그림·목소리 → 영상 ----------

@router.post("/shortforms/{shortform_id}/render", response_model=ShortformOut)
def request_render(shortform_id: int, data: RenderRequest, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> ShortformOut:
    """[영상 만들기]: 목소리 방식을 정하고 목소리 → 영상 차례로. 그림·영상 조각이 빠진 장면이 있으면 409."""
    sf = _for_action(shortform_id, data, session, user)
    if sf.status != models.SF_VOICE_WAIT:
        raise HTTPException(409, f"지금 상태({states.label(sf.status)})에서는 영상을 만들 수 없어요")
    stale, fresh = [], []
    missing = jobs.missing_pictures(sf)
    if missing:
        raise HTTPException(409, f"그림·영상이 없는 장면이 있어요: {', '.join(map(str, missing))}. "
                                 "영상 조각이나 그림을 올리거나 글자 카드로 바꿔 주세요")
    if data.voice_mode == jobs.VOICE_AI:
        reason = providers.tts_off_reason()
        if not reason:
            _lock_budget(session)
            reason = budget.spend_reason(session, providers.tts_estimate_usd(jobs.narration(sf)))
        if reason:
            raise HTTPException(409, reason)
        if jobs.pending_voice(sf) or (sf.voice_path and (jobs.voice_mode(sf) != jobs.VOICE_AI or jobs.voice_options(sf).get("name"))):  # 올리거나 받은 목소리는 사람만 뺀다(#145)
            raise HTTPException(409, "AI 음성으로 만들려면 올린 목소리를 먼저 빼 주세요")
    elif data.voice_mode == jobs.VOICE_NONE:
        if sf.voice_path or jobs.pending_voice(sf):
            raise HTTPException(409, "목소리 없이 만들려면 올린 목소리를 먼저 빼 주세요")
    else:
        stale, fresh = narration.reuse(session, sf)  # 받아 두기만 한 목소리가 있으면 그대로 쓴다(#136)
        if not (sf.voice_path or jobs.pending_voice(sf)):
            raise HTTPException(409, "뮤즈에게 목소리를 맡기거나 [목소리 없이]를 골라 주세요")
    options = dict(sf.options or {})
    options["voice"] = {**(options.get("voice") or {}), "mode": data.voice_mode}
    changed = jobs.changed_since_voice(sf) if data.voice_mode == jobs.VOICE_UPLOAD else []
    if changed:
        if not data.keep_voice:  # 한 번 멈춰 묻는다
            jobs.unlink_files(fresh)
            raise HTTPException(409, f"목소리를 받은 뒤 문장이 바뀐 장면이 있어요: {', '.join(map(str, changed))}. "
                                     "그대로 쓰려면 [그래도 만들기]를 눌러 주세요")
        options["voice"][jobs.VOICE_READ] = jobs.read_texts(sf.scenes)  # 알고 정했다: 다시 묻지 않는다
    if not look.is_doll(sf):  # 인형 편은 언제나 움직인다: 고른 것으로 남기면 다음 편의 처음 값이 된다
        options[motion.OPTION_KEY] = motion.default_on(session, sf) if data.motion is None else data.motion
    sf.options = options
    if not data.again and undo.unchanged(sf):  # 돌아가서 바꾼 것이 없다: 목소리·움직임·영상 어느 것도 다시 만들지 않는다(#145)
        return _commit_files(session, sf, user, "video_kept", [*stale, *undo.resume(session, sf)], fresh)
    _move(sf, models.SF_VOICE_QUEUED)
    sf.error = ""
    return _commit_files(session, sf, user, "render_requested", stale, fresh)


# ---------- 목소리(이슈 #4): 올리기·빼기·듣기. 처리·시간 맞추기는 [영상 만들기] 뒤 워커(jobs.VoiceStep) ----------

VOICE_BUSY = (models.SF_VOICE_QUEUED, models.SF_VOICE_WORKING, models.SF_RENDER_QUEUED, models.SF_RENDERING)


def _voice_editable(sf: models.Shortform) -> None:
    """목소리를 바꿀 수 있는 상태인지. 맞추는 중·영상 만드는 중·대본을 다시 쓰는 중(#142)·끝난 편은 409."""
    if rewrite.marker(sf):
        raise HTTPException(409, "대본을 다시 쓰는 중에는 목소리를 바꿀 수 없어요. 끝나거나 그만둔 뒤 바꿔 주세요")
    if sf.status in VOICE_BUSY:
        raise HTTPException(409, f"지금 상태({states.label(sf.status)})에서는 목소리를 바꿀 수 없어요. 끝난 뒤 바꿔 주세요")
    if sf.status in (models.SF_APPROVED, models.SF_CANCELLED):
        raise HTTPException(409, f"지금 상태({states.label(sf.status)})에서는 목소리를 바꿀 수 없어요")


def _drop_voice(sf: models.Shortform) -> tuple[list[str], dict]:
    """목소리 칸을 비운다. (커밋한 뒤 지울 파일: 올린 원본·처리한 소리·뽑다 만 소리, 남길 options["voice"](방식과 뺀 뮤즈 목소리))."""
    pending = jobs.pending_voice(sf)
    # 뽑다 만 소리(워커 결과를 버린 경우 남을 수 있다)까지 지운다
    options = jobs.voice_options(sf)
    old = [r for r in (sf.voice_path, pending, voice.output_for(pending) if pending else "", pace.raw_path(options)) if r]
    values = {"mode": options["mode"]} if options.get("mode") else {}
    removed = options.get("muse_request_id") or options.get(jobs.VOICE_REMOVED_KEY)
    if removed:  # 뺀 뮤즈 목소리는 다시 승인하거나 돌아와도 저절로 꽂지 않는다(#136)
        values[jobs.VOICE_REMOVED_KEY] = removed
    sf.voice_path, sf.voice_seconds, sf.voice_words = "", 0.0, None
    return old, values


def _voice_changed(sf: models.Shortform, values: dict) -> None:
    voice_error = jobs.voice_error(sf)  # 바꾸기 전 경고(options의 warning)로 가른다
    sf.options = {**(sf.options or {}), "voice": values}
    # 목소리 경고·실패 문구만 지운다. 영상 만들기 실패나 다른 단계 까닭은 둔다(#84)
    if sf.status in (models.SF_VOICE_WAIT, models.SF_FINAL_REVIEW) and voice_error:
        sf.error = ""
    if sf.status == models.SF_FINAL_REVIEW:  # 만든 영상은 예전 목소리 것: 그림·목소리 고르기로(승인 ③ 풀림)
        try:
            depends.leave(sf, "voice")
        except states.StateError as exc:
            raise HTTPException(409, str(exc))


@router.post("/shortforms/{shortform_id}/voice", response_model=ShortformOut)
def upload_voice(
    shortform_id: int, file: UploadFile = File(...), base_updated_at: str | None = Form(default=None),
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> ShortformOut:
    """목소리 파일 하나를 올린다(있으면 바꾼다: 예전 소리는 지운다). 직접 녹음·뮤즈 목소리 등 mp4·mov·m4a·mp3·wav.
    소리 뽑기·낱말 시간 찾기·장면 길이 맞추기는 [영상 만들기] 뒤 워커가 한다."""
    sf = _get(shortform_id, session, user)
    _check_not_stale(sf, base_updated_at)
    _voice_editable(sf)
    original = Path(file.filename or "").name[:300]
    root = Path(get_settings().upload_dir)
    try:
        source, _ = voice.save(file.file, original, jobs.shortform_dir(sf.id) / voice.FOLDER, root,
                               voice.MAX_MB * 1024 * 1024)
    except voice.VoiceError as exc:
        raise HTTPException(exc.status, str(exc))
    try:
        undo.keep(sf)
        old, values = _drop_voice(sf)
        _voice_changed(sf, {**values, "mode": jobs.VOICE_UPLOAD, "source": source, "name": original,
                            jobs.VOICE_READ: jobs.read_texts(sf.scenes)})
    except BaseException:
        session.rollback()
        jobs.unlink_files([source])
        raise
    return _commit_files(session, sf, user, "voice_uploaded", old, [source])


@router.delete("/shortforms/{shortform_id}/voice", response_model=ShortformOut)
def delete_voice(shortform_id: int, base_updated_at: str | None = None, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> ShortformOut:
    """목소리를 뺀다(목소리 없이 만들기 전에, 또는 다시 올리기 전에)."""
    sf = _get(shortform_id, session, user)
    _check_not_stale(sf, base_updated_at)
    _voice_editable(sf)
    undo.keep(sf)
    old, values = _drop_voice(sf)
    _voice_changed(sf, values)
    return _commit_files(session, sf, user, "voice_deleted", old)


class PaceRequest(Action):
    speed: Literal["slow", "normal", "fast"]


@router.post("/shortforms/{shortform_id}/voice/pace", response_model=ShortformOut)
def set_voice_pace(shortform_id: int, data: PaceRequest, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> ShortformOut:
    """목소리 빠르기(이슈 #147). 화면에서는 부르지 않는다(#153: 다음 [영상 만들기]는 늘 보통). 받은 원본에서 바로 다시 맞춘다(뮤즈에 다시 맡기지 않는다). 아직 처리 전인 올린 목소리는 고른 값만 적어 두고
    [영상 만들기]가 그 빠르기로 맞춘다. 만든 영상이 있으면 다시 만들어야 해서 그림·목소리 단계로 돌아간다."""
    sf = _get(shortform_id, session, user)
    _check_not_stale(sf, data.base_updated_at)
    _voice_editable(sf)
    if pace.view(sf) is None:
        raise HTTPException(409, "빠르기를 맞출 목소리가 없어요")
    source = pace.source_of(sf, data.speed)
    if source is None:
        sf.options = {**(sf.options or {}), pace.KEY: data.speed}
        return _commit_files(session, sf, user, "voice_pace", [])
    try:
        path, made = pace.make(source, {"job_id": f"shortform-{sf.id}", "stage": "shortform_voice"})
    except (pace.PaceError, OSError, ValueError):
        logger.warning("shortform voice pace failed", exc_info=True, extra={"job_id": f"shortform-{sf.id}", "stage": "shortform_voice"})
        raise HTTPException(502, "빠르기를 맞추지 못했어요. 지금 목소리는 그대로예요")
    try:
        undo.keep(sf)
        before, options = sf.voice_path, jobs.voice_options(sf)
        sf.voice_path, sf.voice_seconds, sf.voice_words = path, made.seconds, made.words
        fit = voice.timing(sf.scenes, made.words, made.seconds)
        sf.scenes = voice.with_seconds(sf.scenes, fit.seconds)
        notes = (str(options.get("heard_note") or ""), voice.length_note(made.seconds))
        options.update({pace.RAW: {"path": source.path, "seconds": source.seconds, "words": source.words}, pace.INFO: made.info,
                        "note": " ".join(n for n in notes if n), "matched": fit.matched, "approx": fit.approx})
        if options.get("warned") == before:  # 이미 본 '대본과 달라요' 경고를 빠르기 때문에 또 띄우지 않는다
            options["warned"] = path
        sf.options = {**(sf.options or {}), pace.KEY: data.speed}
        warning = jobs.voice_error(sf) and sf.error
        _voice_changed(sf, options)
        if warning and options.get("warning"):
            sf.error = warning
    except BaseException:
        session.rollback()
        jobs.unlink_files([path])
        raise
    return _commit_files(session, sf, user, "voice_pace", [before], [path])  # 원본과, 이전 대본(#142)이 같이 쓰는 소리는 남긴다


@router.get("/shortforms/{shortform_id}/voice/file")
def get_voice_file(shortform_id: int, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> FileResponse:
    """처리한 목소리(m4a, AI 음성은 wav). 다른 사람 숏폼도 듣기는 된다."""
    sf = _get(shortform_id, session, user, write=False)
    path = Path(get_settings().upload_dir) / sf.voice_path if sf.voice_path else None
    if path is None or not path.is_file():
        raise HTTPException(404, "목소리 파일이 없어요")
    return FileResponse(path, media_type=voice.media_type(sf.voice_path))


@router.post("/shortforms/{shortform_id}/approve-final", response_model=ShortformOut)
def approve_final(shortform_id: int, data: Action, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)) -> ShortformOut:
    """승인 ③: 완성 영상 확인. 내려받기·설명란 복사가 열린다(이슈 #7)."""
    sf = _for_action(shortform_id, data, session, user)
    try:
        states.approve(sf, "final")
    except states.StateError as exc:
        raise HTTPException(409, str(exc))
    sf.error = ""
    self_fix.accept(session, sf)  # AI가 고친 영상을 예전 것과 견주는 중이었으면 보고 승인한 새 영상으로
    self_fix.settle(sf)
    return _commit_files(session, sf, user, "final_approved", motion.drop_files(session, sf))  # 완성본은 다시 만들지 않는다


def _voice_from_video(session: Session, sf: models.Shortform, user: models.User, stage: str) -> ShortformOut:
    """예전 방식 목소리 판만 있는 편(#136): 새 영상이 나오면 그 판은 지워지므로 소리를 옮겨 목소리 걸음부터 간다(움직임은 그 끝에서 연다)."""
    _move(sf, models.SF_VOICE_WAIT)
    stale, fresh = narration.reuse(session, sf)
    if not fresh:  # 옮기지 못한 채 새 영상을 만들면 받은 목소리가 지워진다
        raise HTTPException(503, "받은 목소리를 옮기지 못했어요. 잠시 뒤 다시 눌러 주세요")
    _move(sf, models.SF_VOICE_QUEUED)
    sf.error = ""
    return _commit_files(session, sf, user, stage, stale, fresh)


@router.post("/shortforms/{shortform_id}/motion", response_model=ShortformOut)
def change_motion(shortform_id: int, data: MotionRequest, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)) -> ShortformOut:
    """영상 확인에서 고른 장면의 움직임을 다시 만들거나 빼고 영상을 다시 만든다(이슈 #128). 목소리·자막 시간은 그대로라 목소리 걸음을
    거치지 않는다(돈 드는 호출 없음. 예전 방식 목소리 판만 있는 편은 그 소리를 넣으려고 거친다).
    영상 확인이 아니거나, 움직임을 넣을 수 없는 장면이거나, 다시 만들 프로그램이 꺼져 있으면 409."""
    sf = _for_action(shortform_id, data, session, user)
    if sf.status != models.SF_FINAL_REVIEW:
        raise HTTPException(409, assets.edit_refusal(sf) or "영상 확인에서만 움직임을 바꿀 수 있어요")
    undo.keep(sf)
    reason = motion.change(session, sf, sorted(set(data.redo)), sorted(set(data.off)))
    if reason:
        raise HTTPException(409, reason)
    if narration.only_in_video(session, sf):
        return _voice_from_video(session, sf, user, "motion_changed")
    _move(sf, models.SF_RENDER_QUEUED)
    sf.error = ""
    motion.begin(session, sf, only=set(data.redo))
    return _commit(session, sf, user, "motion_changed")


def _again_from_review(session: Session, sf: models.Shortform) -> None:
    """영상 확인에서 목소리·자막은 그대로 두고 장면 영상만 다시 만들기 전에: 지금 모습을 남기고 AI가 하려던 고치기는 끝낸다."""
    if narration.only_in_video(session, sf):
        raise HTTPException(409, "받은 목소리가 이 영상에만 들어 있어요. 영상 탭의 [그림 고치기]를 누르고 영상을 한 번 다시 만든 뒤 해 주세요")
    undo.keep(sf)
    self_fix.settle(sf)


@router.post("/shortforms/{shortform_id}/high-quality", response_model=ShortformOut)
def make_high_quality(shortform_id: int, data: Action, session: Session = Depends(get_session),
                      user: models.User = Depends(current_user)) -> ShortformOut:
    """[고화질로 만들기](이슈 #179): 저화질 초안을 확정하고 같은 내용을 고화질로 다시 만든다. 목소리·자막은 그대로. 초안이 아니면 409."""
    sf = _for_action(shortform_id, data, session, user)
    if reason := finish.confirm_refusal(sf):
        raise HTTPException(409, reason)
    _again_from_review(session, sf)
    finish.confirm(sf)
    _move(sf, models.SF_RENDER_QUEUED)
    sf.error = ""
    jobs.put_sound(sf, remix=None)
    motion.begin(session, sf)
    return _commit(session, sf, user, "high_quality")


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/remake", response_model=ShortformOut)
def remake_scene(shortform_id: int, scene_no: int, data: RemakeRequest, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> ShortformOut:
    """[이 장면 다시 짜기](이슈 #179): 인형 편의 한 장면만 장면 설명부터 다시 쓴다. 영상 확인이면 지금 화질로 그 장면만 다시 그려 영상을 새로
    만들고(못 만들면 보던 영상 그대로), 그림·목소리 고르기면 한 장만 다시 그린다."""
    sf = _for_asset_edit(shortform_id, scene_no, data.base_updated_at, session, user)
    if not look.is_doll(sf):
        raise HTTPException(409, "움직이는 인형 편에서만 장면을 다시 짤 수 있어요")
    if reason := doll.remake_refusal(sf, scene_no):
        raise HTTPException(409, reason)
    wish = " ".join(data.wish.split())
    if sf.status != models.SF_FINAL_REVIEW:
        return _queue_ai_images(session, sf, user, [scene_no], "doll_remake", wish=wish)
    _again_from_review(session, sf)
    doll.remake(session, sf, {scene_no: wish})
    return _commit(session, sf, user, "doll_remake")


@router.post("/shortforms/{shortform_id}/sound", response_model=ShortformOut)
def change_sound(shortform_id: int, data: SoundRequest, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> ShortformOut:
    """소리 켜기·배경음·크기(이슈 #147). 영상 확인이면 화면은 그대로 두고 소리만 다시 섞는다(장면·움직임·목소리는 다시 만들지 않는다).
    영상을 만들기 전이면 고른 값만 남긴다. 만드는 중·완성·그만둠이면 409."""
    sf = _for_action(shortform_id, data, session, user)
    reason = soundtrack.locked_reason(sf)
    if reason:
        raise HTTPException(409, reason)
    undo.keep(sf)
    jobs.put_sound(sf, on=data.on, bed=data.bed, volume=data.volume)
    if sf.status != models.SF_FINAL_REVIEW:
        return _commit(session, sf, user, "sound_changed")
    if narration.only_in_video(session, sf):
        return _voice_from_video(session, sf, user, "sound_changed")
    _move(sf, models.SF_RENDER_QUEUED)
    sf.error = ""
    jobs.put_sound(sf, remix=sf.video_path)
    return _commit(session, sf, user, "sound_changed")


# ---------- 뮤즈 목소리(12-21 #95) ----------

@router.post("/shortforms/{shortform_id}/muse-voice", response_model=ShortformOut)
def entrust_muse_voice(shortform_id: int, data: MuseVoiceRequest, session: Session = Depends(get_session),
                       user: models.User = Depends(current_user)) -> ShortformOut:
    """[뮤즈에게 목소리 입히기]: 목소리 없이 만든 완성 영상(영상 확인·완성)에 뮤즈가 목소리만 입혀 같은 길이로 돌려준다.
    남의 숏폼 403 · 영상이 없거나 목소리가 들어간 영상·열쇠 없음·뮤즈가 이미 가져감 409 · 모르는 목소리 400.
    숏폼 상태·승인은 바꾸지 않는다(결과는 '목소리 판'으로 따로 보인다)."""
    sf = _for_action(shortform_id, data, session, user)
    voice_name = data.voice.strip() or muse.shortform_default_voice(session, sf)
    muse.entrust_shortform_voice(session, sf, user, voice_name, data.note)
    return _fresh(session, shortform_id, user)


# ---------- 목소리 먼저(12-23 #122) ----------

@router.post("/shortforms/{shortform_id}/narration", response_model=ShortformOut)
def entrust_narration(shortform_id: int, data: MuseVoiceRequest, session: Session = Depends(get_session),
                      user: models.User = Depends(current_user)) -> ShortformOut:
    """목소리 칸의 [뮤즈에게 맡기기](처음이든 다시든): 승인한 대본만 주고 소리를 받는다. 그림을 만드는 동안에도 된다.
    대본 승인 전·영상 만든 뒤·열쇠 없음·뮤즈가 이미 가져감·예전 목소리 입히기 요청이 열려 있으면 409, 모르는 목소리 400."""
    sf = _for_action(shortform_id, data, session, user)
    narration.entrust(session, sf, user, data.voice.strip() or muse.shortform_default_voice(session, sf), data.note)
    return _fresh(session, shortform_id, user)


@router.post("/shortforms/{shortform_id}/narration/cancel", response_model=ShortformOut)
def cancel_narration(shortform_id: int, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> ShortformOut:
    """[취소]: 열린 목소리 먼저 요청을 거둔다(검사 중이어도). 그림을 만드는 동안 시각이 계속 바뀌므로 base_updated_at은 보지 않는다."""
    narration.cancel(session, _get(shortform_id, session, user), user)
    return _fresh(session, shortform_id, user)


@router.post("/shortforms/{shortform_id}/narration/use", response_model=ShortformOut)
def use_narration(shortform_id: int, data: Action, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)) -> ShortformOut:
    """[이 목소리 쓰기]: 받아 둔 뮤즈 목소리를 꽂는다(직접 올린 목소리가 있으면 바꾼다). 영상 만드는 중·만든 뒤면 409."""
    sf = _for_action(shortform_id, data, session, user)
    stale, fresh = narration.adopt(session, sf, user)
    return _commit_files(session, sf, user, "narration_used", stale, fresh)


# ---------- 되돌리기·그만두기 ----------

@router.post("/shortforms/{shortform_id}/back", response_model=ShortformOut)
def go_back(shortform_id: int, data: BackRequest, session: Session = Depends(get_session),
            user: models.User = Depends(current_user)) -> ShortformOut:
    """앞의 사람 단계(주제·대본·그림과 목소리)로 되돌린다. 하는 중이면 워커가 끝낸 결과를 버린다.
    대본으로 돌아가면 승인 ②·③이, 그림·목소리로 돌아가면 승인 ③이 풀린다. 돌아가기만 해서는 아무것도 지우지 않는다: 만든 영상은 새
    영상이 나올 때까지 두고, 영상 확인에서 떠난 것이면 [돌아가기 취소]로 그대로 돌아올 수 있다(#145)."""
    sf = _for_action(shortform_id, data, session, user)
    undo.keep(sf)
    try:
        states.back(sf, data.to)  # 완성·그만둔 편은 409(#84)
    except states.StateError as exc:
        raise HTTPException(409, str(exc))
    rewrite.forget(sf)  # 대본을 다시 쓰다가 주제로 돌아가면 그 결과는 버린다(#142)
    if data.to != "topic":
        mood.put(sf, mood.written(sf))  # 분위기를 바꿔 쓰다가 돌아왔으면 남은 대본의 분위기로(#183)
    _drop_pending_assets(sf)
    sf.error = ""
    stale, fresh = narration.reuse(session, sf)
    return _commit_files(session, sf, user, f"back_{data.to}", stale, fresh)


@router.post("/shortforms/{shortform_id}/back/cancel", response_model=ShortformOut)
def cancel_back(shortform_id: int, session: Session = Depends(get_session),
                user: models.User = Depends(current_user)) -> ShortformOut:
    """[돌아가기 취소](#145): 영상 확인에서 돌아가기 직전 그대로(대본·그림·목소리·영상·승인). 하는 중이면 워커가 끝낸 결과를 버린다.
    그사이 새로 쓴 대본이나 새로 올린 파일이 있으면 이전 대본으로 남긴다. 취소할 것이 없으면 409. 만드는 동안 시각이 계속 바뀌므로
    base_updated_at은 보지 않는다."""
    sf = _get(shortform_id, session, user)
    stale: list[str] = []
    _review_call(lambda: stale.extend(undo.cancel(session, sf)))
    return _commit_files(session, sf, user, "back_cancelled", stale)


@router.delete("/shortforms/{shortform_id}/older-scripts/{key}", response_model=ShortformOut)
def delete_older_script(shortform_id: int, key: str, session: Session = Depends(get_session),
                        user: models.User = Depends(current_user)) -> ShortformOut:
    """[더 예전 대본] 하나와 거기 올린 그림·조각·목소리를 지운다(#145, 사람이 누를 때만 지운다). 지금 대본이 같이 쓰는 파일은 남는다."""
    sf = _get(shortform_id, session, user)
    if sf.status != models.SF_APPROVED:  # 완성한 편도 자리가 차 있으면 지워야 다시 조사할 수 있다(#159)
        _refuse_closed(sf)
    stale: list[str] = []
    _review_call(lambda: stale.extend(rewrite.remove_older(sf, key)))
    return _commit_files(session, sf, user, "older_script_deleted", stale)


@router.post("/shortforms/{shortform_id}/cancel", response_model=ShortformOut)
def cancel_shortform(shortform_id: int, data: Action, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> ShortformOut:
    """그만두기. 다시 열지 않는다(지우기는 따로). 하는 중이면 워커가 끝낸 결과를 버린다."""
    sf = _for_action(shortform_id, data, session, user)
    if rewrite.marker(sf).get("from") == models.SF_APPROVED:  # 완성한 편이 영영 '그만둠'이 되지 않게(#159)
        raise HTTPException(409, "완성한 편의 대본을 다시 쓰는 중이에요. 대본 탭의 [다시 쓰기 그만두기]를 누르면 완성한 그대로 돌아가요")
    _move(sf, models.SF_CANCELLED)
    _drop_pending_assets(sf)
    return _commit_files(session, sf, user, "cancelled", motion.drop_files(session, sf) + undo.release(sf))


def _drop_pending_assets(sf: models.Shortform) -> None:
    """아직 만들지 않은(대기·하는 중) 그림은 버린다(되돌리거나 그만두면 돈 드는 호출을 이어 하지 않게).
    다만 사용자가 문구를 적은 글자 카드는 버리지 않고 그 문구 그대로 바로 그린 카드(지켜 둔 예전 그림 카드가 있으면 그 배경)로
    끝낸다(이슈 #116: 그리는 중 [되돌리기]를 해도 고친 카드 문구는 남긴다. 새 그림은 그리지 않는다)."""
    for asset in sf.assets:
        if asset.status not in (models.SF_ASSET_QUEUED, models.SF_ASSET_WORKING):
            continue
        if asset.kind == models.SF_ASSET_CARD and asset.prompt.strip():
            kept = jobs.take_card_background(sf, asset.scene_no)
            if kept and not jobs.card_background(sf, asset):
                jobs.set_card_background(sf, asset.id, kept)
                asset.ai_generated = True
            assets.card_file(sf, asset)
            asset.status = models.SF_ASSET_DONE
            asset.provider = asset.provider or "sseobom"
        elif not jobs.put_back_after(sf, asset):  # [속 그림 다시]를 그만뒀으면 옆에 둔 예전 속 그림으로
            asset.status = models.SF_ASSET_REJECTED


# ---------- 장면 그림·영상 조각 올리기·바꾸기·빼기, 글자 카드, 화풍(이슈 #75) ----------
# 바꿀 수 있는 때는 승인 ② 뒤 '그림·목소리 고르기'와 영상 확인·완성(assets.EDIT_STATES). 영상 확인·완성에서 바꾸면
# '그림·목소리 고르기'로 돌아가 승인 ③만 풀린다. 예전 줄은 rejected로 남기고 올린 파일은 지운다.

class CardRequest(Action):
    """글자 카드로 바꾸기. main(큰 글자: 숫자·연도·짧은 문구)을 비우면 장면에서 고른다(이어진 사실의 숫자·연도, ==강조==).
    sub(작은 글자)만 적으면 큰 글자는 장면에서 고르고 작은 글자는 적은 것을 쓴다. 너무 길면 422(말없이 자르지 않는다)."""
    main: str = Field(default="", max_length=cards.MAIN_MAX)
    sub: str = Field(default="", max_length=cards.SUB_MAX)


class StyleRequest(Action):
    """한 편 공통 화풍 문구(예: "부드러운 수채 삽화, 따뜻한 색"). [지시문 복사]마다 붙는다."""
    text: str = Field(default="", max_length=assets.STYLE_MAX)


class LookRequest(Action):
    """그림 느낌(이슈 #140): photo(사진 느낌) | render3d(3D 그림 느낌) | doll(움직이는 인형, 이슈 #179)."""
    look: Literal["photo", "render3d", "doll"]


def _asset_error(exc: assets.AssetError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


def _for_asset_edit(shortform_id: int, scene_no: int, base_updated_at: str | None, session: Session,
                    user: models.User) -> models.Shortform:
    sf = _get(shortform_id, session, user)
    _check_not_stale(sf, base_updated_at)
    refusal = assets.edit_refusal(sf)
    if refusal:
        raise HTTPException(409, refusal)
    try:
        assets.scene_of(sf, scene_no)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    return sf


def _finish_asset_edit(session: Session, sf: models.Shortform, user: models.User, stage: str, old: list[str],
                       new_file: str = "") -> ShortformOut:
    """커밋하고 버린 줄의 파일을 지운다(커밋한 뒤에: 실패해 되돌려도 예전 파일은 남게). 커밋이 실패하면 새로 만든 파일을 지운다.
    영상 확인에서 그림을 바꿔 돌아온 것이면 받아 둔 목소리도 이어 쓴다(#136)."""
    shortform_id = sf.id
    stale, fresh = [], []
    try:
        stale, fresh = narration.reuse(session, sf)
        stale, old = kept.unused(sf, stale), kept.unused(sf, old)
        session.commit()
    except BaseException:
        session.rollback()
        jobs.unlink_files(fresh)
        if new_file:
            assets.drop_files(shortform_id, [new_file])
        raise
    logger.info("shortform %s", stage, extra=_log(shortform_id, f"shortform_{stage}"))
    jobs.unlink_files(stale)
    assets.drop_files(shortform_id, old)  # 바꾼 장면의 예전 파일과, 영상 확인에서 바꿨으면 예전 영상(assets.reopen)
    return _fresh(session, shortform_id, user)


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/upload", response_model=ShortformOut)
def upload_scene_asset(shortform_id: int, scene_no: int, file: UploadFile = File(...),
                       base_updated_at: str | None = Form(default=None),
                       session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> ShortformOut:
    """장면 그림(jpg·png·webp) 또는 영상 조각(mp4·mov·webm)을 올리거나 바꾼다. 세로가 아니거나 작으면 받고 경고를 남긴다
    (visuals[].quality_warnings·assets[].quality_warnings)."""
    sf = _for_asset_edit(shortform_id, scene_no, base_updated_at, session, user)
    session.rollback()  # 파일을 받는 동안 잠금·트랜잭션을 쥐고 있지 않는다
    try:
        saved = assets.save_upload(file.file, Path(file.filename or "").name, shortform_id, scene_no)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    try:
        sf = _for_asset_edit(shortform_id, scene_no, base_updated_at, session, user)  # 받는 사이 바뀌었는지 다시
        asset, old = assets.attach_upload(session, sf, scene_no, saved)
    except BaseException as exc:
        session.rollback()
        saved.path.unlink(missing_ok=True)
        if isinstance(exc, assets.AssetError):
            raise _asset_error(exc)
        raise
    logger.info("shortform scene upload %s %.1fs %dx%d", asset.kind, saved.seconds, saved.width, saved.height,
                extra=_log(sf.id, "shortform_asset_upload"))
    return _finish_asset_edit(session, sf, user, "asset_uploaded", old, asset.path)


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/remove", response_model=ShortformOut)
def remove_scene_asset(shortform_id: int, scene_no: int, data: Action, session: Session = Depends(get_session),
                       user: models.User = Depends(current_user)) -> ShortformOut:
    """장면의 그림·영상 조각을 뺀다(그 장면은 다시 채워야 [영상 만들기]를 할 수 있다)."""
    sf = _for_asset_edit(shortform_id, scene_no, data.base_updated_at, session, user)
    try:
        old = assets.remove(sf, scene_no)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    return _finish_asset_edit(session, sf, user, "asset_removed", old)


class SwapRequest(Action):
    other: int


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/swap", response_model=ShortformOut)
def swap_scene_assets(shortform_id: int, scene_no: int, data: SwapRequest, session: Session = Depends(get_session),
                      user: models.User = Depends(current_user)) -> ShortformOut:
    """[순서 고치기](이슈 #216): 두 장면에 올린 영상·그림을 서로 바꾼다. 한쪽이 비었으면 그리로 옮긴다. AI가 만든 그림이 있는 장면이나 만드는
    중이면 409, 이 편에 없는 장면이면 404."""
    sf = _for_asset_edit(shortform_id, scene_no, data.base_updated_at, session, user)
    try:
        old = assets.swap(session, sf, scene_no, data.other)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    return _finish_asset_edit(session, sf, user, "asset_swapped", old)


class AccentRequest(Action):
    """장면 강조 색 바꾸기(이슈 #120). accent는 accent.NAMES 중 하나(아니면 422)."""
    accent: str = Field(max_length=20)


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/accent", response_model=ShortformOut)
def set_scene_accent(shortform_id: int, scene_no: int, data: AccentRequest, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> ShortformOut:
    """장면의 ==강조== 글자 색을 바꾼다(AI 호출·돈 없음). 영상 확인에서 바꾸면 '그림·목소리 고르기'로 돌아가 영상을 다시 만들어야 한다
    (그림·목소리는 그대로). 글자 카드는 막대 색이 달라져 다시 그린다. 모르는 색 422, 바꿀 수 없는 때 409."""
    sf = _get(shortform_id, session, user)
    _check_not_stale(sf, data.base_updated_at)
    try:
        old = accent.set_scene_accent(sf, scene_no, data.accent)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return _finish_asset_edit(session, sf, user, "scene_accent", old)


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/card", response_model=ShortformOut)
def use_scene_card(shortform_id: int, scene_no: int, data: CardRequest, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> ShortformOut:
    """장면을 글자·숫자 카드(1080×1920)로 바꾸거나 카드 문구를 고친다. 카드는 바로 그린다(0원)."""
    sf = _for_asset_edit(shortform_id, scene_no, data.base_updated_at, session, user)
    try:
        asset, old = assets.use_card(session, sf, scene_no, data.main, data.sub)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    return _finish_asset_edit(session, sf, user, "asset_card", old, asset.path)


def _queue_ai_images(session: Session, sf: models.Shortform, user: models.User, numbers: list[int],
                     stage: str, shot_fill: bool = False, picture_only: bool = False, wish: str = "") -> ShortformOut:
    """AI 그림 대기 줄을 넣고 그림 대기로(이슈 #90). 제공자가 꺼졌거나 월 상한을 넘으면 409(codex는 0원). 인형 장면은 그림을 그리지 않는다."""
    if not look.is_doll(sf, numbers):
        off = providers.image_off_reason()
        if off:
            raise HTTPException(409, off)
        _lock_budget(session)
        reason = budget.spend_reason(session, assets.pictures_to_draw(sf, numbers, picture_only) * providers.image_estimate_usd())
        if reason:
            raise HTTPException(409, reason)
    try:
        old = assets.queue_ai(sf, numbers, shot_fill=shot_fill, picture_only=picture_only, wish=wish)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    return _finish_asset_edit(session, sf, user, stage, old)


@router.post("/shortforms/{shortform_id}/images", response_model=ShortformOut)
def make_missing_images(shortform_id: int, data: Action, session: Session = Depends(get_session),
                        user: models.User = Depends(current_user)) -> ShortformOut:
    """[AI 그림 모두 만들기]: 그림·영상 조각이 빠진 장면(비었거나 만들기 실패)만 AI 그림으로 채운다. 올린 것과 이미 있는 글자 카드는 건드리지 않는다."""
    sf = _get(shortform_id, session, user)
    _check_not_stale(sf, data.base_updated_at)
    refusal = assets.edit_refusal(sf)
    if refusal:
        raise HTTPException(409, refusal)
    numbers = assets.missing_for_ai(sf)
    if not numbers:
        raise HTTPException(409, "비어 있는 장면이 없어요")
    return _queue_ai_images(session, sf, user, numbers, "asset_ai_missing")


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/redraw", response_model=ShortformOut)
def redraw_scene(shortform_id: int, scene_no: int, data: Action, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> ShortformOut:
    """[다시 그리기]: 그 장면을 AI 그림으로 새로 만든다(지금 것은 버림). 영상 확인에서 하면 승인 ③만 풀린다."""
    sf = _for_asset_edit(shortform_id, scene_no, data.base_updated_at, session, user)
    return _queue_ai_images(session, sf, user, [scene_no], "asset_redraw")


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/picture-only", response_model=ShortformOut)
def picture_only(shortform_id: int, scene_no: int, data: Action, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)) -> ShortformOut:
    """[글자 빼고 그림만](이슈 #116): 글자 카드 장면(대본이 카드로 정한 장면 포함)을 글자 없는 순수 그림으로 바꾼다.
    이미 배경 그림이 있으면 그대로 쓰고(0원), 없으면 AI 그림을 새로 그린다(제공자가 꺼졌거나 월 상한이면 409)."""
    sf = _for_asset_edit(shortform_id, scene_no, data.base_updated_at, session, user)
    try:
        live = jobs.live_assets(sf).get(scene_no)
        if live is None:
            kind = (assets.scene_of(sf, scene_no).get("visual") or {}).get("kind") or models.SF_ASSET_CARD
            if kind != models.SF_ASSET_CARD:
                raise assets.AssetError(f"{scene_no}번 장면은 글자 카드가 아니에요", 409)
        else:
            old = assets.use_picture_only(session, sf, scene_no)
            if old is not None:
                return _finish_asset_edit(session, sf, user, "asset_picture_only", old)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    return _queue_ai_images(session, sf, user, [scene_no], "asset_picture_only", picture_only=True)


@router.post("/shortforms/{shortform_id}/images/redraw-all", response_model=ShortformOut)
def redraw_all_images(shortform_id: int, data: RemakeRequest, session: Session = Depends(get_session),
                      user: models.User = Depends(current_user)) -> ShortformOut:
    """[AI 그림 전체 다시 그리기](이슈 #110): AI 그림 장면(실패 포함)을 모두 새로 그린다. 올린 그림·영상 조각은 그대로, 글자 카드는 카드 문구를 두고 배경 그림만 새로 그린다(그리다 실패하면 예전 그림 카드를 지킨다).
    예전 편(샷 계획 없음)이면 첫 그림 걸음이 샷 계획만 대본 모델로 먼저 채운다(대본 글은 그대로). 기준 그림은 새로 그린 첫 그림.
    월 상한·제공자 꺼짐은 [AI 그림 모두 만들기]와 같다. 그리는 동안(그림 대기·만드는 중) 다른 그림 바꾸기는 409.
    움직이는 인형 편이면 등장인물표부터 새로 정하고, wish(바람 한 줄)는 그때 쓴다(#185). 다른 느낌에서는 쓰지 않는다."""
    sf = _get(shortform_id, session, user)
    _check_not_stale(sf, data.base_updated_at)
    refusal = assets.edit_refusal(sf)
    if refusal:
        raise HTTPException(409, refusal)
    numbers = assets.ai_redrawable(sf)
    if not numbers:
        raise HTTPException(409, "다시 그릴 AI 그림 장면이 없어요")
    return _queue_ai_images(session, sf, user, numbers, "asset_redraw_all", shot_fill=True, wish=" ".join(data.wish.split()))  # 막히면 커밋하지 않으므로 표시도 남지 않는다


@router.post("/shortforms/{shortform_id}/reopen-visual", response_model=ShortformOut)
def reopen_visual(shortform_id: int, data: Action, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)) -> ShortformOut:
    """[그림·목소리로 돌아가기](이슈 #110): 영상 확인 → 그림·목소리 고르기. 승인 ③만 풀린다(①② 그대로). 예전 영상은 새 영상이 나올 때까지
    둔다(assets.reopen, 그림을 바꿀 때와 같은 길). 완성(approved)된 편은 다시 열지 않는다(409, 12-21 정책)."""
    sf = _for_action(shortform_id, data, session, user)
    if sf.status != models.SF_FINAL_REVIEW:
        raise HTTPException(409, assets.edit_refusal(sf) or "영상 확인에서만 그림·목소리로 돌아갈 수 있어요")
    try:
        old = assets.reopen(sf)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    stale, fresh = narration.reuse(session, sf)
    return _commit_files(session, sf, user, "reopen_visual", old + stale, fresh)


@router.post("/shortforms/{shortform_id}/visual-style", response_model=ShortformOut)
def set_visual_style(shortform_id: int, data: StyleRequest, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> ShortformOut:
    """한 편 공통 화풍 문구를 정한다(그림·영상은 바뀌지 않으므로 승인은 그대로)."""
    sf = _for_action(shortform_id, data, session, user)
    if sf.status == models.SF_CANCELLED:
        raise HTTPException(409, "그만둔 숏폼은 바꿀 수 없어요")
    assets.set_style(sf, data.text)
    return _commit(session, sf, user, "visual_style")


@router.post("/shortforms/{shortform_id}/picture-look", response_model=ShortformOut)
def set_picture_look(shortform_id: int, data: LookRequest, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> ShortformOut:
    """그림 느낌을 바꾼다(이슈 #140). 이미 그린 그림은 저절로 다시 그리지 않는다(picture_look.stale로 화면이 알린다). 승인은 그대로."""
    sf = _for_action(shortform_id, data, session, user)
    if sf.status == models.SF_CANCELLED:
        raise HTTPException(409, "그만둔 숏폼은 바꿀 수 없어요")
    look.choose(sf, data.look)
    return _commit(session, sf, user, "picture_look")


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/after/remove", response_model=ShortformOut)
def remove_after_picture(shortform_id: int, scene_no: int, data: Action, session: Session = Depends(get_session),
                         user: models.User = Depends(current_user)) -> ShortformOut:
    """[속 그림 빼기](이슈 #140): 속이 드러난 두 번째 그림을 버린다. 앞 그림은 그대로. 영상 확인에서 하면 승인 ③만 풀린다."""
    sf = _for_asset_edit(shortform_id, scene_no, data.base_updated_at, session, user)
    try:
        old = assets.remove_after(sf, scene_no)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    return _finish_asset_edit(session, sf, user, "asset_after_remove", old)


@router.post("/shortforms/{shortform_id}/scenes/{scene_no}/after/redraw", response_model=ShortformOut)
def redraw_after_picture(shortform_id: int, scene_no: int, data: Action, session: Session = Depends(get_session),
                         user: models.User = Depends(current_user)) -> ShortformOut:
    """[속 그림 다시](이슈 #140): 앞 그림은 두고 속이 드러난 두 번째 그림만 새로 만든다. 제공자 꺼짐·월 상한이면 409."""
    sf = _for_asset_edit(shortform_id, scene_no, data.base_updated_at, session, user)
    if not providers.after_on():
        raise HTTPException(409, providers.image_off_reason() or "이 그림 제공자로는 속 그림을 만들 수 없어요")
    _lock_budget(session)
    reason = budget.spend_reason(session, providers.image_estimate_usd())
    if reason:
        raise HTTPException(409, reason)
    try:
        old = assets.redo_after(session, sf, scene_no)
    except assets.AssetError as exc:
        raise _asset_error(exc)
    return _finish_asset_edit(session, sf, user, "asset_after_redraw", old)


@router.get("/shortforms/{shortform_id}/description")
def get_description(shortform_id: int, session: Session = Depends(get_session),
                    user: models.User = Depends(current_user)) -> dict:
    """설명란 글(유튜브·인스타·네이버 클립). 코드로 만든다(AI 호출 없음). 보기 권한은 숏폼 보기와 같다."""
    sf = _get(shortform_id, session, user, write=False)
    return description.build(sf)


# ---------- 화면에서 보는 파일(이슈 #85): 장면 그림·영상 조각, 완성 영상. 다른 사람 숏폼도 보기·내려받기는 된다 ----------

SCENE_MEDIA_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
                     ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}


def _shortform_file(sf: models.Shortform, relative: str) -> Path | None:
    """업로드 폴더 기준 경로를 그 숏폼 폴더 안의 파일로. 폴더 밖이거나 없으면 None."""
    if not relative:
        return None
    path = (Path(get_settings().upload_dir) / relative).resolve()
    folder = jobs.shortform_dir(sf.id).resolve()
    if folder not in path.parents or not path.is_file():
        return None
    return path


def _picture_response(path: Path, current: bool, small: bool, media_type: str) -> FileResponse:
    """current(주소의 v가 지금 파일의 것)면 브라우저가 오래 기억한다. 아니면 매번 다시 묻는다."""
    preview = thumbs.small(path) if small else None
    headers = {"Cache-Control": thumbs.CACHE if current else "private, no-cache"}
    return FileResponse(preview or path, media_type="image/jpeg" if preview else media_type, headers=headers)


@router.get("/shortforms/{shortform_id}/scenes/{scene_no}/file")
def get_scene_file(shortform_id: int, scene_no: int, v: str = "", small: bool = False,
                   session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> FileResponse:
    """장면에 지금 붙은 그림·영상 조각·글자 카드 파일(버린 것은 내주지 않는다). small이면 그림의 작은 미리보기."""
    sf = _get(shortform_id, session, user, write=False)
    asset = jobs.live_assets(sf).get(scene_no)
    path = _shortform_file(sf, asset.path) if asset else None
    if path is None:
        raise HTTPException(404, "이 장면에는 그림·영상이 없어요")
    return _picture_response(path, v == thumbs.version(asset.id, asset.path), small,
                             SCENE_MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"))


@router.get("/shortforms/{shortform_id}/scenes/{scene_no}/after-file")
def get_after_file(shortform_id: int, scene_no: int, v: str = "", small: bool = False,
                   session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> FileResponse:
    """속이 드러난 두 번째 그림(이슈 #140). 쓸 수 있는 것만 내준다."""
    sf = _get(shortform_id, session, user, write=False)
    path = assets.after_picture(session, sf, scene_no)
    path = _shortform_file(sf, jobs._relative(path)) if path else None
    if path is None:
        raise HTTPException(404, "이 장면에는 속 그림이 없어요")
    after = jobs.live_afters(sf)[scene_no]
    return _picture_response(path, v == thumbs.version(after.id, after.path), small, "image/png")


@router.get("/shortforms/{shortform_id}/video")
def get_video(shortform_id: int, download: bool = False, session: Session = Depends(get_session),
              user: models.User = Depends(current_user)) -> FileResponse:
    """완성 영상(MP4). download=1이면 내려받기 이름 shortform-{id}.mp4를 붙인다."""
    sf = _get(shortform_id, session, user, write=False)
    path = _shortform_file(sf, sf.video_path)
    if path is None:
        raise HTTPException(404, "아직 만든 영상이 없어요")
    return FileResponse(path, media_type="video/mp4", filename=f"shortform-{sf.id}.mp4" if download else None,
                        content_disposition_type="attachment" if download else "inline")


# ---------- 본보기(이슈 #147) ----------

class ExamplesOut(BaseModel):
    """지시문에 짧게 보여 주는 좋았던 편들(app/ai/examples)."""
    items: list[dict]  # {key, title, scenes, built_in, recorded_at, can_remove}
    recorded: int
    max: int


def _examples_out(user: models.User) -> ExamplesOut:
    items = example_book.listing(user.id)
    return ExamplesOut(items=items, recorded=sum(not item["built_in"] for item in items), max=examples.RECORD_MAX)


@router.get("/shortform-examples", response_model=ExamplesOut)
def list_examples(user: models.User = Depends(current_user)) -> ExamplesOut:
    return _examples_out(user)


@router.post("/shortforms/{shortform_id}/example", response_model=ExamplesOut)
def record_example(shortform_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> ExamplesOut:
    """[본보기로 기록]: 완성한 내 숏폼의 대본·그림 지시문·움직임·소리를 적어 다음 편들이 흐름과 솜씨를 따르게 한다. 다시 누르면 새로 적는다.
    완성 전이거나 이미 가득 찼으면 409."""
    sf = _get(shortform_id, session, user)
    reason = example_book.refusal(sf)
    if reason:
        raise HTTPException(409, reason)
    try:
        examples.save(sf.id, example_book.of(session, sf))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    logger.info("shortform example recorded", extra=_log(sf.id, "example_recorded"))
    return _examples_out(user)


@router.delete("/shortform-examples/{key}", response_model=ExamplesOut)
def remove_example(key: str, user: models.User = Depends(current_user)) -> ExamplesOut:
    """기록한 본보기를 뺀다(숏폼은 그대로). 처음부터 든 것은 뺄 수 없고, 다른 사람이 기록한 것은 없는 것이다(404)."""
    found = next((item for item in example_book.listing(user.id) if item["key"] == key), None)
    if found is None:
        raise HTTPException(404, "본보기를 찾을 수 없어요")
    if not found["can_remove"]:
        raise HTTPException(403, "내가 기록한 본보기만 뺄 수 있어요")
    examples.remove(key)
    return _examples_out(user)
