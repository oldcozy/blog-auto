"""숏폼 워커 걸음(설계 3-6). app/worker.py의 process_shortform()이 줄 맨 끝에서 부른다.

한 번에 한 걸음만 한다(주제 후보 한 번, 조사 한 번, 대본 한 번, 검증 한 번, 그림 한 장, 목소리 한 번, 영상 한 편). 걸음 사이에
블로그 초안이 끼어들 수 있다. 걸음마다 Step이 prepare(세션 안에서 입력 읽기) → call(세션 없이 AI·제공자 호출) →
save/fail(잠근 행에 쓰기)을 채우고, 순서·로그인/한도 오류 쉬기·결과 버리기는 worker._run_ai_job이 맡는다.

- 실패하면 바로 앞의 사람 단계로 돌아가고 error에 까닭을 적는다(states.FAIL_BACK). 그림 한 장 실패는 그 장만 failed로 두고 계속.
- 돈이 들 수 있는 걸음(AI 그림·AI 음성)은 승인 ②(script_approved_at)가 없으면 부르지 않는다. 상태 규칙(states.move)과
  여기 prepare에서 두 번 막는다. 호출 전에 월 상한(budget.spend_reason)을 본다.
- 아직 없는 걸음: 목소리 파일 처리·자막 시간 맞추기(이슈 #4), 영상 만들기(이슈 #5, render_video).
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import models
from app.ai import shortform as writer
from app.ai.base import AIError
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import budget, factcheck, limits, providers, sources, states, voice
from app.timeutil import now as _now

logger = logging.getLogger("worker")
SHORTFORMS_DIR = "shortforms"  # 업로드 폴더 아래 shortforms/<id>/


class StepRefused(AIError):
    """걸음을 시작하지 않음(승인 없음·상한·파일 없음 등). 사람이 읽는 말."""


def shortform_dir(shortform_id: int) -> Path:
    return Path(get_settings().upload_dir) / SHORTFORMS_DIR / str(shortform_id)


def _relative(path: Path) -> str:
    return path.relative_to(Path(get_settings().upload_dir)).as_posix()


def _log(shortform_id: int, stage: str) -> dict:
    return {"job_id": f"shortform-{shortform_id}", "stage": stage}


# ---------- 장면 그림 ----------

def live_assets(sf: models.Shortform) -> dict[int, models.ShortformAsset]:
    """장면 번호 → 살아 있는(버리지 않은) 마지막 그림."""
    found: dict[int, models.ShortformAsset] = {}
    for asset in sf.assets:
        if asset.status != models.SF_ASSET_REJECTED:
            found[asset.scene_no] = asset
    return found


def scene_numbers(sf: models.Shortform) -> list[int]:
    return [int(scene.get("n") or index) for index, scene in enumerate(sf.scenes or [], start=1)]


def asset_ready(asset: models.ShortformAsset) -> bool:
    """영상에 쓸 수 있는지: 다 됐고, 영상 조각이면 길이(seconds)가 있다."""
    if asset.status != models.SF_ASSET_DONE:
        return False
    return asset.kind not in models.SF_ASSET_VIDEO_KINDS or asset.seconds > 0


def missing_pictures(sf: models.Shortform) -> list[int]:
    """그림·영상 조각이 준비되지 않은 장면 번호(아직 안 올렸거나, 만들기 실패·대기, 길이 모르는 영상 조각)."""
    live = live_assets(sf)
    return [n for n in scene_numbers(sf) if n not in live or not asset_ready(live[n])]


def wanted_gen_images(sf: models.Shortform) -> list[int]:
    """승인 ② 뒤 AI 그림으로 만들 장면 번호(아직 살아 있는 그림이 없는 gen_image 장면)."""
    live = live_assets(sf)
    return [int(scene.get("n") or index) for index, scene in enumerate(sf.scenes or [], start=1)
            if (scene.get("visual") or {}).get("kind") == models.SF_ASSET_GEN_IMAGE
            and int(scene.get("n") or index) not in live]


def plan_assets(session: Session, sf: models.Shortform) -> None:
    """장면마다 그림 줄을 만든다(이미 있으면 그대로). 글자 카드는 바로 done이고 그 자리에서 그린다(실패하면 path가 비고
    영상 만들 때 다시 그릴 수 있다, app/shortform/assets.py card_file), AI 그림은 queued, 사용자가 올리는 것(영상 조각
    upload_video·그림 upload)은 올릴 때 줄이 생긴다(app/shortform/assets.py)."""
    from app.shortform import assets  # assets가 이 파일을 부른다(순환 피하기)

    live = live_assets(sf)
    new_cards: list[models.ShortformAsset] = []
    for index, scene in enumerate(sf.scenes or [], start=1):
        n = int(scene.get("n") or index)
        if n in live:
            continue
        visual = scene.get("visual") or {}
        kind = visual.get("kind") or models.SF_ASSET_CARD
        if kind in models.SF_ASSET_USER_KINDS:
            continue
        if kind == models.SF_ASSET_CARD:
            card = models.ShortformAsset(scene_no=n, kind=kind, status=models.SF_ASSET_DONE, provider="sseobom")
            sf.assets.append(card)
            new_cards.append(card)
        elif kind == models.SF_ASSET_GEN_IMAGE:
            sf.assets.append(models.ShortformAsset(scene_no=n, kind=kind, status=models.SF_ASSET_QUEUED,
                                                   prompt=str(visual.get("prompt") or "")[:4000], ai_generated=True))
    session.flush()
    for card in new_cards:
        assets.card_file(sf, card)


def _next_queued_asset(sf: models.Shortform) -> models.ShortformAsset | None:
    queued = [a for a in sf.assets if a.status == models.SF_ASSET_QUEUED]
    return min(queued, key=lambda a: a.id) if queued else None


# ---------- 상태 ----------

def fall_back(sf: models.Shortform, running: str) -> None:
    """실패: 바로 앞의 사람 단계로. 그 단계의 승인이 모자라면 더 앞의 사람 단계로."""
    for target in (states.FAIL_BACK.get(running, models.SF_TOPIC_WAIT), models.SF_SCRIPT_REVIEW, models.SF_TOPIC_WAIT):
        if states.can_move(sf.status, target) and not states.gate_reason(sf, target):
            states.move(sf, target)
            return
    sf.status = models.SF_TOPIC_WAIT  # 여기까지 오지 않는다(topic_wait은 언제나 갈 수 있다)


def claim_next() -> tuple[int, str] | None:
    """가장 오래된 대기 숏폼을 '하는 중'으로 바꾸고 (id, 새 상태)를 돌려준다. 없으면 None.

    승인이 모자란 채 대기에 있으면(손으로 DB를 고친 경우 등) 하지 않고 사람 단계로 돌려놓는다."""
    while True:
        with SessionLocal() as session:
            sf = session.scalars(
                select(models.Shortform)
                .where(models.Shortform.status.in_(list(states.QUEUED)))
                .order_by(models.Shortform.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if sf is None:
                return None
            running = states.QUEUED_TO_WORKING[sf.status]
            reason = states.gate_reason(sf, running)
            if reason:
                logger.warning("shortform queued without approval, sent back", extra=_log(sf.id, "shortform"))
                sf.error = reason
                fall_back(sf, running)
                session.commit()
                continue
            states.move(sf, running)
            session.commit()
            return sf.id, running


def recover(session: Session) -> None:
    """워커가 하다가 죽은 것을 대기로 되돌린다(app/worker.py recover_interrupted가 부른다)."""
    for working, queued in states.WORKING_TO_QUEUED.items():
        result = session.execute(update(models.Shortform).where(models.Shortform.status == working).values(status=queued))
        if result.rowcount:
            logger.info("requeued %d interrupted shortform(s) %s", result.rowcount, working)
    result = session.execute(update(models.ShortformAsset).where(models.ShortformAsset.status == models.SF_ASSET_WORKING)
                             .values(status=models.SF_ASSET_QUEUED))
    if result.rowcount:
        logger.info("requeued %d interrupted shortform asset(s)", result.rowcount)


# ---------- 걸음 ----------

class Step:
    name = ""
    what = ""  # 실패 문구 "<what>하지 못했어요"

    def prepare(self, session: Session, sf: models.Shortform):
        raise NotImplementedError

    def call(self, data):
        raise NotImplementedError

    def save(self, session: Session, sf: models.Shortform, data, result) -> None:
        raise NotImplementedError

    def fail(self, session: Session, sf: models.Shortform, data, failure: Exception, message: str) -> None:
        sf.error = f"{self.what} 못 했어요. {message}"
        fall_back(sf, sf.status)

    def requeue(self, session: Session, sf: models.Shortform, data, failure: Exception) -> None:
        """로그인·한도 오류: 이 편 탓이 아니므로 대기로 되돌린다."""
        states.move(sf, states.WORKING_TO_QUEUED[sf.status])
        sf.error = str(failure)

    def done(self, sf: models.Shortform, new: str) -> None:
        states.move(sf, new)
        sf.error = ""


class TopicStep(Step):
    name, what = "topic", "주제 후보를 만들지"

    def prepare(self, session, sf):
        avoid = [str(c.get("title", "")) for c in (sf.candidates or []) if isinstance(c, dict)]
        # AI 후보는 관심 분야 목록 안에서(options["interests"], 없으면 처음 목록. 12-21 사용자 결정)
        return {"seed": sf.seed, "avoid": avoid, "interests": writer.interests_of(sf.options)}

    def call(self, data):
        return writer.suggest_topics(data["seed"], data["avoid"], limits.CANDIDATES, data["interests"])

    def save(self, session, sf, data, result):
        sf.candidates = list(result)[: limits.CANDIDATES]
        self.done(sf, models.SF_TOPIC_WAIT)


class ResearchStep(Step):
    name, what = "research", "조사를"

    def prepare(self, session, sf):
        return {"topic": sf.topic, "title": sf.title, "angle": sf.angle}

    def call(self, data):
        return writer.research(data["topic"], data["title"], data["angle"])

    def save(self, session, sf, data, result):
        sf.research = result
        self.done(sf, models.SF_SCRIPT_QUEUED)


def tidy_scenes(raw: list) -> list[dict]:
    """대본 단계 답을 장면 꼴로(번호 다시 매김, 그림 종류 확인, 상한). 넘침 나누기·합치기·다시 묻기는
    writer.write_script(fit_scenes, 클립 #61 방식)가 먼저 해서 여기서 넘치는 일은 없어야 한다."""
    if not raw:
        raise AIError("대본에 장면이 없어요.")
    if len(raw) > limits.SCENES_MAX:
        raise AIError(f"장면이 {len(raw)}개로 너무 많아요(최대 {limits.SCENES_MAX}개).")
    scenes = []
    for n, scene in enumerate(raw, start=1):
        visual = dict(scene.get("visual") or {})
        if visual.get("kind") not in models.SF_ASSET_KINDS:
            visual["kind"] = models.SF_ASSET_CARD
        scenes.append({**scene, "n": n, "visual": visual})
    return scenes


class ScriptStep(Step):
    name, what = "script", "대본을 쓰지"

    def prepare(self, session, sf):
        # 대본 모델에는 사실 목록만 준다(웹 근거 구절·주소는 writer.fact_lines가 빼고 넘긴다)
        return {"topic": sf.topic, "title": sf.title, "angle": sf.angle, "research": sf.research or {},
                "options": dict(sf.options or {}), "image_on": not providers.image_off_reason(),
                "target_seconds": sf.target_seconds or limits.TARGET_SECONDS}

    def call(self, data):
        raw = writer.write_script(data["topic"], data["title"], data["research"], limits.SCENES_TARGET, limits.SCENES_MAX,
                                  options=data["options"], image_on=data["image_on"], angle=data["angle"],
                                  target_seconds=min(data["target_seconds"], int(limits.TOTAL_MAX)))
        return tidy_scenes(raw)

    def save(self, session, sf, data, result):
        sf.scenes = result
        self.done(sf, models.SF_CHECK_QUEUED)


class CheckStep(Step):
    """검증 한 걸음(설계 6-1): 출처 주소 열어 보기(sources) → 다른 모델 판정(writer.check) → 코드 대조·색(factcheck.apply)."""

    name, what = "check", "검증을"

    def prepare(self, session, sf):
        return {"research": sf.research or {}, "scenes": sf.scenes or [], "topic": sf.topic, "title": sf.title,
                "fixed": writer.fixed_phrases(sf.options)}

    def call(self, data):
        opened = sources.open_sources(data["research"], sources.fetcher_for(data["research"]))
        verdicts = writer.check(opened, data["scenes"])
        return factcheck.apply(opened, data["scenes"], verdicts, data["topic"], data["title"],
                               keep_confirmed=False, fixed=data["fixed"])

    def save(self, session, sf, data, result):
        sf.research, sf.scenes = result  # 장면에는 코드가 이어 준 사실 번호가 더해질 수 있다
        self.done(sf, models.SF_SCRIPT_REVIEW)


@dataclass
class AssetJob:
    asset_id: int
    scene_no: int
    prompt: str
    refused: str  # 비어 있지 않으면 부르지 않는다(제공자 꺼짐·월 상한)


class AssetsStep(Step):
    """그림 한 장. 남은 대기 그림이 있으면 assets_queued로 돌아가 다음 차례에 또 한 장."""

    name, what = "assets", "그림을 만들지"

    def prepare(self, session, sf):
        if sf.script_approved_at is None:  # 상태 규칙이 먼저 막지만 돈이 드는 걸음이라 한 번 더
            raise StepRefused("대본·사실 승인 전에는 그림을 만들지 않아요.")
        plan_assets(session, sf)
        asset = _next_queued_asset(sf)
        if asset is None:
            session.commit()
            return None
        asset.status = models.SF_ASSET_WORKING
        refused = providers.image_off_reason() or budget.spend_reason(session, providers.image_estimate_usd())
        session.commit()
        return AssetJob(asset.id, asset.scene_no, asset.prompt, refused)

    def call(self, data: AssetJob | None):
        if data is None:
            return None
        if data.refused:
            raise StepRefused(data.refused)
        return providers.make_image(data.prompt)

    def _after(self, sf: models.Shortform) -> None:
        self.done(sf, models.SF_ASSETS_QUEUED if _next_queued_asset(sf) else models.SF_VOICE_WAIT)

    def save(self, session, sf, data: AssetJob | None, result: providers.ImageResult | None):
        if data is not None:
            asset = session.get(models.ShortformAsset, data.asset_id)
            if asset is not None and asset.status == models.SF_ASSET_WORKING:
                folder = shortform_dir(sf.id)
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"scene-{asset.scene_no}-{asset.id}.{result.ext}"
                path.write_bytes(result.data)
                asset.path = _relative(path)
                asset.status = models.SF_ASSET_DONE
                asset.error = ""
                asset.provider, asset.model, asset.cost_usd = result.provider, result.model, result.cost_usd
                asset.ai_generated = True
            # 사람이 그사이 그림을 바꿨어도 이미 쓴 돈은 적는다
            budget.record(session, owner_id=sf.owner_id, ref_id=sf.id, provider=result.provider, model=result.model,
                          unit=result.unit, quantity=result.quantity, cost_usd=result.cost_usd)
            sf.cost_usd = round((sf.cost_usd or 0.0) + result.cost_usd, 6)
        self._after(sf)

    def fail(self, session, sf, data: AssetJob | None, failure, message):
        if data is None:  # 그림을 고르기 전에 막힘(승인 없음 등)
            super().fail(session, sf, data, failure, message)
            return
        asset = session.get(models.ShortformAsset, data.asset_id)
        if asset is not None and asset.status == models.SF_ASSET_WORKING:
            asset.status = models.SF_ASSET_FAILED
            asset.error = message
        self._after(sf)

    def requeue(self, session, sf, data, failure):
        if data is not None:
            asset = session.get(models.ShortformAsset, data.asset_id)
            if asset is not None and asset.status == models.SF_ASSET_WORKING:
                asset.status = models.SF_ASSET_QUEUED
        super().requeue(session, sf, data, failure)


VOICE_AI = "ai"
VOICE_UPLOAD = "upload"
VOICE_NONE = "none"  # 목소리 없이(자막만, 장면 길이는 글자 수 기준)
VOICE_MODES = (VOICE_UPLOAD, VOICE_AI, VOICE_NONE)


def voice_mode(sf: models.Shortform) -> str:
    mode = ((sf.options or {}).get("voice") or {}).get("mode")
    return mode if mode in VOICE_MODES else VOICE_UPLOAD


def narration(sf: models.Shortform) -> str:
    return " ".join(str(scene.get("text") or "").replace("==", "").replace(" / ", " ") for scene in sf.scenes or [])


def voice_options(sf: models.Shortform) -> dict:
    """options["voice"] 사본: mode, 올린 원본 source(처리 대기)·name, 맞춘 결과 matched·approx·note·warning, warned(경고를 본 목소리)."""
    return dict((sf.options or {}).get("voice") or {})


def pending_voice(sf: models.Shortform) -> str:
    """올렸지만 아직 처리하지 않은 목소리 원본(업로드 폴더 기준). 없으면 빈 값."""
    return str(voice_options(sf).get("source") or "")


def _set_voice_options(sf: models.Shortform, values: dict) -> None:
    sf.options = {**(sf.options or {}), "voice": values}


@dataclass
class VoiceJob:
    mode: str
    text: str
    refused: str
    source: str = ""  # 처리할 올린 원본(업로드 폴더 기준). 비면 이미 처리한 voice_path를 다시 맞추기만
    output: str = ""  # 뽑은 소리를 둘 곳(업로드 폴더 기준)


@dataclass
class VoiceFile:
    """올린 목소리를 처리한 결과(소리 파일과 인식 낱말). 시간 맞추기는 save에서 지금 장면으로 한다."""
    path: str
    seconds: float
    words: list | None
    note: str


class VoiceStep(Step):
    """목소리 한 번 + 자막 시간 맞추기. upload: 올린 원본이 있으면 소리 뽑기·인식(app/shortform/voice.py), 이미 처리했으면 맞추기만.
    ai: providers.make_voice(꺼져 있으면 까닭). none: 목소리 없이 장면 길이를 글자 수로. 끝나면 장면 길이(scenes[].seconds)를 적고
    render_queued. 녹음이 대본과 많이 다르면 한 번 voice_wait로 돌아가 경고한다(다시 누르면 그대로 만든다)."""

    name, what = "voice", "목소리를 준비하지"

    def prepare(self, session, sf):
        if sf.script_approved_at is None:
            raise StepRefused("대본·사실 승인 전에는 목소리를 만들지 않아요.")
        mode = voice_mode(sf)
        text = narration(sf)
        source = pending_voice(sf)
        if mode == VOICE_AI:
            refused = providers.tts_off_reason() or budget.spend_reason(session, providers.tts_estimate_usd(text))
            return VoiceJob(mode, text, refused)
        if mode == VOICE_NONE:
            refused = "목소리 없이 만들려면 올린 목소리를 먼저 빼 주세요." if (sf.voice_path or source) else ""
            return VoiceJob(mode, text, refused)
        if source:
            missing = not (Path(get_settings().upload_dir) / source).is_file()
            return VoiceJob(mode, text, "올린 목소리 파일이 없어요. 다시 올려 주세요." if missing else "",
                            source, voice.output_for(source))
        return VoiceJob(mode, text, "" if sf.voice_path else "목소리 파일을 먼저 올려 주세요.")

    def call(self, data: VoiceJob):
        if data.refused:
            raise StepRefused(data.refused)
        if data.mode == VOICE_AI:
            return providers.make_voice(data.text)
        if not data.source:
            return None  # 목소리 없음, 또는 이미 처리한 목소리(맞추기만)
        root = Path(get_settings().upload_dir)
        try:
            result = voice.process(root / data.source, root / data.output)
        except voice.VoiceError as exc:
            raise AIError(str(exc)) from exc
        return VoiceFile(data.output, result.seconds, result.words, result.note)

    def save(self, session, sf, data: VoiceJob, result):
        root = Path(get_settings().upload_dir)
        options = voice_options(sf)
        for key in ("matched", "approx", "note", "warning"):
            options.pop(key, None)
        options["mode"] = data.mode
        if data.mode == VOICE_NONE:
            sf.scenes = voice.with_seconds(sf.scenes, voice.paced_seconds(sf.scenes))
            _set_voice_options(sf, options)
            self.done(sf, models.SF_RENDER_QUEUED)
            return
        # 지울 파일은 시간 맞추기까지 끝난 뒤에 지운다(중간에 터져 되돌려도 예전 목소리 파일이 남아 있게)
        stale = []
        if isinstance(result, providers.VoiceResult):
            folder = shortform_dir(sf.id)
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"voice-{int(_now().timestamp())}.{result.ext}"
            path.write_bytes(result.data)
            stale += [sf.voice_path, pending_voice(sf)]  # AI 음성으로 바꾸면 올린 목소리(처리한 것·대기 원본)는 지운다
            options.pop("source", None)
            options.pop("name", None)
            sf.voice_path = _relative(path)
            sf.voice_seconds = result.seconds
            sf.voice_words = None  # AI 음성은 대본 그대로라 글자 비율로 나눈다(인식은 2단계)
            options["heard_note"] = ""
            budget.record(session, owner_id=sf.owner_id, ref_id=sf.id, provider=result.provider, model=result.model,
                          unit=result.unit, quantity=result.quantity, cost_usd=result.cost_usd)
            sf.cost_usd = round((sf.cost_usd or 0.0) + result.cost_usd, 6)
        elif isinstance(result, VoiceFile):
            stale += [sf.voice_path, data.source]  # 예전 소리와 올린 원본(소리만 남김)
            sf.voice_path, sf.voice_seconds, sf.voice_words = result.path, result.seconds, result.words
            options.pop("source", None)
            options.pop("warned", None)
            options["heard_note"] = result.note  # 처리 때 알림(인식기 없음 등). 다시 맞출 때도 그대로 보인다
        fit = voice.timing(sf.scenes, sf.voice_words, sf.voice_seconds)
        sf.scenes = voice.with_seconds(sf.scenes, fit.seconds)
        warning = voice.mismatch(fit, sf.voice_words)
        notes = (str(options.get("heard_note") or ""), voice.length_note(sf.voice_seconds))
        options.update(matched=fit.matched, approx=fit.approx, note=" ".join(n for n in notes if n), warning=warning)
        if warning and options.get("warned") != sf.voice_path:
            options["warned"] = sf.voice_path  # 다시 [영상 만들기]를 누르면 이 목소리로 그대로 만든다
            _set_voice_options(sf, options)
            states.move(sf, models.SF_VOICE_WAIT)
            sf.error = warning
        else:
            _set_voice_options(sf, options)
            self.done(sf, models.SF_RENDER_QUEUED)
        for relative in stale:
            if relative and relative != sf.voice_path:
                (root / relative).unlink(missing_ok=True)

    def fail(self, session, sf, data: VoiceJob | None, failure, message):
        """올린 원본을 처리하지 못했으면 원본·뽑다 만 소리를 지우고 다시 올리게 한다(이전에 처리한 목소리는 그대로)."""
        if data is not None and data.source:
            root = Path(get_settings().upload_dir)
            (root / data.source).unlink(missing_ok=True)
            if data.output:
                (root / data.output).unlink(missing_ok=True)
            options = voice_options(sf)
            if options.get("source") == data.source:
                options.pop("source", None)
                options.pop("name", None)
                _set_voice_options(sf, options)
        super().fail(session, sf, data, failure, message)


@dataclass(frozen=True)
class Visual:
    """장면 하나에 붙은 그림 또는 영상 조각."""
    kind: str  # upload_video | upload | card | gen_image
    path: str  # 업로드 폴더 기준. 글자 카드는 비어 있을 수 있다(영상 만들 때 그림)
    seconds: float  # 영상 조각 길이(그림은 0)

    @property
    def is_video(self) -> bool:
        return self.kind in models.SF_ASSET_VIDEO_KINDS

    def plan(self, scene_seconds: float):
        """영상 조각을 실제 장면 길이에 맞추는 계획(assets.VideoPlan: 짧으면 마지막 프레임 멈춤, 길면 앞부분만). 그림이면 None."""
        if not self.is_video:
            return None
        from app.shortform import assets

        return assets.plan_video(self.seconds, scene_seconds)


@dataclass
class RenderJob:
    shortform_id: int
    scenes: list
    visuals: dict  # 장면 번호 → Visual
    voice_path: str
    voice_words: list | None
    plans: dict = field(default_factory=dict)  # 장면 번호 → assets.VideoPlan(영상 조각만, 대본의 장면 길이 기준)


def render_video(data: RenderJob) -> tuple[str, float]:
    """영상 만들기 자리(이슈 #5): 숏폼 장면 → clips.render.SceneInput(영상 조각은 video=True·duration=seconds, 그림은 photo)
    → clips.render.render()(영상 장면은 기존 video_chain), 새 스타일 explain. (업로드 폴더 기준 영상 경로, 길이 초)를 돌려준다.
    실제 일은 app/shortform/render.py(render_job)."""
    from app.shortform import render as shortform_render

    return shortform_render.render_job(data)


class RenderStep(Step):
    name, what = "render", "영상을 만들지"

    def prepare(self, session, sf):
        missing = missing_pictures(sf)
        if missing:
            raise StepRefused(f"그림·영상이 없는 장면이 있어요: {', '.join(map(str, missing))}")
        from app.shortform import assets

        live = live_assets(sf)
        for asset in live.values():  # 승인 ② 때 그리지 못한 글자 카드는 여기서 한 번 더
            if asset.kind == models.SF_ASSET_CARD and not asset.path:
                assets.card_file(sf, asset)
        blank = sorted(n for n, asset in live.items() if asset.kind == models.SF_ASSET_CARD and not asset.path)
        if blank:
            session.commit()
            raise StepRefused(f"글자 카드를 그리지 못했어요: {', '.join(map(str, blank))}번 장면. 서버 글꼴을 확인해 주세요")
        session.commit()  # 다시 그린 카드 path를 남긴다
        visuals = {n: Visual(asset.kind, asset.path, asset.seconds) for n, asset in live.items()}
        return RenderJob(sf.id, list(sf.scenes or []), visuals, sf.voice_path, sf.voice_words,
                         plans=assets.render_plans(sf))

    def call(self, data: RenderJob):
        return render_video(data)

    def save(self, session, sf, data, result):
        sf.video_path, sf.video_seconds = result
        self.done(sf, models.SF_FINAL_REVIEW)


STEPS: dict[str, Step] = {
    models.SF_TOPIC_WORKING: TopicStep(),
    models.SF_RESEARCHING: ResearchStep(),
    models.SF_SCRIPTING: ScriptStep(),
    models.SF_CHECKING: CheckStep(),
    models.SF_ASSETS_WORKING: AssetsStep(),
    models.SF_VOICE_WORKING: VoiceStep(),
    models.SF_RENDERING: RenderStep(),
}
