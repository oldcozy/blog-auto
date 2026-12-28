"""그림 검수(이슈 #147): 그린 그림을 Claude가 보고, 걸리면 고칠 점을 넣어 한 번만 다시 그려 나은 것을 쓴다. 편을 다 그리면 작은 그림
한 장으로 모아 보고 가장 약한 장면을 두 장까지만, 서로 비슷해 되풀이로 보이는 장면은 덜 중요한 쪽을 두 장까지만(이슈 #160, 상한은 redraws) 다시 그린다.

그림 걸음(jobs.AssetsStep)이 그림을 한 장 그릴 때마다 mark로 '볼 차례'를 남기고, 다음 차례에 prepare가 그것을 꺼낸다(걸음 하나에 그림은
많아야 한 장). 볼 차례는 asset_meta["check"]에 둔다: {state: todo|redo|done|skipped, problems, redrawn, sheet, fix, similar}.
- 새로 그린 그림만 본다. 사용자가 올린 그림과 이 기능 전에 그린 그림은 건드리지 않는다.
- 다시 그리기도 한도·예산을 센다(jobs._locked_spend_reason → charge). 막혀 있으면 보기만 하고 걸린 점을 장면에 적는다.
- 무엇이 실패해도(로그인·한도·시간·이상한 답) 처음 그림으로 간다. 편은 멈추지 않는다. 잇달아 두 번 실패하면 한 시간 동안 보지 않는다.
- 움직임 걸음과 완성본 검수가 그림 하나를 고쳐 그릴 때도(이슈 #160) 같은 길을 쓴다: redo_job → redraw → save.
"""

import io
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy.orm import Session

from app import drawing, models
from app.ai import claude_code, examples
from app.ai import picture_check as critic
from app.ai import shortform as writer
from app.config import get_settings
from app.shortform import jobs, kept, look, providers, redraws

logger = logging.getLogger("worker")

CHECK = "check"  # asset_meta의 자리
TODO, REDO, DONE, SKIPPED = "todo", "redo", "done", "skipped"
STATE_KEY = "picture_check"  # options의 자리: {fails, failed_at}
FAILS_MAX, REST_SECONDS = 2, 3600
SHEET_LEAST = 4  # 새로 그린 그림이 이만큼은 있어야 모아 본다(장면 하나만 다시 그렸을 때는 보지 않는다)
WARNING = "그림 검수: "
SMALL_SIDE = 640
CELL = (270, 480)
COLUMNS = 5


@dataclass
class CheckJob:
    """그림 걸음의 한 차례: 그림 한 장 보기(todo)·정해 둔 대로 다시 그리기(redo)·모아 보기(sheet)."""

    kind: str
    shortform_id: int
    owner_id: int | None = None
    asset_id: int = 0
    path: str = ""  # 볼 그림(업로드 폴더 기준)
    draw: object = None  # jobs.AssetJob: 다시 그릴 때의 지시문·화풍
    refused: str = ""  # 다시 그릴 수 없는 까닭(제공자 꺼짐·상한)
    scene_no: int = 0
    text: str = ""
    before: list = field(default_factory=list)  # [(장면 번호, 경로)]
    hero: str = ""
    fix: str = ""  # redo: 모아 보기가 적은 고칠 점
    why: str = ""
    pictures: dict = field(default_factory=dict)  # sheet: 장면 번호 → (그림 줄 id, 경로, 글)
    topic: str = ""
    fixed: set = field(default_factory=set)  # sheet: 비슷해도 다시 그릴 수 없는 장면


@dataclass
class CheckResult:
    state: str = DONE
    problems: list = field(default_factory=list)
    redraw: providers.ImageResult | None = None  # 다시 그린 그림(돈이 들었으면 고르지 않아도 적는다)
    use_new: bool = False
    weak: list = field(default_factory=list)
    similar: list = field(default_factory=list)
    failed: bool = False  # Claude에게 묻지 못했다(잇달아 실패하면 쉰다)


def on() -> bool:
    settings = get_settings()
    return settings.shortform_check == "on" and not writer._fake() and bool(settings.claude_code_oauth_token.strip())


def _state(sf) -> dict:
    return dict((sf.options or {}).get(STATE_KEY) or {})


def _resting(sf) -> bool:
    state = _state(sf)
    return int(state.get("fails") or 0) >= FAILS_MAX and time.time() - float(state.get("failed_at") or 0) < REST_SECONDS


def check_of(sf: models.Shortform, asset_id: int) -> dict:
    return dict(jobs.asset_meta(sf, asset_id).get(CHECK) or {})


def _put(sf: models.Shortform, asset_id: int, **values) -> None:
    jobs.put_asset_meta(sf, asset_id, **{CHECK: {**check_of(sf, asset_id), **values}})


def mark(sf: models.Shortform, asset: models.ShortformAsset) -> None:
    """그림 한 장을 새로 그렸다: 다음 차례에 본다."""
    if on() and not _resting(sf):
        _put(sf, asset.id, state=TODO)


def _picture_of(sf: models.Shortform, asset: models.ShortformAsset) -> str:
    return jobs.card_background(sf, asset) if asset.kind == models.SF_ASSET_CARD else asset.path


def _checked(sf: models.Shortform) -> dict[int, models.ShortformAsset]:
    """검수 표시가 있는, 지금 붙어 있는 다 된 그림."""
    return {n: asset for n, asset in sorted(jobs.live_assets(sf).items())
            if asset.status == models.SF_ASSET_DONE and check_of(sf, asset.id) and _picture_of(sf, asset)}


def _next(sf: models.Shortform) -> tuple[str, models.ShortformAsset | None]:
    if not on():
        return "", None
    found = _checked(sf)
    for kind in (TODO, REDO):
        for asset in found.values():
            if check_of(sf, asset.id).get("state") == kind:
                return kind, asset
    if jobs._next_queued_front(sf) is None and not _resting(sf):
        fresh = [a for a in found.values() if not check_of(sf, a.id).get("sheet")]
        if len(fresh) >= SHEET_LEAST:
            return "sheet", None
    return "", None


def pending(sf: models.Shortform) -> bool:
    return bool(_next(sf)[0])


def prepare(session: Session, sf: models.Shortform) -> CheckJob | None:
    kind, asset = _next(sf)
    if not kind:
        return None
    if kind == "sheet":
        return CheckJob("sheet", sf.id, sf.owner_id, topic=sf.topic, pictures={
            n: (a.id, _picture_of(sf, a), str(jobs.scene_by_no(sf, n).get("text") or "")) for n, a in jobs.live_assets(sf).items()
            if a.status == models.SF_ASSET_DONE and a.kind in (models.SF_ASSET_GEN_IMAGE, models.SF_ASSET_CARD) and _picture_of(sf, a)},
            fixed={n for n, a in jobs.live_assets(sf).items() if redraws.untouchable(sf, n) or redraws.used(sf, n) or not check_of(sf, a.id)})
    return _job(session, sf, asset, kind)


def _job(session: Session, sf: models.Shortform, asset: models.ShortformAsset, kind: str) -> CheckJob:
    n = asset.scene_no
    scene = jobs.scene_by_no(sf, n)
    waiting = sum(a.status == models.SF_ASSET_QUEUED for a in sf.assets)  # 아직 그리지 않은 장면 몫은 남겨 두고 센다
    refused = providers.image_off_reason() or jobs._locked_spend_reason(session, providers.image_estimate_usd() * (1 + waiting))
    before = [(m, a.path) for m, a in sorted(jobs.live_assets(sf).items())
              if m != n and a.kind == models.SF_ASSET_GEN_IMAGE and a.status == models.SF_ASSET_DONE and a.path]
    meta = check_of(sf, asset.id)
    draw = jobs.draw_job(sf, asset, refused)
    if meta.get("similar") and not draw.same_object:
        draw.reference = ""  # 다른 색으로 보이려고 다시 그린다: 색감을 맞추는 기준 그림은 주지 않는다
    return CheckJob(kind, sf.id, sf.owner_id, asset.id, _picture_of(sf, asset), draw, refused, n,
                    str(scene.get("text") or ""), before[:1] + before[1:][-1:], writer.hero_of(scene.get("visual")),
                    str(meta.get("fix") or ""), str(meta.get("why") or ""), topic=sf.topic)


def redo_job(session: Session, sf: models.Shortform, asset: models.ShortformAsset, fix: str, why: str) -> CheckJob:
    """정해 둔 대로(fix, 영어) 그림 하나를 고쳐 그리는 일. 그려도 되는지는 부르는 쪽이 먼저 본다(redraws.refusal)."""
    job = _job(session, sf, asset, REDO)
    job.fix, job.why = fix[: critic.FIX_MAX * 2], why
    return job


def redraw(job: CheckJob, ask=None) -> CheckResult:
    """redo_job을 그리고 처음 그림과 견준다(DB 없이. 쓴 돈은 바로 적는다). 절대 던지지 않는다. 결과는 save로 붙인다."""
    result = run(job, jobs.AssetsStep._draw, ask)
    if result.redraw is not None:
        jobs.charge(job.shortform_id, job.owner_id, result.redraw)
    return result


# ---------- 보기(DB 없이) ----------

def _file(relative: str) -> Path:
    return Path(get_settings().upload_dir) / relative


def _bytes(data: bytes) -> bytes:
    """그림 결과(PNG 등)를 Claude에 보낼 JPEG로."""
    with Image.open(io.BytesIO(data)) as opened:
        image = opened.convert("RGB")
    image.thumbnail((writer.PLAN_IMAGE_SIDE, writer.PLAN_IMAGE_SIDE))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue()


def _small(path: Path) -> bytes:
    out = io.BytesIO()
    drawing.open_photo(path, SMALL_SIDE).save(out, "JPEG", quality=80)
    return out.getvalue()


def sheet_of(pictures: dict) -> bytes:
    """장면 그림을 차례대로 작게 붙인 한 장(칸 왼쪽 위에 장면 번호)."""
    rows = -(-len(pictures) // COLUMNS)
    canvas = Image.new("RGB", (CELL[0] * min(COLUMNS, len(pictures)), CELL[1] * rows), (0, 0, 0))
    font = ImageFont.load_default(44)
    for index, (n, (_, relative, _)) in enumerate(sorted(pictures.items())):
        image = drawing.open_photo(_file(relative), max(CELL) * 2)
        image.thumbnail(CELL)
        x, y = (index % COLUMNS) * CELL[0], (index // COLUMNS) * CELL[1]
        canvas.paste(image, (x + (CELL[0] - image.width) // 2, y + (CELL[1] - image.height) // 2))
        ImageDraw.Draw(canvas).text((x + 10, y + 6), str(n), font=font, fill=(255, 255, 255), stroke_width=4, stroke_fill=(0, 0, 0))
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=85)
    return out.getvalue()


NEAR = 2  # 이만큼 안에 있는 장면끼리만 견준다
ALIKE_COLOR, ALIKE_SPREAD = 9.0, 9.0  # Lab 평균 차이·퍼진 정도 차이가 이보다 작으면 색이 거의 같다


def alike(pictures: dict) -> list[tuple[int, int]]:
    """가까이 있는 장면 가운데 색이 거의 같은 짝(장면 번호). Claude에게 주는 귀띔이라 물건이 같은지는 보지 않는다."""
    looks = {}
    for n, (_, relative, _) in sorted(pictures.items()):
        small = drawing.open_photo(_file(relative), 256).convert("RGB").resize((6, 10), Image.Resampling.BOX)
        tiles = cv2.cvtColor(np.asarray(small, dtype=np.float32) / 255, cv2.COLOR_RGB2LAB).reshape(-1, 3)
        looks[n] = (tiles.mean(axis=0), float(tiles[:, 0].std()))
    return [(a, b) for a in looks for b in looks if 0 < b - a <= NEAR
            and float(np.linalg.norm(looks[a][0] - looks[b][0])) < ALIKE_COLOR and abs(looks[a][1] - looks[b][1]) < ALIKE_SPREAD]


def run(data: CheckJob, draw, ask=None) -> CheckResult:
    """한 차례를 한다. draw(AssetJob, 고칠 점) → ImageResult. 여기서는 절대 던지지 않는다."""
    log = {"job_id": f"shortform-{data.shortform_id}", "stage": "shortform_picture_check"}
    try:
        if data.kind == "sheet":
            found = critic.whole(sheet_of(data.pictures), {n: item[2] for n, item in data.pictures.items()}, ask, alike(data.pictures), data.fixed)
            logger.info(f"shortform picture sheet checked: {[item['n'] for item in found['weak']]} weak, "
                        f"{[(item['n'], item['others']) for item in found['similar']]} similar", extra=log)
            return CheckResult(weak=found["weak"], similar=found["similar"])
        item = critic.Picture(data.scene_no, data.text, writer.plan_image_bytes(_file(data.path)), [(n, _small(_file(p))) for n, p in data.before],
                              data.hero, data.draw.reveal, data.draw.card, examples.picture_block(data.topic, data.owner_id))
        verdict = {"ok": False, "problems": [data.why] if data.why else [], "fix": data.fix} if data.kind == REDO else critic.look(item, ask)
    except Exception as exc:
        logger.warning(f"shortform picture check skipped (scene {data.scene_no or 'all'}): {exc}", extra=log)
        return CheckResult(SKIPPED, failed=not isinstance(exc, (OSError, *drawing.PHOTO_ERRORS)))
    if verdict["ok"]:
        return CheckResult()
    if data.refused:
        logger.info(f"shortform scene {data.scene_no} not redrawn: {data.refused}", extra=log)
        return CheckResult(problems=verdict["problems"])
    try:
        redraw = draw(data.draw, verdict["fix"])
    except Exception as exc:  # 로그인·한도여도 처음 그림이 있으니 간다(다음에 그릴 그림이 있으면 그 걸음이 멈춰 알린다)
        logger.warning(f"shortform scene {data.scene_no} redraw failed, keeping the first picture: {exc}", extra=log)
        return CheckResult(problems=verdict["problems"])
    try:
        picked = critic.choose(item, _bytes(redraw.data), verdict["problems"], ask)
    except claude_code.ClaudeError as exc:
        logger.warning(f"shortform scene {data.scene_no} pictures not compared: {exc}", extra=log)
        return CheckResult(problems=verdict["problems"], redraw=redraw, failed=True)  # 견주지 못하면 본 적 있는 처음 그림으로
    except Exception as exc:
        logger.warning(f"shortform scene {data.scene_no} pictures not compared: {exc}", extra=log)
        return CheckResult(problems=verdict["problems"], redraw=redraw)
    logger.info(f"shortform scene {data.scene_no} redrawn once, using picture {picked['better']}", extra=log)
    return CheckResult(problems=picked["problems"], redraw=redraw, use_new=picked["better"] == 2)


# ---------- 저장 ----------

def save(session: Session, sf: models.Shortform, data: CheckJob, result: CheckResult) -> bool:
    """결과를 붙인다. 고쳐 그린 그림을 쓰게 됐으면 True."""
    state = _state(sf)
    fails = int(state.get("fails") or 0) + 1 if result.failed else 0
    sf.options = {**(sf.options or {}), STATE_KEY: {"fails": fails, "failed_at": round(time.time()) if result.failed else 0}}
    live = jobs.live_assets(sf)
    if data.kind == "sheet":
        weak = {item["n"]: item for item in result.weak}
        similar = {item["n"]: item for item in result.similar}
        for n, asset in live.items():
            seen = data.pictures.get(n)
            if seen is None or seen[0] != asset.id or not check_of(sf, asset.id):
                continue
            again = weak.get(n)
            if again is None and n in similar and not redraws.untouchable(sf, n) and not redraws.used(sf, n) and redraws.left(sf, redraws.SIMILAR):
                near = similar[n]
                again = {"fix": near["fix"], "why": f"장면 {', '.join(map(str, near['others']))}와 비슷해 되풀이로 보임: {near['why']}"}
                redraws.count(sf, redraws.SIMILAR, n)
                _put(sf, asset.id, similar=True)
            _put(sf, asset.id, sheet=True, **({"state": REDO, "fix": again["fix"], "why": again["why"]} if again else {}))
        return False
    asset = live.get(data.scene_no)
    if asset is None or asset.id != data.asset_id or asset.status != models.SF_ASSET_DONE or _picture_of(sf, asset) != data.path:
        return False  # 그사이 사람이 바꿨다
    before = check_of(sf, asset.id)
    redrawn = int(before.get("redrawn") or 0) + (result.redraw is not None)
    if result.redraw is not None:
        asset.cost_usd = round((asset.cost_usd or 0.0) + result.redraw.cost_usd, 6)
    if result.use_new:
        _use(session, sf, asset, data, result.redraw)
    jobs.put_asset_meta(sf, asset.id, warnings=[WARNING + problem for problem in result.problems])
    _put(sf, asset.id, state=result.state, redrawn=redrawn, changed=bool(before.get("changed") or result.use_new), fix="", why="",
         sheet=bool(before.get("sheet") or data.kind == REDO), similar=False)
    return result.use_new


def _use(session: Session, sf: models.Shortform, asset: models.ShortformAsset, data: CheckJob, made: providers.ImageResult) -> None:
    """고쳐 그린 그림을 그 장면의 그림으로. 예전 파일은 커밋한 뒤 지운다."""
    spent = asset.cost_usd
    if asset.kind == models.SF_ASSET_CARD:
        used = _file(data.path).with_name(f"scene-{asset.scene_no}-{asset.id}-bg-again.{made.ext}").exists()  # 두 번째부터는 앞의 것을 덮지 않게
        jobs.AssetsStep._save_card(session, sf, asset, made, tag=f"-again-{jobs.new_stamp()}" if used else "-again")
        jobs.files_after_commit(session, stale=kept.unused(sf, [data.path]))
    else:
        path = jobs.shortform_dir(sf.id) / f"scene-{asset.scene_no}-{asset.id}-{jobs.new_stamp()}.{made.ext}"
        path.write_bytes(made.data)
        asset.path = jobs._relative(path)
        jobs.files_after_commit(session, stale=kept.unused(sf, [data.path]), fresh=[asset.path])
        asset.provider, asset.model = made.provider, made.model
        if data.draw.reveal:  # 뒤 그림은 앞 그림을 고쳐 만든다: 이미 만들었으면 새 앞 그림으로 다시
            after = jobs.live_afters(sf).get(asset.scene_no)
            if after is not None and after.status != models.SF_ASSET_QUEUED:
                jobs.files_after_commit(session, stale=kept.unused(sf, jobs.drop_after(sf, asset.scene_no)))
            jobs.plan_afters(session, sf)
    asset.cost_usd = spent
    look.drew(sf, _picture_of(sf, asset), data.draw.look, bool(data.draw.style))
