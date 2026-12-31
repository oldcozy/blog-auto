"""움직이는 인형 편(이슈 #179, docs/tasks/shortform-motion.md "인형 편"): 장면 설명 쓰기 → 한 장 → 저화질 초안 → 고화질.

그림을 그리는 대신 장면마다 블록 장면 설명(JSON)을 써서 노트북 프로그램이 영상으로 그린다. 대기열은 움직임 걸음(motion.py)의 표를 그대로 쓴다:
한 줄이 장면 하나이고 level이 어디까지 할지를 정한다(models.MOTION_LEVELS_DOLL). DB 칸을 늘리지 않는다.

- 그림 단계(doll-still, 숏폼은 assets_queued): plan(워커: Claude가 등장인물표와 장면 설명) → preview(프로그램: 한 장) → done. 다 끝나면 그림·목소리 고르기로.
  장면 설명은 그림 줄(ShortformAsset, kind doll)의 prompt에, 한 장은 path에 둔다. 그래서 그림 바꾸기·되돌리기·이전 대본의 규칙이 그대로 통한다.
- 저화질(doll-draft)·고화질(doll-high, 숏폼은 render_queued): 그림 줄의 설명 그대로 final(프로그램: 장면 영상) → done. 설명과 씨앗값(한 편에 하나)이
  같아 저화질과 고화질의 구도와 동작이 같다. 장면을 다시 짤 때(remake)만 plan부터 하고, 다 그린 뒤에야 그림 줄을 새것으로 바꾼다.
- 보고 고치기(이슈 #186): 설명을 쓸 때마다 먼저 여덟 때의 시험 그림을 그려(preview → review) Claude에게 보이고, 걸리면 까닭을 붙여 다시 쓴다
  (FIXES_MAX번, 나아지지 않으면 나은 쪽). 통과한 뒤에야 한 장과 장면 영상을 그린다. 어디까지 했는지는 줄의 best["look"]에 있다(_look).
  고치기는 덤이다: Claude 오류·한도나 시간이 모자라면 건너뛰고 있는 것으로 그린다.
- 거절: 검사기(clips/block_scene.py)나 프로그램의 자리 풀기가 거절하면 한국어 이유를 그대로 Claude에게 돌려주고 다시 쓴다(WRITES_MAX번).
- 기다림: 그림으로 대신할 수 없으니 프로그램이 꺼져 있거나 예전 것이면 켜질 때까지 기다린다(화면에 알린다). 확대 방식으로 물러나지 않는다.
- 시간: 저화질·고화질마다 따로, 프로그램이 실제로 그린 시간만 센다(꺼져 있던 시간은 빼고). 넘으면 멈추고, 그려 둔 장면은 남아 다시 누르면 이어서 한다.
- 잠그는 차례는 motion.py와 같다: 숏폼 → 걸음·장면 줄."""

import hashlib
import json
import logging
import random
import re
import shutil
import time
from dataclasses import replace

import cv2
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app import models
from app.ai import claude_code
from app.ai import doll as writer
from app.ai import doll_look as critic
from app.clips import block_scene as blocks
from app.clips.render import FPS, HEIGHT, WIDTH
from app.config import get_settings
from app.shortform import assets, finish, jobs, kept, look, looked, motion, picture_review, refit, states
from app.timeutil import now

logger = logging.getLogger("worker")
M = models

KEY = "doll"  # shortforms.options: {sheet(등장인물표), script(그 표를 쓴 대본), open, asked(전체 다시 짜기의 바람), seed, times}
SHEET_KEYS = ("sheet", "script", "open", "asked")
STILL, DRAFT, HIGH = M.MOTION_LEVELS_DOLL
QUALITIES = {STILL: "normal", DRAFT: "draft", HIGH: "normal"}  # scripts/motion/blocks/paint.py QUALITY
SIZES = {STILL: (WIDTH, HEIGHT), DRAFT: (WIDTH // 2, HEIGHT // 2), HIGH: (WIDTH, HEIGHT)}
LEVEL_LABELS = {STILL: "장면 그림", DRAFT: "저화질 초안", HIGH: "고화질"}
NEEDS_BLOCKS = int(blocks.BLOCKS)  # 프로그램이 적어도 이 블록 엔진이어야 지금의 장면 설명을 그린다

WRITES_MAX = 4  # 한 장면을 이만큼 써도 그릴 수 없으면 그만둔다
ASKS_MAX = 3  # Claude가 답하지 못했을 때(시간 초과 등) 같은 것을 다시 묻는 횟수
SHEET_MAX = 4  # 등장인물표를 묻는 횟수
FIXES_MAX = 2  # 그린 그림을 보고 한 장면을 고치는 횟수(#186)
FIX_WRITES = 2  # 한 번 고칠 때 쓰는 횟수: 이만큼 써도 그릴 수 없으면 고치기 전의 것을 쓴다
FIX_SHARE = 0.5  # 그리는 시간 상한의 이만큼을 썼으면 더 고치지 않는다(남은 장면을 그려야 한다)
QUIET = ("따라다녀요", "부터 시작해요", "들고 있어 넘어가요", "내려놓았어요", "타고 있어요")  # 프로그램의 알림 가운데 고칠 까닭이 아닌 것(스스로 바로잡았다)
JOB_MAX_SECONDS = 2400  # 프로그램이 스스로 멈추는 상한(장면마다 최대 31분)보다 길게
REST_SECONDS = 600  # Claude 로그인·한도 오류 뒤 쉬는 시간
WISH_MAX = 200
AGAIN = "사용자가 보고 다르게 다시 짜 달라고 했어요. 구도와 행동을 눈에 띄게 바꿔 주세요"
WANTS_ALL = (M.SF_ASSETS_QUEUED, M.SF_ASSETS_WORKING)
CHECKED = "완성본 검수:"  # 사람이 아니라 AI 검수가 적은 바람의 머리(self_fix): 화면 속 장난을 이기지 못한다(#204)
OLD_NOTE = "노트북의 움직임 프로그램이 예전 것이라 인형 장면을 아직 그릴 수 없어요. 노트북에서 새 프로그램이 켜지면 저절로 이어서 해요"
OFF_NOTE = "노트북의 움직임 프로그램이 꺼져 있어 기다리는 중이에요. 켜지면 저절로 이어서 해요"
MEMORY_NOTE = "노트북 메모리가 모자라 기다리는 중이에요. 자리가 나면 저절로 이어서 해요"
IDLE_NOTES = {OLD_NOTE: "노트북의 움직임 프로그램이 예전 것이에요. 지금 누르면 새 프로그램이 켜진 뒤에 그려요",
              OFF_NOTE: "노트북의 움직임 프로그램이 꺼져 있어요. 지금 누르면 켜진 뒤에 그려요",
              MEMORY_NOTE: "노트북 메모리가 모자라요. 지금 누르면 자리가 난 뒤에 그려요"}  # 그릴 것이 없을 때(기다리는 중이 아니다)
_rest_until = 0.0  # Claude를 쉬는 때(워커를 다시 켜면 다시 묻는다)


def _log(row_or_id, stage: str = "shortform_doll") -> dict:
    return {"job_id": f"shortform-{getattr(row_or_id, 'shortform_id', row_or_id)}", "stage": stage}


# ---------- 편에 적어 두는 것 ----------

def _state(sf: models.Shortform) -> dict:
    found = (sf.options or {}).get(KEY)
    return dict(found) if isinstance(found, dict) else {}


def _put(sf: models.Shortform, **values) -> None:
    kept.put(sf, KEY, {k: v for k, v in {**_state(sf), **values}.items() if v is not None})


def seed_of(sf: models.Shortform) -> int:
    """한 편에 하나. 정해지면 바뀌지 않는다: 장면마다 같아야 방의 무늬가 같고, 저화질과 고화질이 같아야 같은 영상이다."""
    seed = _state(sf).get("seed")
    if not isinstance(seed, int):
        seed = random.randrange(1, 1_000_000)
        _put(sf, seed=seed)
    return seed


def scene_of(asset: models.ShortformAsset | None) -> dict | None:
    """그림 줄에 적힌 장면 설명."""
    if asset is None or asset.kind != M.SF_ASSET_DOLL or asset.status != M.SF_ASSET_DONE:
        return None
    try:
        found = json.loads(asset.prompt)
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def _recipe(sf: models.Shortform, scene: dict) -> dict:
    return {"blocks": scene, "seed": seed_of(sf)}


def _hash(recipe: dict) -> str:
    """같은 것을 다시 그리지 않으려는 표시. recipe는 _recipe의 꼴이라 판은 그 안의 장면 설명(blocks)에 있다."""
    return hashlib.sha256(json.dumps([blocks.engine(recipe["blocks"]), recipe], sort_keys=True, ensure_ascii=True).encode()).hexdigest()[:16]


def _texts(sf: models.Shortform) -> list[str]:
    return [refit._words(scene.get("text")) for scene in sf.scenes or []]


def _numbers(sf: models.Shortform) -> dict[int, dict]:
    return {int(scene.get("n") or index): scene for index, scene in enumerate(sf.scenes or [], start=1)}


def sheet_of(sf: models.Shortform) -> dict:
    """대본과 함께 치워 두고 되살릴 것(rewrite.aside): 등장인물표와 그 표를 쓴 대본. 씨앗값과 시간 기록은 편의 것이라 넣지 않는다."""
    return {key: value for key, value in _state(sf).items() if key in SHEET_KEYS}


def put_sheet(sf: models.Shortform, found: dict) -> None:
    """치워 둔 것으로. 그때 표가 없던 편이면 비운다."""
    if found or sheet_of(sf):
        _put(sf, **{key: found.get(key) for key in SHEET_KEYS})


# ---------- 그림 단계 ----------

def new_asset(n: int) -> models.ShortformAsset:
    """장면 설명을 기다리는 줄. AI가 쓴 장면이라 설명란의 AI 표시도 따라간다."""
    return M.ShortformAsset(scene_no=n, kind=M.SF_ASSET_DOLL, status=M.SF_ASSET_QUEUED, provider="sseobom", ai_generated=True)


def queue(sf: models.Shortform, before: dict[int, models.ShortformAsset | None], wish: str = "", anew: bool = False) -> None:
    """이 장면들을 새로 짜게 줄을 넣는다(그림 걸음이 plan으로 이어서 한다). before는 방금 버린 줄: 인형 장면이었으면 그 설명을 보며 다르게 짠다.
    anew([전체 다시 짜기])면 등장인물표부터 새로 정한다: 생김새는 여기서만 바꿀 수 있다. 바람은 표를 정할 때 준다(#185)."""
    if anew:
        cast = (_state(sf).get("sheet") or {}).get("cast")
        _put(sf, sheet=None, script=None, open=None, problems=None, asked={"wish": wish[:WISH_MAX], **({"cast": cast} if cast else {})} if wish else None)
        before, wish = dict.fromkeys(before), ""  # 앞 장면의 설명은 예전 인물의 것이라 보이지 않는다
    session = object_session(sf)
    for n, old in before.items():
        asset = new_asset(n)
        sf.assets.append(asset)
        session.flush()
        again = old is not None and old.kind == M.SF_ASSET_DOLL and bool(old.prompt)
        jobs.set_asset_meta(sf, asset.id, {"wish": wish[:WISH_MAX], **({"before": old.id} if again else {})})
    if _state(sf).get("sheet") and wish:
        _put(sf, open=True)  # 사용자의 바람에는 새 인물이 필요할 수 있다


def _before(sf: models.Shortform, asset: models.ShortformAsset) -> list[dict]:
    """다시 짜는 장면이 앞에 쓰던 설명(Claude에게 보인다)."""
    meta = jobs.asset_meta(sf, asset.id)
    old = next((a for a in sf.assets if a.id == meta.get("before")), None)
    try:
        scene = json.loads(old.prompt) if old is not None else None
    except ValueError:
        scene = None
    return [{"recipe": scene, "problems": _asked(sf, old, str(meta.get("wish") or ""))}] if isinstance(scene, dict) else []


def _asked(sf: models.Shortform, asset: models.ShortformAsset, wish: str) -> str:
    """다시 짤 때 고칠 것: 바람과, 앞에 그릴 때 프로그램이 남긴 알림(화면에 안 나온 물건, 시간이 모자라 덜 간 인물)."""
    notes = [note for note in jobs.asset_meta(sf, asset.id).get("notes") or [] if not str(note).startswith(writer.GAG_GONE)]  # 바람대로 뺀 것은 고칠 것이 아니다
    return "\n".join([wish or AGAIN, *([f"앞에 그릴 때 이런 알림이 있었어요(이야기에 필요한 것만 고치세요): {' / '.join(map(str, notes))}"] if notes else [])])


def plan(session: Session, sf: models.Shortform) -> None:
    """그림 걸음(jobs.AssetsStep)이 부른다: 만들 장면을 줄로 넣고 장면마다 '설명 쓰기 → 한 장'을 연다. sf는 잠근 행, 커밋은 부르는 쪽.
    문장을 고친 장면은 말과 맞아야 하니 새로 짠다(그림 지시는 앞서 refit이 새 문장에 맞췄거나 버렸다, #293. 예전 것은 되돌리기가 쥐고 있으면 남는다)."""
    own = jobs.own_pictures(sf)  # 사용자가 올리기로 한 편(#216): 시킨 장면만 짠다
    first = not own and not any(a.status == M.SF_ASSET_QUEUED for a in sf.assets)  # 대본 승인 뒤 첫 걸음(장면 하나만 다시 짜는 것이 아님)
    left = refit.left_alone(sf)
    stale = []
    for n in sorted({a.scene_no for a in sf.assets if a.status == M.SF_ASSET_QUEUED and a.kind != M.SF_ASSET_DOLL} & set(_numbers(sf))):
        front = jobs.live_assets(sf).get(n)  # AI 그림을 기다리던 중에 느낌을 인형으로 바꿨다: 그 장면을 인형으로
        if front is None or front.status == M.SF_ASSET_QUEUED:
            stale += assets.reject_live(sf, n)
            sf.assets.append(new_asset(n))
        else:
            stale += jobs.drop_after(sf, n)
    for n, scene in _numbers(sf).items():
        asset = jobs.live_assets(sf).get(n)
        if refit.stale(scene) and n not in left and asset is not None and asset.kind == M.SF_ASSET_DOLL and asset.status != M.SF_ASSET_QUEUED:
            stale += assets.reject_live(sf, n)
            sf.assets.append(new_asset(n))
        elif asset is None and first:
            sf.assets.append(new_asset(n))
    sf.scenes = [scene if n in left else {k: v for k, v in scene.items() if k not in (refit.TEXT_KEY, refit.NOTE_KEY)} for n, scene in _numbers(sf).items()]
    session.flush()
    jobs.files_after_commit(session, stale=kept.unused(sf, stale))
    _fit_sheet(sf)
    waiting = {n: a for n, a in sorted(jobs.live_assets(sf).items()) if a.kind == M.SF_ASSET_DOLL and a.status == M.SF_ASSET_QUEUED}
    _close_open(session, sf)
    if not waiting:
        return
    run = _open(session, sf)
    for n, asset in waiting.items():
        scene = _numbers(sf).get(n) or {}
        session.add(_row(run, sf, n, STILL, status=M.MOTION_PLAN, picture=str(jobs.asset_meta(sf, asset.id).get("wish") or ""), history=_before(sf, asset),
                         seconds=assets.scene_seconds(sf, scene)))
    session.flush()


def _fit_sheet(sf: models.Shortform) -> None:
    """등장인물표를 지금 대본에 맞춘다. 이어 쓰는 인형 장면이 없으면 새로 정하고(표를 비운다), 있으면 생김새는 그대로 두고 장면 줄거리만 문장으로 짝짓는다.
    문장이 바뀐 장면과, 바로 앞이나 뒤가 바뀌거나 빠진 장면의 줄거리는 대본의 그림 지시로 바꾼다: 예전 줄거리는 사라진 일을 잇는다(#293).
    이어 쓰는 줄거리에는 대본을 고치기 전 것이라고 적어 둔다(old, 지시문이 알린다. 그 장면을 새로 그리면 지워진다: _attach)."""
    state = _state(sf)
    sheet, texts = state.get("sheet"), _texts(sf)
    if not sheet and state.get("problems"):  # 앞의 걸음에서 거절된 까닭으로 새 걸음을 시작하지 않는다(그사이 규칙이 바뀌었을 수 있다, #214)
        _put(sf, problems=None)
    if not sheet or state.get("script") == texts:
        return
    if not any(a.kind == M.SF_ASSET_DOLL and a.status == M.SF_ASSET_DONE for a in jobs.live_assets(sf).values()):
        _put(sf, sheet=None, script=None, open=None)
        return
    script = state.get("script") or []
    before = {text: (i, plan_) for i, text in enumerate(script) if (plan_ := sheet["scenes"].get(str(i + 1)))}
    plans, place = {}, next(iter(sheet["places"]))
    for i, (n, text) in enumerate(zip(_numbers(sf), texts)):
        was, found = before.get(text) or (None, {"place": place})
        if was is None or _beside(script, was) != _beside(texts, i):
            found = {**found, "beat": _change(sf, n), "after": ""}
        plans[str(n)], place = found if was is None else {**found, "old": True}, found["place"]
    _put(sf, sheet={**sheet, "scenes": plans}, script=texts, open=True)


def _beside(texts: list[str], i: int) -> tuple:
    return texts[i - 1] if i else None, texts[i + 1] if i + 1 < len(texts) else None


def _open(session: Session, sf: models.Shortform) -> models.ShortformMotionRun:
    run = M.ShortformMotionRun(shortform_id=sf.id, started_at=now())
    session.add(run)
    session.flush()
    return run


def _close_open(session: Session, sf: models.Shortform) -> None:
    for old in session.scalars(select(M.ShortformMotionRun).where(
            M.ShortformMotionRun.shortform_id == sf.id, M.ShortformMotionRun.finished_at.is_(None))):
        motion.close(session, old, "새로 만들어 그만뒀어요")


def _row(run: models.ShortformMotionRun, sf: models.Shortform, n: int, level: str, seconds: float, **values) -> models.ShortformMotion:
    """장면 줄. 엔진이 그릴 수 있는 길이(20초)보다 긴 장면은 20초로 그리고, 합칠 때 장면 길이만큼 늘여 튼다(stretch)."""
    seconds = min(max(seconds, blocks.SECONDS[0]), blocks.SECONDS[1])
    text = str((_numbers(sf).get(n) or {}).get("text") or "")
    return M.ShortformMotion(run_id=run.id, shortform_id=sf.id, scene_no=n, level=level, seconds=seconds, text=text, **values)


# ---------- 장면 영상(저화질·고화질) ----------

def begin(session: Session, sf: models.Shortform, remake: dict[int, str] | None = None) -> models.ShortformMotionRun | None:
    """장면 길이가 정해진 뒤 장면 영상을 그리는 걸음을 연다(motion.begin이 부른다). 화질은 finish가 정한다. sf는 잠근 행, 커밋은 부르는 쪽.
    같은 설명·씨앗값·길이로 같은 화질을 그려 둔 장면은 그대로 쓴다. remake(장면 → 바람 한 줄)의 장면만 설명부터 다시 쓴다."""
    remake, level = remake or {}, HIGH if finish.high(sf) else DRAFT
    _close_open(session, sf)
    session.flush()
    made: dict[tuple[str, int], str] = {}
    for old in session.scalars(select(M.ShortformMotion).where(M.ShortformMotion.shortform_id == sf.id, M.ShortformMotion.level == level,
                                                               M.ShortformMotion.status == M.MOTION_DONE).order_by(M.ShortformMotion.id.desc())):
        if old.path and motion.absolute(old.path).is_file():
            made.setdefault((old.recipe_hash, blocks.frame_count(old.seconds, FPS)), old.path)
    live = jobs.live_assets(sf)
    dolls = {n: (asset, scene) for n, asset in sorted(live.items()) if (scene := scene_of(asset)) is not None}
    if not dolls:
        return None
    run = _open(session, sf)
    for n, (asset, scene) in dolls.items():
        recipe = _recipe(sf, scene)
        row = _row(run, sf, n, level, float((_numbers(sf).get(n) or {}).get("seconds") or 0), source_path=asset.path, recipe=recipe, recipe_hash=_hash(recipe), status=M.MOTION_FINAL_QUEUED)
        old = made.get((row.recipe_hash, blocks.frame_count(row.seconds, FPS)))
        if old:
            row.status, row.path = M.MOTION_DONE, old
        if n in remake:
            row.status, row.picture = M.MOTION_PLAN, remake[n][:400]
            row.best = {"old": {"recipe": recipe, "path": row.path}}
            if not refit.stale(_numbers(sf).get(n) or {}):  # 문장을 고치고도 그대로 둔 장면(#216)이면 앞의 설명은 예전 문장의 일이다
                row.history = [{"recipe": scene, "problems": _asked(sf, asset, remake[n])}]
            row.path = ""
        session.add(row)
    motion._settle(session, run)
    return run


def remake(session: Session, sf: models.Shortform, wishes: dict[int, str]) -> None:
    """영상 확인에서 이 장면들만 다시 짜서 지금 화질로 그리고 영상을 다시 만든다. undo.keep은 부르는 쪽이 먼저 했다. 커밋도 부르는 쪽."""
    if _state(sf).get("sheet"):
        _put(sf, open=True)  # 사용자의 바람에는 새 인물이 필요할 수 있다
    finish.returnable(sf)
    states.move(sf, M.SF_RENDER_QUEUED)
    sf.error = ""
    jobs.put_sound(sf, remix=None)
    begin(session, sf, remake=wishes)


def remake_refusal(sf: models.Shortform, n: int) -> str:
    """[이 장면 다시 짜기]를 할 수 없는 까닭(장면 하나). 비면 할 수 있다."""
    if n not in _numbers(sf):
        return f"{n}번 장면이 없어요"
    asset = jobs.live_assets(sf).get(n)
    if asset is not None and asset.kind != M.SF_ASSET_DOLL:
        return f"{n}번 장면에는 그림·영상이 들어 있어요. 그 장면의 [빼기]를 누르면 인형 장면으로 만들 수 있어요"
    return ""


# ---------- 프로그램 ----------

def agent_note(session: Session) -> str:
    """인형 장면을 지금 그릴 수 없는 까닭(기다리는 중). 비면 그릴 수 있다."""
    state = motion.agent_state(session)
    if state != "on":
        return MEMORY_NOTE if state == "memory" else OFF_NOTE
    return "" if motion.blocks_version(session) >= NEEDS_BLOCKS else OLD_NOTE


def is_run(rows: list[models.ShortformMotion]) -> bool:
    return any(row.level in M.MOTION_LEVELS_DOLL for row in rows)


def wants(sf: models.Shortform | None, row: models.ShortformMotion) -> bool:
    """이 줄의 일이 지금 숏폼 상태에서 필요한가."""
    return sf is not None and sf.status == (M.SF_ASSETS_QUEUED if row.level == STILL else M.SF_RENDER_QUEUED)


def job_out(row: models.ShortformMotion) -> dict:
    """프로그램에 주는 일(scripts/motion/README.md "블록 장면"): recipe 대신 blocks·seed·quality."""
    kind = _kind(row)
    level = {"still": STILL, "preview": DRAFT}.get(kind, row.level)
    width, height = SIZES[level]
    return {"id": row.id, "kind": kind, "scene": row.scene_no, "width": width, "height": height, "fps": FPS,
            "seconds": row.seconds, "blocks": row.recipe["blocks"], "seed": row.recipe["seed"], "quality": QUALITIES[level]}


def _kind(row: models.ShortformMotion) -> str:
    """맡긴 일의 종류: preview(보고 고칠 여덟 때, 칸마다 540×960) → still(한 장) → final(장면 영상)."""
    if row.status != M.MOTION_PREVIEW_RUNNING:
        return "final"
    return "still" if _look(row).get("passed", True) else "preview"


def accept(session: Session, sf: models.Shortform, row: models.ShortformMotion, relative: str, took: float, facts: dict) -> None:
    """받은 한 장이나 장면 영상을 붙인다. facts는 프로그램이 잰 시간(prepare·draw·frame 초)과 알림(notes)."""
    kind = _kind(row)
    row.best = {**(row.best or {}), kind: facts}
    if kind != "final":
        row.preview_seconds += took
    if kind == "preview":
        row.preview_path, row.status, row.asks = relative, M.MOTION_REVIEW, 0
    elif kind == "still":
        if row.level == STILL:
            asset = jobs.live_assets(sf).get(row.scene_no)
            if asset is None or asset.kind != M.SF_ASSET_DOLL or asset.status != M.SF_ASSET_QUEUED:  # 그사이 그림을 올렸다
                motion._fail(row, "그사이 장면이 바뀌었어요")
                jobs.files_after_commit(session, stale=[relative])
                return
            _attach(session, sf, asset, row, relative)
            row.status = M.MOTION_DONE
        else:
            row.preview_path, row.status = relative, M.MOTION_FINAL_QUEUED
    else:
        row.status, row.path, row.final_seconds = M.MOTION_DONE, relative, took
        row.error = row.error if (row.best or {}).get("kept") else ""
        if row.preview_path:  # 다시 짠 장면이 다 됐다: 이제야 그림 줄을 새것으로 바꾼다
            stale = assets.reject_live(sf, row.scene_no)
            asset = new_asset(row.scene_no)
            sf.assets.append(asset)
            session.flush()
            _attach(session, sf, asset, row, row.preview_path)
            jobs.files_after_commit(session, stale=kept.unused(sf, stale))
            row.preview_path = ""
    logger.info(f"doll {kind} of scene {row.scene_no} ({row.level}) took {took:.0f}s: prepare {facts.get('prepare', 0):.1f}s, "
                f"draw {facts.get('draw', 0):.1f}s, {facts.get('frame', 0):.2f}s a frame", extra=_log(row))


def _attach(session: Session, sf: models.Shortform, asset: models.ShortformAsset, row: models.ShortformMotion, relative: str) -> None:
    """프로그램이 그린 한 장과 장면 설명을 그림 줄에. 움직임 폴더의 파일은 치워지므로 숏폼 폴더로 옮겨 둔다."""
    folder = jobs.shortform_dir(sf.id)
    path = folder / f"scene-{row.scene_no}-{asset.id}-doll-{jobs.new_stamp()}.jpg"
    shutil.copyfile(motion.absolute(relative), path)
    jobs.files_after_commit(session, stale=[relative], fresh=[jobs._relative(path)])
    asset.path, asset.status, asset.error = jobs._relative(path), M.SF_ASSET_DONE, ""
    asset.prompt = json.dumps(row.recipe["blocks"], ensure_ascii=False)
    notes = [*(row.best or {}).get("notes", []), *((row.best or {}).get("still") or {}).get("notes", [])]
    gone = _gag_notes(notes)
    jobs.set_asset_meta(sf, asset.id, {"width": WIDTH, "height": HEIGHT, "notes": list(dict.fromkeys(notes))[:8], **_looked(row), **({"warnings": gone} if gone else {})})
    row.source_path = asset.path
    sheet, n = _state(sf).get("sheet"), str(row.scene_no)
    if sheet and n in sheet["scenes"]:  # 그림 줄의 기록은 그 줄을 버릴 때 지워진다: 다시 짤 때 볼 것을 표에도
        plan_ = {key: value for key, value in sheet["scenes"][n].items() if key not in ("dropped", "of", "old")}
        _put(sf, sheet={**sheet, "scenes": {**sheet["scenes"], n: {**plan_, **({"dropped": gone[0].removeprefix(writer.GAG_GONE), "of": row.recipe_hash} if gone else {})}}})


def refuse(session: Session, row: models.ShortformMotion, code_fault: bool, message: str) -> None:
    """프로그램이 그리지 못했다. 장면 탓(code_fault가 아님)이면 이유를 Claude에게 돌려주고, 프로그램 탓이면 같은 일을 다시."""
    if code_fault:
        _requeue(row, message)
    elif _shown(row):
        _give_up(row, REDO, message)
    else:
        _rewrite(row, (row.recipe or {}).get("blocks"), message)


# 못 그린 까닭(줄의 error)은 할 일 한 줄만. 화면이 "장면 2, 5를 그리지 못했어요." 뒤에 까닭마다 한 번 붙인다. 프로그램 말은 로그에(#205)
REDO = "그 장면의 [이 장면 다시 짜기]로 바꾼 뒤 다시 만들어 주세요."
AGAIN_LATER = "노트북 프로그램에 문제가 있었어요. 잠시 뒤 다시 만들어 주세요."
TOO_LONG = "그리는 데 너무 오래 걸렸어요"
# 이 판 전에 남긴 까닭: 뒤에 "recipe: ..." 같은 프로그램 말이 붙어 있다(저장된 것은 그대로 두고 보일 때만 바꾼다)
_OLD_NOTE = re.compile(r"(노트북이 이 장면을 그리지 못했어요\. )|장면 설명을 \d+번 써도 그릴 수 없었어요\. |보여 드린 장면을 고화질로는 그리지 못했어요\. ")
_OLD_NUMBERS = re.compile(r"^((?:\d+, )*\d+)번 장면을 그리지 못했어요\. ")


def scenes_failed(numbers: list[int]) -> str:
    """장면 2, 5를 그리지 못했어요."""
    return f"장면 {', '.join(map(str, numbers))}{'를' if numbers[-1] % 10 in (2, 4, 5, 9) else '을'} 그리지 못했어요."


def plain(text: str) -> str:
    """화면에 보일 까닭. 새로 남기는 글은 그대로다."""
    old = _OLD_NOTE.search(text or "")
    if old is None:
        return text
    head = _OLD_NUMBERS.sub(lambda found: f"{scenes_failed([int(n) for n in found[1].split(', ')])} ", text[:old.start()])
    return head + (AGAIN_LATER if old[1] else REDO)


def _shown(row: models.ShortformMotion) -> bool:
    """이미 보여 준 장면을 고화질로 그리는 줄(지금 다시 짜는 것이 아님). 설명을 새로 쓰면 확정한 것과 다른 영상이 된다."""
    return row.level == HIGH and not (row.best or {}).get("old")


def _requeue(row: models.ShortformMotion, reason: str) -> None:
    if row.tries >= motion.TRIES_MAX:
        _give_up(row, AGAIN_LATER, reason)
        return
    motion._release(row)
    row.status = M.MOTION_PREVIEW_QUEUED if row.status == M.MOTION_PREVIEW_RUNNING else M.MOTION_FINAL_QUEUED


def _rewrite(row: models.ShortformMotion, scene: dict | None, problems: str) -> None:
    """이유를 붙여 다시 쓰게 한다. WRITES_MAX번 썼으면 그만둔다."""
    motion._release(row)
    row.history = [*(row.history or []), {"recipe": scene, "problems": problems[:6000]}][-4:]
    if row.attempts >= (FIX_WRITES if _fixing(row) else WRITES_MAX):
        _give_up(row, REDO, f"장면 설명을 {row.attempts}번 썼다. {problems}")
        return
    row.status, row.tries, row.asks = M.MOTION_PLAN, 0, 0
    if _fixing(row):
        row.recipe = _look(row)["old"]["recipe"]  # 이웃 장면을 쓸 때 거절된 것을 보이지 않게


def _give_up(row: models.ShortformMotion, reason: str, detail: str = "") -> None:
    """이 장면을 만들지 못한다. 그림을 보고 고치던 장면이면 고치기 전의 것을, 다시 짜던 장면이면 예전 장면을 그대로 쓴다.
    reason은 화면에 보일 할 일 한 줄, detail은 로그에만 남길 자세한 까닭."""
    full = f"{reason} {detail[:6000]}".rstrip()
    if _fixing(row):
        logger.info(f"doll scene {row.scene_no} keeps the version before the fix: {full}", extra=_log(row))
        _pass(row, _look(row)["old"], end="unfixed")
        return
    logger.warning(f"doll scene {row.scene_no} given up: {full}", extra=_log(row))
    old, row.preview_path = (row.best or {}).get("old"), ""
    if not old:
        motion._fail(row, reason)
        return
    motion._release(row)
    row.recipe, row.recipe_hash, row.path = old["recipe"], _hash(old["recipe"]), old["path"]
    row.status, row.tries = M.MOTION_DONE if old["path"] else M.MOTION_FINAL_QUEUED, 0
    row.error = f"다시 짜지 못해 예전 장면을 그대로 뒀어요. {reason}"
    row.best = {"old": None, "kept": True}


# ---------- 걸음의 끝 ----------

def settled(session: Session, sf: models.Shortform, run: models.ShortformMotionRun, rows: list[models.ShortformMotion]) -> None:
    """모든 장면이 끝났다(motion._settle이 걸음을 닫은 뒤 부른다). sf는 잠근 행."""
    failed = {row.scene_no: row.error for row in rows if row.status == M.MOTION_FAILED}
    jobs.files_after_commit(session, stale=[path for row in rows if (path := _look(row).get("sheet"))])  # 이웃 장면을 따질 때까지만 두는 그림
    if rows[0].level == STILL:
        for n, reason in failed.items():
            asset = jobs.live_assets(sf).get(n)
            if asset is not None and asset.kind == M.SF_ASSET_DOLL and asset.status == M.SF_ASSET_QUEUED:
                asset.status, asset.error = M.SF_ASSET_FAILED, reason
        if sf.status == M.SF_ASSETS_QUEUED and not any(a.status == M.SF_ASSET_QUEUED for a in jobs.live_assets(sf).values()):
            states.move(sf, M.SF_VOICE_WAIT)
            sf.error = ""
        return
    _record(sf, rows)
    if sf.status != M.SF_RENDER_QUEUED:
        return
    remade = [row for row in rows if "old" in (row.best or {})]
    if failed:
        reasons = dict.fromkeys(failed[n] for n in sorted(failed))  # 까닭이 같으면 한 번만
        stop(session, sf, " ".join(f"{scenes_failed([n for n in sorted(failed) if failed[n] == reason])} {reason}" for reason in reasons))
    elif remade and all(row.best.get("kept") for row in remade):  # 바뀐 것이 없으니 영상을 다시 만들지 않는다
        stop(session, sf, remade[0].error)


def stop(session: Session, sf: models.Shortform, message: str) -> None:
    """장면 영상을 다 만들지 못했다: 보고 있던 영상이 있으면 그리로, 없으면 그림·목소리 고르기로. 그려 둔 장면은 남아 다시 누르면 이어서 한다."""
    from app.shortform import self_fix

    if self_fix.failed(session, sf) or finish.failed(session, sf, message):
        return
    states.move(sf, M.SF_VOICE_WAIT)
    sf.error = message


def _record(sf: models.Shortform, rows: list[models.ShortformMotion]) -> None:
    """화질마다 걸린 시간을 편에 남긴다(서버 노트북의 속도를 아직 모른다). 이어 쓴 장면은 빼고 이번에 그린 것만."""
    drawn = [(row, (row.best or {}).get("final") or {}) for row in rows if row.final_seconds > 0]
    if not drawn:
        return
    frames = sum(blocks.frame_count(row.seconds, FPS) for row, _ in drawn)
    facts = {"scenes": len(drawn), "total": round(sum(row.final_seconds for row, _ in drawn), 1), "at": now().isoformat(),
             **{key: round(sum(float(f.get(key) or 0) for _, f in drawn), 1) for key in ("prepare", "draw")}}
    facts["frame"] = round(facts["draw"] / frames, 3) if frames else 0
    name = "high" if rows[0].level == HIGH else "draft"
    _put(sf, times={**(_state(sf).get("times") or {}), name: facts})
    logger.info(f"doll {name} drawn: {facts}", extra=_log(sf.id))


# ---------- 정리 ----------

def budget(level: str) -> int:
    """한 걸음에서 프로그램이 그리는 데 쓸 수 있는 시간(초)."""
    settings = get_settings()
    return (settings.shortform_doll_high_minutes if level == HIGH else settings.shortform_motion_budget_minutes) * 60


def spent(rows: list[models.ShortformMotion]) -> float:
    """이번 걸음에서 프로그램이 실제로 그린 시간(초). 꺼져 있던 때와 Claude를 기다린 때는 세지 않는다."""
    return sum(row.preview_seconds + row.final_seconds + (motion._age(row.claimed_at) if row.status in M.MOTION_RUNNING else 0) for row in rows)


def close_left(session: Session, sf: models.Shortform) -> None:
    """사용자가 숏폼을 다른 단계로 옮긴 커밋에서 부른다: 이제 필요 없는 인형 걸음을 바로 닫는다. 정리(sweep_run)를 기다리다 같은 단계로 다시
    돌아오면 옛 걸음이 새 일을 막는다."""
    for run in session.scalars(select(M.ShortformMotionRun).where(
            M.ShortformMotionRun.shortform_id == sf.id, M.ShortformMotionRun.finished_at.is_(None))):
        rows = motion.rows_of(session, run.id)
        if is_run(rows) and sf.status not in (WANTS_ALL if rows[0].level == STILL else (M.SF_RENDER_QUEUED,)):
            motion.close(session, run, "그사이 숏폼이 바뀌어 그만뒀어요")


def sweep_run(session: Session, sf: models.Shortform | None, run: models.ShortformMotionRun, rows: list[models.ShortformMotion]) -> None:
    """열린 인형 걸음 하나: 숏폼이 떠났으면 닫고, 끊긴 일은 다시 대기로, 그린 시간이 상한을 넘으면 멈춘다. 프로그램이 꺼져 있어도 기다린다."""
    level = rows[0].level
    if sf is None or sf.status not in (WANTS_ALL if level == STILL else (M.SF_RENDER_QUEUED,)):
        motion.close(session, run, "그사이 숏폼이 바뀌어 그만뒀어요")
        return
    if spent(rows) > budget(level):
        done = sum(row.status == M.MOTION_DONE for row in rows)
        for row in rows:
            if row.status not in M.MOTION_ENDED:
                motion._fail(row, f"그리는 시간이 {budget(level) // 60}분을 넘어 멈췄어요. {len(rows)}개 가운데 {done}개는 그려 뒀으니 다시 누르면 남은 장면부터 이어서 해요")
    for row in rows:
        if row.status not in M.MOTION_RUNNING:
            continue
        if motion._age(row.claimed_at) > JOB_MAX_SECONDS and _shown(row):
            _give_up(row, REDO, TOO_LONG)
        elif motion._age(row.claimed_at) > JOB_MAX_SECONDS:
            _rewrite(row, (row.recipe or {}).get("blocks"), f"{TOO_LONG}. 물건과 조각 수를 줄이고 더 단순하게 적어 주세요")
        elif motion._age(row.lease_at) > motion.LEASE_SECONDS:
            logger.warning("doll job lost contact, queued again", extra=_log(row))
            _requeue(row, "움직임 프로그램의 연락이 끊겼어요")
    motion._settle(session, run)


# ---------- 장면 설명 쓰기(워커) ----------

def _todo(rows: list[models.ShortformMotion]) -> tuple[str, list[models.ShortformMotion]]:
    """워커가 지금 할 것: ("look" 시험 그림 따지기 | "skip" 따지지 않고 넘기기 | "write" 설명 쓰기 | "" 없음, 줄들).
    따질 것이 묶음만큼 모이면 먼저 따지고(고친 장면을 보고 다음 장면을 쓰게), 아니면 설명을 써서 프로그램이 그릴 것을 만든다."""
    plans, reviews = ([row for row in rows if row.status == status] for status in (M.MOTION_PLAN, M.MOTION_REVIEW))
    if resting():  # Claude를 쉬는 동안: 덤인 고치기는 기다리지 않는다
        stuck = reviews + [row for row in plans if _fixing(row)]
        return ("skip", stuck) if stuck else ("", [])
    if len(reviews) < writer.BATCH and plans:
        return "write", plans
    if reviews and (len(reviews) >= writer.BATCH or not any(row.status in (M.MOTION_PREVIEW_QUEUED, M.MOTION_PREVIEW_RUNNING) and not _look(row).get("passed", True) for row in rows)
                    or max(motion._age(row.updated_at) for row in reviews) > motion.REVIEW_WAIT_SECONDS):
        return "look", reviews[: writer.BATCH]
    return "", []


def rest() -> None:
    """Claude가 한도·로그인으로 거절했다: 한동안 묻지 않는다(겹쳐 묻는 동안은 숏폼 전부, app/shortform/side.py)."""
    global _rest_until

    _rest_until = time.monotonic() + REST_SECONDS


def resting() -> bool:
    return time.monotonic() < _rest_until


def to_write(rows: list[models.ShortformMotion]) -> bool:
    return bool(_todo(rows)[0])


def todo_beside(sf: models.Shortform, rows: list[models.ShortformMotion], busy) -> tuple[str, list[models.ShortformMotion]]:
    """겹쳐 물을 때(이슈 #193) 지금 더 물을 수 있는 것 하나(_todo와 같은 이름). busy는 답을 기다리는 줄이다. 장면 사이의 이어짐을 지키려고:
    - 등장인물표는 혼자 먼저. 새 인물을 받는 동안(open)에는 설명 쓰기도 하나씩(두 답이 같은 인물을 다르게 지어내지 않게).
    - 설명은 이어진 장면끼리 앞에서부터 쓴다. 바로 앞 장면이 아직 안 써졌거나, 바로 앞뒤 장면의 답을 기다리는 중이면 그 답을 보고 쓴다.
    - 시험 그림은 앞 장면이 끝난 모습과 나란히 본다. 앞 장면이 아직 안 그려졌으면(곳이 바뀌는 데서 뒤쪽이 먼저 온 것) 그려진 뒤에 본다.
    - 떨어진 장면을 고쳐 쓰는 것과 시험 그림을 보는 것은 겹친다. 처음 쓰는 장면은 곳(place)이 바뀌는 데서만 앞을 기다리지 않고 시작한다(_strand)."""
    if resting():
        what, stuck = _todo([row for row in rows if row.id not in busy])
        return what, stuck
    reviews = [row for row in rows if row.status == M.MOTION_REVIEW and row.id not in busy and not _ending_comes(rows, row.scene_no - 1)]
    plans = [row for row in rows if row.status == M.MOTION_PLAN]
    coming = any(row.status in (M.MOTION_PREVIEW_QUEUED, M.MOTION_PREVIEW_RUNNING) and not _look(row).get("passed", True) for row in rows)
    if reviews and (len(reviews) >= writer.BATCH or not (coming or plans)
                    or max(motion._age(row.updated_at) for row in reviews) > motion.REVIEW_WAIT_SECONDS):
        return "look", reviews[: writer.BATCH]
    writing = [row for row in plans if row.id in busy]
    sheet = _state(sf).get("sheet")
    if not plans or writing and (not sheet or _state(sf).get("open")):
        return "", []
    return ("write", plans) if not sheet else ("write", batch) if (batch := _strand(rows, plans, busy, sheet)) else ("", [])


def _strand(rows: list[models.ShortformMotion], plans: list[models.ShortformMotion], busy, sheet: dict) -> list[models.ShortformMotion]:
    """이어 쓸 장면들(BATCH개까지). 처음 쓰는 것이 고쳐 쓰는 것보다 먼저. 쓸 수 있는 것이 없으면 빈 목록."""
    at, asked = {row.scene_no: row for row in rows}, {row.scene_no for row in rows if row.id in busy}
    unwritten = {row.scene_no for row in plans}
    places = {n: (sheet["scenes"].get(str(n)) or {}).get("place") for n in at}

    def cut(n: int) -> bool:
        """n이 앞 장면을 기다리지 않아도 되는 자리인가: 둘 다 처음 쓰는 장면이고 곳이 바뀐다. 어긋나면 시험 그림을 볼 때 걸리므로(critic의 6번) 그것이 켜져 있을 때만."""
        return picture_review.on() and {n - 1, n} <= unwritten and not _fixing(at[n - 1]) and not _fixing(at[n]) \
            and bool(places[n - 1] and places[n]) and places[n - 1] != places[n]

    found = []
    for start in sorted(unwritten - asked):
        if start - 1 in unwritten | asked and not cut(start):
            continue
        batch = [start]
        while len(batch) < writer.BATCH and batch[-1] + 1 in unwritten - asked:
            batch.append(batch[-1] + 1)
        if batch[-1] + 1 in asked and not cut(batch[-1] + 1):  # 바로 뒤 장면의 답을 기다리는 중이다: 닿은 장면은 그것을 보고 쓴다
            batch.pop()
        if batch:
            found.append([at[n] for n in batch])
    return min(found, key=lambda batch: (all(_fixing(row) for row in batch), batch[0].scene_no), default=[])


def write_next(session: Session, run_id: int, beat=None, ask=None, chosen: tuple | None = None) -> bool:
    """이 걸음에서 Claude에게 한 번 묻는다: 등장인물표가 없으면 그것부터, 있으면 이어진 장면 몇 개. 그린 시험 그림이 모였으면 그것을 따진다. 언제나 True(할 일을 했다).
    묻는 동안은 숏폼을 잠그지 않는다. ask(parts) → 답(시험용). chosen은 겹쳐 물을 때 고른 것 (todo_beside의 이름, 줄 번호들)."""
    sf, run, rows = _locked(session, run_id)
    if sf is None:
        session.commit()
        return True
    if chosen is None:
        what, plans = _todo(rows)
    else:  # 고른 뒤 바뀐 줄은 뺀다
        what, wanted = chosen[0], {"look": (M.MOTION_REVIEW,), "write": (M.MOTION_PLAN,), "skip": (M.MOTION_REVIEW, M.MOTION_PLAN)}[chosen[0]]
        plans = [row for row in rows if row.id in chosen[1] and row.status in wanted]
    if what in ("look", "skip"):
        return _look_next(session, sf, run, plans, beat, ask, skip=what == "skip")
    script, sheet = _script(sf), _state(sf).get("sheet")
    batch = [row for i, row in enumerate(plans[: writer.BATCH]) if row.scene_no == plans[0].scene_no + i] if sheet else plans
    refused = "" if sheet else str(_state(sf).get("problems") or "")  # 등장인물표가 마지막에 거절된 까닭
    if refused and any(row.asks >= SHEET_MAX for row in batch):
        logger.warning(f"doll sheet given up after {SHEET_MAX} asks, last refused: {refused}", extra=_log(sf.id))
    why = f"까닭: {said}. " if (said := looked.refused(refused)) else ""
    for row in batch:
        row.asks += 1  # 부르기 전에 센다: 부르다 워커가 죽어도 끝없이 되풀이하지 않게
        if row.asks > (ASKS_MAX if sheet else SHEET_MAX):
            _give_up(row, f"AI가 장면을 짜지 못했어요. {why}잠시 뒤 그 장면의 [이 장면 다시 짜기]를 눌러 주세요.")
    batch = [row for row in batch if row.status == M.MOTION_PLAN]
    motion._settle(session, run)
    if not batch:
        session.commit()
        return True
    items = [_item(sf, row.scene_no, row.text, row.seconds, list(row.history or []), row.picture, _look(row)["old"].get("parts") or {} if _fixing(row) else None, row) for row in batch]
    script = [replace(line, gag=item.gag) if (item := next((i for i in items if i.n == line.n), None)) else line for line in script]
    ids, problems, is_open = [row.id for row in batch], str(_state(sf).get("problems") or ""), bool(_state(sf).get("open"))
    before, after = _near(sf, rows, items[0].n - 1), _near(sf, rows, items[-1].n + 1)
    coming = before is None and any(row.scene_no == items[0].n - 1 and row.status == M.MOTION_PLAN for row in rows)
    shortform_id, topic, title, people, asked = sf.id, sf.topic, sf.title, _people(sf), _state(sf).get("asked")
    session.commit()
    what = "등장인물 정하는" if sheet is None else f"장면 {', '.join(str(i.n) for i in items)} 짜는"
    started, failure, answer = time.monotonic(), None, None
    try:
        with beat(f"숏폼 {shortform_id} {what} 중") if beat else motion._nothing():
            answer = writer.write_sheet(topic, title, script, problems, ask, people, asked) if sheet is None else writer.write_scenes(
                sheet, script, items, before, after, ask, is_open, coming)
    except Exception as exc:  # 어떤 오류든 대기열을 멈추지 않는다
        failure = exc
        logger.warning(f"doll writing failed: {type(exc).__name__}: {exc}", extra=_log(shortform_id))
    sf, run, rows = _locked(session, run_id)
    if sf is None:
        session.commit()
        logger.info("shortform changed while writing doll scenes, result dropped", extra=_log(shortform_id))
        return True
    batch = [row for row in rows if row.id in ids and row.status == M.MOTION_PLAN]
    for row in batch if failure is not None else []:
        if _fixing(row):  # 고치기는 덤이라 기다리거나 다시 묻지 않는다
            _give_up(row, f"{type(failure).__name__}")
    batch = [row for row in batch if row.status == M.MOTION_PLAN]
    if isinstance(failure, (claude_code.ClaudeLoginError, claude_code.ClaudeLimitError)):  # 이 편 탓이 아니다: 쉬었다가 처음부터
        rest()
        if batch:  # 고치던 장면뿐이면 예전 것으로 갔으니 기다릴 것이 없다
            sf.error = f"{failure} 잠시 뒤 저절로 다시 해 봐요."
        for row in batch:
            row.asks = 0
    elif failure is None:
        if not resting():  # 함께 묻던 다른 것이 한도에 걸렸으면 그 알림을 남긴다
            sf.error = ""
        if sheet is None:
            _keep_sheet(sf, *answer)
            for row in batch if answer[0] else []:
                row.asks = 0
        else:
            things = (_state(sf).get("sheet") or sheet)["things"]
            for row in batch:
                made = answer[row.scene_no]
                if made.scene is not None and things != sheet["things"]:  # 묻는 사이 다른 장면이 물건을 새로 지었다: 지금 표의 모양으로 다시 입힌다
                    now_, item = _state(sf)["sheet"], next(i for i in items if i.n == row.scene_no)
                    gone, made = _gag_notes(made.notes), writer.dress(made.raw, now_, row.scene_no, is_open, item.rebuild, writer.said_of(now_, item))  # 말하는 입도 다시 넣는다
                    made.notes = gone + made.notes
                _keep_scene(sf, row, made)
    motion._settle(session, run)
    session.commit()
    logger.info(f"doll {'sheet' if sheet is None else f'scenes {[i.n for i in items]}'} written in {time.monotonic() - started:.0f}s", extra=_log(shortform_id))
    return True


def _locked(session: Session, run_id: int) -> tuple:
    """(잠근 숏폼, 걸음, 줄들). 걸음이 닫혔거나 숏폼이 떠났으면 (None, …)."""
    run = session.get(M.ShortformMotionRun, run_id)
    sf = session.get(M.Shortform, run.shortform_id, with_for_update=True, populate_existing=True) if run is not None else None
    run = session.get(M.ShortformMotionRun, run_id, populate_existing=True)
    if sf is None or run is None or run.finished_at is not None:
        return None, None, []
    rows = motion.rows_of(session, run_id)
    return (sf, run, rows) if rows and wants(sf, rows[0]) else (None, None, [])


def _change(sf: models.Shortform, n: int) -> str:
    """대본이 정한 "A → B". 지시가 예전 문장 것이면(고치고도 그대로 둔 장면) 빈 값."""
    scene = _numbers(sf).get(n) or {}
    return "" if refit.stale(scene) else motion.goal_of(scene.get("visual"))


def _item(sf: models.Shortform, n: int, text: str, seconds: float, history: list = (), wish: str = "",
          rebuild: dict | None = None, row: models.ShortformMotion | None = None) -> writer.Item:
    """장면 하나를 Claude에게 줄 모양으로. 말한 이와 화면 속 장난은 지어낸 이야기(병맛, 이슈 #180)의 장면에만 있다. wish는 사람의 것과 AI 검수의 것을 나눠 준다."""
    scene = _numbers(sf).get(n) or {}
    gag, gone, found = str(scene.get("gag") or ""), _gone(sf, n, row), wish.startswith(CHECKED)
    return writer.Item(n, text, seconds, _change(sf, n), list(history), "" if found else wish, str(scene.get("speaker") or ""), "" if gone else gag, rebuild,
                       found=wish.removeprefix(CHECKED).strip() if found else "", dropped=gone)


def _gag_notes(notes: list) -> list[str]:
    return [str(note) for note in notes if str(note).startswith(writer.GAG_GONE)]


def _gone(sf: models.Shortform, n: int, row: models.ShortformMotion | None = None) -> str:
    """사용자의 바람대로 뺀 화면 속 장난: 지금 쓰는 설명 → 그림 줄 → 등장인물표의 기록에서(다시 짜는 중이면 앞의 설명을 두고 적은 것일 때만). 뺀 적이 없거나 대본의 장난이 바뀌었으면 빈 값."""
    gag, asset = str((_numbers(sf).get(n) or {}).get("gag") or ""), jobs.live_assets(sf).get(n)
    meta = jobs.asset_meta(sf, asset.id) if asset is not None else {}
    notes = (row.best or {}).get("notes") if row is not None else None
    notes = meta.get("notes") if notes is None else notes
    if not gag or notes is not None:
        return gag if gag and f"{writer.GAG_GONE}{gag}" in notes else ""
    plan_ = ((_state(sf).get("sheet") or {}).get("scenes") or {}).get(str(n)) or {}
    old = next((a.prompt for a in sf.assets if a.id == meta.get("before")), "")  # 버린 줄에도 설명은 남아 있다
    return gag if plan_.get("dropped") == gag and (not old or _hash(_recipe(sf, json.loads(old))) == plan_.get("of")) else ""


def _script(sf: models.Shortform) -> list:
    return [_item(sf, n, str(scene.get("text") or ""), assets.scene_seconds(sf, scene)) for n, scene in _numbers(sf).items()]


def _people(sf: models.Shortform) -> list[dict]:
    """이야기에 적힌 등장인물 [{name, look}](병맛 대본에만)."""
    found = ((sf.research or {}).get("story") or {}).get("characters")
    return [who for who in found if isinstance(who, dict) and who.get("name")] if isinstance(found, list) else []


def _near(sf: models.Shortform, rows: list[models.ShortformMotion], n: int) -> tuple[int, dict] | None:
    """이웃 장면의 지금 설명: 이번 걸음에서 쓴 것 → 그림 줄의 것."""
    for row in rows:
        if row.scene_no == n and row.recipe and (row.status != M.MOTION_PLAN or _fixing(row)):
            return n, row.recipe["blocks"]
    scene = scene_of(jobs.live_assets(sf).get(n))
    return (n, scene) if scene else None


def _keep_sheet(sf: models.Shortform, sheet: dict | None, problems: list[str]) -> None:
    if sheet is None:
        logger.info(f"doll sheet refused: {problems}", extra=_log(sf.id))
        _put(sf, problems="\n".join(problems)[:4000])
    else:
        _put(sf, sheet=sheet, script=_texts(sf), open=None, problems=None, asked=None)


def _keep_scene(sf: models.Shortform, row: models.ShortformMotion, made: writer.Written) -> None:
    row.attempts, row.asks = row.attempts + 1, 0
    if made.scene is None:
        logger.info(f"doll scene {row.scene_no} refused (write {row.attempts}): {made.problems}", extra=_log(row))
        _rewrite(row, made.raw, "\n".join(f"- {text}" for text in made.problems))
        return
    if made.new_cast:
        sheet = _state(sf)["sheet"]
        _put(sf, sheet={**sheet, "cast": {**made.new_cast, **sheet["cast"]}})
    row.recipe = _recipe(sf, made.scene)
    row.recipe_hash, row.status, row.tries, row.error = _hash(row.recipe), M.MOTION_PREVIEW_QUEUED, 0, ""
    row.best = {**(row.best or {}), "notes": made.notes[:8]}
    _put_look(row, passed=not picture_review.on(), parts=made.new_parts or None)


# ---------- 보고 고치기(이슈 #186) ----------

def names_of(sf: models.Shortform, scene: dict | None = None) -> dict[str, str]:
    """화면에 보일 때 쓰는 이름: 인물·물건의 id → 등장인물표의 이름, 이름이 없으면 종류(어른·냄비)."""
    return looked.names(_state(sf).get("sheet") or {}, scene or {})


LOOKED, LOOKED_FIXES, LOOKED_END = "looked", "looked_fixes", "looked_end"  # 그림 줄의 덧붙임(asset_meta): 무엇이 걸려 어떻게 고쳤는지. 화면에는 looked.view가 줄여 보인다


def _looked(row: models.ShortformMotion) -> dict:
    """그림 줄에 남길 것. 걸린 것이 없었으면 빈 값."""
    fixes, end = _look(row).get("fixes") or [], _look(row).get("end") or ""
    return {LOOKED: looked.line(fixes, end), LOOKED_FIXES: fixes, LOOKED_END: end} if fixes else {}


def _look(row: models.ShortformMotion) -> dict:
    """best["look"]: {passed(따지기가 끝났다), fixes[{why, how}], warned(프로그램의 알림으로 이미 고쳤다), old(고치기 전의 것), sheet(고른 것의 시험 그림), parts(새로 지은 물건),
    end("kept" 고친 것보다 앞의 것이 나았다 | "unfixed" 고쳐 쓰지 못했다 | "left" 고쳤지만 아직 걸리는 것이 있다 |
    "unseen" 고친 뒤 다시 보지 못해 앞의 것과 견주지 못했다 | "")}."""
    return dict((row.best or {}).get("look") or {})


def _put_look(row: models.ShortformMotion, **values) -> None:
    row.best = {**(row.best or {}), "look": {key: value for key, value in {**_look(row), **values}.items() if value is not None}}


def _fixing(row: models.ShortformMotion) -> bool:
    """시험 그림을 보고 고치는 중인가(돌아갈 앞의 것이 있다)."""
    return bool(_look(row).get("old"))


def _version(row: models.ShortformMotion, why: list = (), fix: str = "") -> dict:
    best = row.best or {}
    return {"recipe": row.recipe, "notes": best.get("notes") or [], "sheet": row.preview_path, "why": list(why), "fix": fix, "alarms": _alarms(row),
            "parts": _look(row).get("parts") or {}}


def _alarms(row: models.ShortformMotion) -> list[str]:
    """프로그램이 시험 그림을 그리며 알린 것 가운데 고칠 까닭(화면에 안 나온다, 시간이 모자라 덜 간다, 주인공이 작다…)과, 말한 이가 장면에 없다는 것(#191)."""
    best = row.best or {}
    notes = [*(note for note in best.get("notes") or [] if any(mark in str(note) for mark in (writer.UNSEEN, writer.UNKNOWN))), *((best.get("preview") or {}).get("notes") or [])]
    return [str(note) for note in notes if not any(quiet in str(note) for quiet in QUIET)]


def _pass(row: models.ShortformMotion, version: dict, end: str = "") -> None:
    """이 설명으로 정했다: 한 장과 장면 영상을 그리러 보낸다. 새로 지은 물건이 있으면 등장인물표에도 적어 다음에 쓰는 장면부터 같은 모양이게 한다."""
    motion._release(row)
    sf = object_session(row).get(M.Shortform, row.shortform_id)
    sheet = _state(sf).get("sheet")
    if version["parts"] and sheet:
        _put(sf, sheet={**sheet, "things": {name: {**thing, "parts": version["parts"][name]} if name in version["parts"] else thing
                                            for name, thing in sheet["things"].items()}})
    row.recipe, row.recipe_hash = version["recipe"], _hash(version["recipe"])
    row.preview_path, row.status, row.tries, row.asks, row.error = "", M.MOTION_PREVIEW_QUEUED, 0, 0, ""
    row.best = {**(row.best or {}), "notes": version["notes"]}
    _put_look(row, passed=True, old=None, parts=None, sheet=version["sheet"] or None, end=end or None)


def _fix(row: models.ShortformMotion, version: dict, worse: list = ()) -> None:
    """version을 고쳐 쓰게 한다. worse는 앞서 고쳐 봤지만 더 나빴던 까닭."""
    look_, alarms = _look(row), [] if _look(row).get("warned") else version["alarms"]
    why = [*version["why"], *(_short_alarm(a) for a in alarms)]
    problems = "\n".join([
        "이 설명대로 그린 그림을 보고 걸린 것이에요. 걸리지 않은 것(행동·물건·자리)은 그대로 두고 이것만 고치세요. "
        "지은 물건(build)이 알아보기 어렵다고 걸렸으면 등장인물표의 것이라도 parts를 새로 지어 조각마다 모두 적으세요(이번에는 적은 대로 그려요).",
        *(f"- {text}" for text in version["why"]), *([f"고칠 방향: {version['fix']}"] if version["fix"] else []),
        *(f"- 프로그램의 알림: {text}" for text in alarms),
        *([f"앞서 이렇게 고쳐 봤더니 더 나빠졌어요(다른 길로 고치세요): {' / '.join(worse)}"] if worse else [])])
    row.history = [{"recipe": version["recipe"]["blocks"], "problems": problems[:6000]}]  # 앞의 거절들은 이 설명에서 이미 풀렸다
    row.recipe, row.recipe_hash = version["recipe"], _hash(version["recipe"])  # 이웃 장면을 쓸 때 보일 것
    row.preview_path, row.status, row.tries, row.asks, row.attempts = "", M.MOTION_PLAN, 0, 0, 0
    _put_look(row, passed=False, old=version, warned=bool(look_.get("warned") or alarms) or None,
              fixes=[*(look_.get("fixes") or []), {"why": why[:4], "how": version["fix"]}])


def _short_alarm(text: str) -> str:
    """프로그램의 알림에서 무엇이 걸렸는지만(뒤는 고치는 법이다)."""
    return re.split(r"(?<=요)[(.]", re.sub(r"^\w+\[\d+\](\(\w+\))?: ", "", text))[0].strip()[:critic.WHY_MAX]


def _judge(row: models.ShortformMotion, verdict: critic.Verdict | None, hurry: bool) -> None:
    """시험 그림의 판정대로: 그대로 쓰거나, 고치거나, 고치기 전의 것으로. verdict가 없으면(답을 못 받음) 방금 그린 것을 쓴다."""
    look_ = _look(row)
    old, new = look_.get("old"), _version(row, *((verdict.problems, verdict.fix) if verdict else ()))
    if verdict is None:
        _pass(row, new, end="unseen" if old else "")
        return
    use, worse = (new, []) if verdict.better or not old else (old, verdict.problems)
    caught = bool(use["why"]) or bool(use["alarms"] and not look_.get("warned"))
    logger.info(f"doll scene {row.scene_no} looked at: ok={verdict.ok} better={verdict.better} problems={verdict.problems} alarms={new['alarms']}", extra=_log(row))
    if caught and len(look_.get("fixes") or []) < FIXES_MAX and not hurry:
        _fix(row, use, worse)
    else:
        _pass(row, use, end="kept" if use is old else "left" if use["why"] and old else "")


def _look_next(session: Session, sf: models.Shortform, run: models.ShortformMotionRun, batch: list[models.ShortformMotion], beat, ask, skip: bool) -> bool:
    """시험 그림들을 Claude에게 한 번 보이고 판정대로 한다. 못 물으면(오류·한도) 넘긴다: 초안은 나와야 한다. sf는 잠근 행, 커밋은 여기서."""
    for row in batch:
        row.asks += 1  # 부르기 전에 센다: 부르다 워커가 죽어도 끝없이 되풀이하지 않게
        if skip and _fixing(row) and row.status == M.MOTION_PLAN:
            _pass(row, _look(row)["old"], end="unfixed")
        elif skip or row.asks > ASKS_MAX:
            _judge(row, None, True)
    batch = [row for row in batch if row.status == M.MOTION_REVIEW]
    if not batch:
        motion._settle(session, run)
        session.commit()
        return True
    rows, plans = motion.rows_of(session, run.id), (_state(sf).get("sheet") or {}).get("scenes") or {}
    asked = [(_item(sf, row.scene_no, row.text, row.seconds, wish=row.picture, row=row), str((plans.get(str(row.scene_no)) or {}).get("beat") or ""),
              _alarms(row), row.preview_path, _look(row).get("old") or {}, _ending(rows, row.scene_no - 1)) for row in batch]
    ids, run_id, shortform_id = [row.id for row in batch], run.id, sf.id
    session.commit()
    started, failure, verdicts = time.monotonic(), None, {}
    try:
        items = [critic.Shown(i.n, i.text, i.seconds, critic.small(motion.absolute(sheet).read_bytes()), beat_, i.speaker, i.gag, i.wish, [*notes, *([f"앞서 AI 검수가 찾은 것: {i.found}"] if i.found else [])],
                              _picture(ending, critic.last_cell), _picture(old.get("sheet", ""), critic.small),
                              [*old.get("why", []), *map(_short_alarm, old.get("alarms", []))]) for i, beat_, notes, sheet, old, ending in asked]
        with beat(f"숏폼 {shortform_id} 장면 {', '.join(str(i.n) for i in items)} 그린 그림 보는 중") if beat else motion._nothing():
            verdicts = critic.look(items, ask)
    except Exception as exc:  # 어떤 오류든 대기열을 멈추지 않는다
        failure = exc
        logger.warning(f"doll look skipped: {type(exc).__name__}: {exc}", extra=_log(shortform_id))
    sf, run, rows = _locked(session, run_id)
    if sf is None:
        session.commit()
        return True
    if isinstance(failure, (claude_code.ClaudeLoginError, claude_code.ClaudeLimitError)):
        rest()
        if any(row.status == M.MOTION_PLAN and not _fixing(row) for row in rows):  # 아직 쓸 장면이 있어 기다려야 한다
            sf.error = f"{failure} 잠시 뒤 저절로 다시 해 봐요."
    hurry = spent(rows) > budget(rows[0].level) * FIX_SHARE
    for row in rows:
        if row.id in ids and row.status == M.MOTION_REVIEW:
            _judge(row, verdicts.get(row.scene_no), hurry)
    motion._settle(session, run)
    session.commit()
    logger.info(f"doll scenes {[i.n for i, *_ in asked]} looked at in {time.monotonic() - started:.0f}s", extra=_log(shortform_id))
    return True


def _ending_comes(rows: list[models.ShortformMotion], n: int) -> bool:
    """그 장면이 끝난 모습이 아직 없지만 곧 그려지는가."""
    return any(row.scene_no == n and row.status in (M.MOTION_PLAN, M.MOTION_PREVIEW_QUEUED, M.MOTION_PREVIEW_RUNNING) for row in rows) and not _ending(rows, n)


def _ending(rows: list[models.ShortformMotion], n: int) -> str:
    """그 장면이 끝난 모습이 담긴 파일: 이번 걸음의 시험 그림(고치는 중이면 고치기 전의 것) → 이어 쓰는 장면 영상. 없으면 빈 값."""
    row = next((row for row in rows if row.scene_no == n), None)
    if row is None:
        return ""
    look_ = _look(row)
    sheet = row.preview_path if row.status == M.MOTION_REVIEW else look_.get("sheet") or (look_.get("old") or {}).get("sheet")
    return sheet or (row.path if row.status == M.MOTION_DONE else "")


def _picture(relative: str, cut) -> bytes | None:
    """견줄 그림: 시험 그림이면 cut으로 다듬고, 장면 영상이면 마지막 때. 없거나 못 열면(오래돼 치웠다) 없이 묻는다."""
    try:
        if not relative.endswith(".mp4"):
            return cut(motion.absolute(relative).read_bytes()) if relative else None
        video = cv2.VideoCapture(str(motion.absolute(relative)))
        try:
            video.set(cv2.CAP_PROP_POS_FRAMES, max(video.get(cv2.CAP_PROP_FRAME_COUNT) - 1, 0))
            ok, frame = video.read()
        finally:
            video.release()
        return cv2.imencode(".jpg", frame)[1].tobytes() if ok else None
    except (OSError, ValueError, cv2.error) as exc:
        logger.warning(f"doll picture unreadable, looking without it: {type(exc).__name__}: {exc}")
        return None


# ---------- 영상에 넣기·화면 ----------

def finished(sf: models.Shortform, rows: list[models.ShortformMotion]) -> dict[int, tuple[str, float]]:
    live = jobs.live_assets(sf)
    return {row.scene_no: (row.path, row.seconds) for row in rows if row.status == M.MOTION_DONE and row.path and row.level != STILL
            and (asset := live.get(row.scene_no)) is not None and asset.kind == M.SF_ASSET_DOLL and asset.path == row.source_path}


def stretch(drawn: float, seconds: float) -> tuple:
    """엔진의 상한(20초)까지 그린 장면 영상을 더 긴 장면에 맞춰 천천히 트는 매듭(SceneInput.retime). 행동의 때는 장면 길이의 비율이라 말과 그대로
    맞는다. 늘일 일이 아니면 빈 값."""
    return ((0.0, 0.0), (drawn, seconds)) if seconds > blocks.SECONDS[1] and abs(drawn - blocks.SECONDS[1]) < 0.1 else ()


def missing_clips(sf: models.Shortform, motions: dict) -> list[int]:
    """장면 영상이 없어 영상을 만들 수 없는 인형 장면. 한 장(멈춘 그림)으로 대신하지 않는다."""
    return sorted(n for n, asset in jobs.live_assets(sf).items() if asset.kind == M.SF_ASSET_DOLL and n in _numbers(sf) and n not in motions)


_STEPS = {M.MOTION_PLAN: "장면 짜는 중", M.MOTION_PREVIEW_QUEUED: "한 장 그릴 차례 기다림", M.MOTION_PREVIEW_RUNNING: "한 장 그리는 중",
          M.MOTION_REVIEW: "그린 그림 보는 중", M.MOTION_FINAL_QUEUED: "장면 영상 차례 기다림", M.MOTION_FINAL_RUNNING: "장면 영상 그리는 중"}
WRITING, LOOKING, DRAWING = "장면 짜는", "보고 고치는", "그리는"


def _phase(row: models.ShortformMotion) -> str:
    """이 장면이 지금 어느 때인가: 짜는 중 → 보고 고치는 중 → 그리는 중."""
    if not _look(row).get("passed", True) or _fixing(row):
        return LOOKING
    return WRITING if row.status == M.MOTION_PLAN else DRAWING


def scene_view(row: models.ShortformMotion) -> dict:
    facts = (row.best or {}).get("still" if row.level == STILL else "final") or {}
    label, note, more = _STEPS.get(row.status, ""), plain(row.error), ""  # more: 화면이 "자세히"로 접는 것(그린 시간)
    if row.status == M.MOTION_DONE:
        label = f"{LEVEL_LABELS[row.level]} 다 됨"
        gone = _gone(object_session(row).get(M.Shortform, row.shortform_id), row.scene_no, row)
        note = ". ".join(t for t in (f"{writer.GAG_GONE}{gone}" if gone else "", note) if t)
        if facts.get("draw"):
            more = f"준비 {facts['prepare']:.0f}초 · 그리기 {facts['draw']:.0f}초 · 한 장 {facts['frame']:.2f}초"
    elif row.status == M.MOTION_FAILED:
        label = "못 그림"
    elif _phase(row) == LOOKING:
        fixes = _look(row).get("fixes") or []
        label = f"보고 고치는 중({len(fixes)}번째)" if fixes else f"{'그린 그림 보는' if row.status == M.MOTION_REVIEW else '볼 그림 그리는'} 중"
        note = looked.view("", fixes, _look(row).get("end") or "", names_of(object_session(row).get(M.Shortform, row.shortform_id), (row.recipe or {}).get("blocks")))[0]
    elif row.status == M.MOTION_PLAN and row.attempts:
        label = f"장면 다시 짜는 중({row.attempts + 1}번째)"
    return {"n": row.scene_no, "state": row.status if row.status in M.MOTION_ENDED else "working", "label": label, "note": note, "more": more}


def label_of(rows: list[models.ShortformMotion]) -> str:
    """지금 하는 것과 끝난 장면 수. 여러 장면이 저마다 다른 때이면 앞선 때를 적는다."""
    done, phases = sum(row.status in M.MOTION_ENDED for row in rows), {_phase(row) for row in rows if row.status not in M.MOTION_ENDED}
    doing = next((phase for phase in (WRITING, LOOKING) if phase in phases), DRAWING if rows[0].level == STILL else f"{LEVEL_LABELS[rows[0].level]} {DRAWING}")
    return f"{'인형 ' if doing == WRITING else ''}{doing} 중 {done}/{len(rows)}"


def eta(session: Session, rows: list[models.ShortformMotion]) -> int:
    """남은 시간 어림(초): 같은 화질로 최근에 그린 장면의 평균. 그린 적이 없으면 0(모름)."""
    took = M.ShortformMotion.preview_seconds if rows[0].level == STILL else M.ShortformMotion.final_seconds
    recent = list(session.scalars(select(took).where(M.ShortformMotion.level == rows[0].level, took > 0)
                                  .order_by(M.ShortformMotion.id.desc()).limit(20)))
    left = sum(row.status not in M.MOTION_ENDED for row in rows)
    return round(sum(recent) / len(recent) * left) if recent else 0


def view(session: Session, sf: models.Shortform) -> dict | None:
    """한 편 화면의 인형 칸: {waiting(기다리는 까닭, 그릴 것이 없을 때는 누르면 기다리게 된다는 알림), times(화질마다 걸린 시간)}. 인형 편이 아니면 None."""
    if not look.is_doll(sf):
        return None
    note = agent_note(session)
    working = sf.status in WANTS_ALL or motion.open_run(session, sf.id) is not None
    return {"waiting": note if working else IDLE_NOTES.get(note, ""), "times": _state(sf).get("times") or {}}
