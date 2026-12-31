"""숏폼 장면 그림·영상 조각 올리기·바꾸기·빼기, 글자 카드, [지시문 복사], 영상 조각 길이 맞추기 계획(이슈 #75).

12-21 사용자 결정: 1단계 화면은 생성 영상 중심이다. 사용자가 Flow(Omni Flash)·Gemini 앱에서 장면마다 영상 조각·그림을
손으로 만들어 올리고, 모자란 장면은 써봄 글자 카드로 채운다. 바깥 그림·영상 API는 부르지 않는다.

- AI 그림(이슈 #90): [AI 그림 모두 만들기](빠진 장면만)·장면별 [다시 그리기]는 queue_ai로 대기 줄을 넣고 그림 대기로 보낸다.
  제공자는 app/shortform/providers.py(codex면 0원). 영상 확인에서 하면 승인 ③만 풀린다(다른 바꾸기와 같다).
  [AI 그림 전체 다시 그리기](이슈 #110)는 AI 그림 장면과 글자 카드 장면 모두(ai_redrawable, 카드는 이슈 #114). 예전 AI 그림이
  모두 버려지므로 기준 그림은 새로 그린 첫 장면 것이 된다(jobs.reference_image). 예전 편이면 샷 계획부터 채운다(mark_shot_fill).
- 그림 카드(이슈 #114): 글자 카드 장면도 Codex 그림을 배경으로 그린다(jobs.card_pictures_on). 카드 장면의 [다시 그리기]는
  카드 문구를 그대로 두고 배경 그림만 새로 그린다(카드 줄을 다시 대기열에). 카드 문구만 고치면(use_card) 배경 그림은 이어 쓴다.
- 장면 하나에 살아 있는 것은 하나(그림 upload, 영상 조각 upload_video, 글자 카드 card, AI 그림 gen_image). 바꾸면 예전 줄은
  rejected로 남기고(비용 기록과 짝), 사용자가 올린 파일·카드 파일은 지운다(AI 그림 파일은 둔다).
- 그림·영상을 바꿀 수 있는 때(EDIT_STATES): 승인 ② 뒤 사람 차례인 '그림·목소리 고르기', 그리고 영상 확인.
  영상 확인에서 바꾸면 '그림·목소리 고르기'로 돌아가 승인 ③만 풀리고 예전 영상·오류를 비운다(이슈 #75 [메인] 댓글).
  완성(approved)된 편은 바꿀 수 없다(409, 목소리 #80 _voice_editable과 같은 정책).
- 올릴 때 검사: 형식(그림 jpg/png/webp, 영상 mp4/mov/webm, 확장자 + 파일 머리), 크기(클립 업로드와 같은 값,
  app/clips/media.py PHOTO_MAX_MB·MEDIA_MAX_MB), 영상은 ffprobe로 길이·해상도(회전 반영)를 읽는다.
  세로가 아니거나 1080×1920보다 작으면 받기는 하되 경고(quality_warnings)를 남긴다.
- 경고·해상도는 표에 칸을 늘리지 않으려고 shortforms.options["asset_meta"][<그림 id>]에 둔다.
- 영상 조각이 장면과 길이가 다르면 속도를 바꿔 맞추고, 남는 것만 마지막 화면에서 멈추거나 끝을 자른다(plan_video, clip_fit.py). 렌더(이슈 #5)는
  jobs.RenderJob.plans와 Visual.plan(실제 장면 길이)을 쓴다. 실제로 돌리는 매듭은 clips/render.py retime_filter가 필터로 바꾼다.
"""

import json
import logging
import subprocess
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import BinaryIO

from PIL import Image

from app import images, models
from app.ai import shortform as writer
from app.clips import media as clip_media
from app.config import get_settings
from app.ai import shortform_picture as picture
from app.shortform import cards, clip_fit, depends, jobs, kept, limits, look, looked, states, thumbs
from app.timeutil import now as _now

logger = logging.getLogger("app")

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm"}
IMAGE_MAX_PX = clip_media.PHOTO_MAX_PX  # 긴 변 2560(9:16을 꽉 채우기에 넉넉하다)
TARGET_W, TARGET_H = 1080, 1920
VIDEO_MAX_SECONDS = clip_media.MAX_SECONDS  # 한 장면 조각으로 60초면 넉넉하다(Flow 조각은 8초 안팎)
PROBE_TIMEOUT = 60
META_KEY = jobs.ASSET_META_KEY  # "asset_meta"
STYLE_KEY = look.STYLE_KEY  # "visual_style"
STYLE_MAX = 500
CHUNK = clip_media.CHUNK
EDIT_STATES = (models.SF_VOICE_WAIT, models.SF_FINAL_REVIEW)

SMALL_WARNING = "해상도가 {w}×{h}로 1080×1920보다 작아 흐릴 수 있어요"
NOT_VERTICAL_WARNING = "세로(9:16) {what}이 아니에요({w}×{h}). 화면에 꽉 차지 않거나 잘릴 수 있어요"
# [지시문 복사]에 붙는 고정 문구(설계 6-5: 그림 속 글자는 만들지 않는다, 기준 그림으로 화풍을 잡는다)
FIXED_VIDEO = ("세로 9:16(1080×1920) 영상, 약 {seconds}초. 기준 그림과 같은 화풍·색감·등장 인물·물건 모양을 그대로 유지. "
               "화면에 글자·숫자·간판·로고·자막을 넣지 않음. " + picture.PEOPLE_COPY)
FIXED_IMAGE = ("세로 9:16(1080×1920) 그림. 기준 그림과 같은 화풍·색감·등장 인물·물건 모양을 그대로 유지. "
               "그림 안에 글자·숫자·간판·로고를 넣지 않음. " + picture.PEOPLE_COPY)


class AssetError(ValueError):
    """올린 파일·요청을 받을 수 없음. status는 HTTP 상태 코드, 메시지는 화면에 그대로 보인다."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------- 언제 바꿀 수 있나 ----------

def edit_refusal(sf: models.Shortform) -> str:
    """그림·영상을 바꿀 수 없는 까닭. 비면 바꿀 수 있다."""
    if sf.status in EDIT_STATES:
        return ""
    if sf.status == models.SF_CANCELLED:
        return "그만둔 숏폼은 바꿀 수 없어요"
    if sf.status == models.SF_APPROVED:
        return "완성된 숏폼은 그림·영상을 바꿀 수 없어요"
    if sf.status not in states.AFTER_SCRIPT:
        return "대본·사실을 승인한 뒤에 그림·영상을 올릴 수 있어요"
    return f"지금 상태({states.label(sf.status)})에서는 그림·영상을 바꿀 수 없어요. 끝나길 기다리거나 되돌린 뒤 바꿔 주세요"


def reopen(sf: models.Shortform) -> list[str]:
    """영상 확인에서 그림을 바꾸면 '그림·목소리 고르기'로(승인 ③만 풀린다). 만든 영상은 새 영상이 나올 때까지 예전 영상으로 두고, 지금
    모습을 남겨 [돌아가기 취소]할 수 있게 한다(depends.leave, #145). 커밋한 뒤 지울 파일은 없다(부르는 쪽이 목록에 이어 붙이게 빈 목록)."""
    jobs.without_shot_fill(sf)  # 이전 [전체 다시 그리기]의 남은 표시를 지운다(장면 하나만 다시 그릴 때 전체 샷 계획을 다시 묻지 않게)
    if sf.status == models.SF_VOICE_WAIT:
        return []
    try:
        depends.leave(sf, "picture")
    except states.StateError as exc:
        raise AssetError(str(exc), 409)
    sf.error = ""
    return []


def scene_of(sf: models.Shortform, n: int) -> dict:
    for index, scene in enumerate(sf.scenes or [], start=1):
        if int(scene.get("n") or index) == n:
            return scene
    raise AssetError(f"{n}번 장면이 없어요", 404)


# ---------- 파일 받기 ----------

@dataclass
class Saved:
    kind: str  # upload | upload_video
    path: Path  # 저장한 파일(절대)
    width: int
    height: int
    seconds: float  # 영상 길이(그림 0)
    extra: dict  # 영상 코덱·fps·HDR·소리 등(렌더 참고)


def kind_of(name: str) -> str:
    suffix = Path(name or "").suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return models.SF_ASSET_UPLOAD
    if suffix in VIDEO_EXTENSIONS:
        return models.SF_ASSET_UPLOAD_VIDEO
    raise AssetError("그림(jpg·png·webp)이나 영상 조각(mp4·mov·webm)만 올릴 수 있어요", 415)


def _looks_like_video(head: bytes, suffix: str) -> bool:
    if suffix == ".webm":
        return head[:4] == b"\x1a\x45\xdf\xa3"  # EBML 머리(webm·mkv)
    return clip_media.looks_like_video(head)


def _new_name(n: int, ext: str) -> str:
    return f"scene-{n}-{uuid.uuid4().hex[:10]}{ext}"


def save_upload(stream: BinaryIO, original_name: str, shortform_id: int, n: int) -> Saved:
    """올린 파일을 숏폼 폴더에 저장하고 검사한다. 받을 수 없으면 AssetError(저장한 것은 지운다)."""
    kind = kind_of(original_name)
    folder = jobs.shortform_dir(shortform_id)
    folder.mkdir(parents=True, exist_ok=True)
    if kind == models.SF_ASSET_UPLOAD:
        return _save_image(stream, folder, n)
    return _save_video(stream, Path(original_name).suffix.lower(), folder, n)


def _save_image(stream: BinaryIO, folder: Path, n: int) -> Saved:
    limit = clip_media.PHOTO_MAX_MB * 1024 * 1024
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise AssetError(f"그림은 {clip_media.PHOTO_MAX_MB}MB까지 올릴 수 있어요", 413)
    if not data:
        raise AssetError("빈 파일이에요")
    target = folder / _new_name(n, ".jpg")
    try:
        width, height = images.process_image(data, target, IMAGE_MAX_PX)  # 회전 바로잡기, 촬영 정보(GPS) 지우기
    except images.ImageTooLarge as exc:
        target.unlink(missing_ok=True)
        raise AssetError(str(exc), 400)
    except images.InvalidImage:
        target.unlink(missing_ok=True)
        raise AssetError("그림 파일을 열 수 없어요", 415)
    return Saved(models.SF_ASSET_UPLOAD, target, width, height, 0.0, {})


def _save_video(stream: BinaryIO, suffix: str, folder: Path, n: int) -> Saved:
    limit = clip_media.MEDIA_MAX_MB * 1024 * 1024
    target = folder / _new_name(n, suffix)
    part = target.with_name(target.name + ".part")
    size, head = 0, b""
    try:
        with part.open("wb") as out:
            while chunk := stream.read(CHUNK):
                if len(head) < 16:
                    head += chunk[: 16 - len(head)]
                size += len(chunk)
                if size > limit:
                    raise AssetError(f"영상 조각은 {clip_media.MEDIA_MAX_MB}MB까지 올릴 수 있어요", 413)
                out.write(chunk)
        if size == 0:
            raise AssetError("빈 파일이에요")
        if not _looks_like_video(head, suffix):
            raise AssetError("영상 파일이 아니에요(mp4·mov·webm)", 415)
        info = probe_video(part)
        part.rename(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    extra = {"codec": info["codec"], "fps": info["fps"], "has_audio": info["has_audio"], "transfer": info["transfer"]}
    return Saved(models.SF_ASSET_UPLOAD_VIDEO, target, info["width"], info["height"], info["seconds"], extra)


def probe_video(path: Path) -> dict:
    """ffprobe로 길이·해상도(회전 반영)를 읽는다. 바깥 주소를 따라가지 않게 file 프로토콜만 허락한다(뮤즈 513a07c와 같은 까닭)."""
    ffprobe = clip_media.ffprobe_bin()
    if ffprobe is None:
        raise AssetError("서버에 ffprobe가 없어 영상 조각을 읽을 수 없어요. 서버 이미지를 새로 만들어야 해요.", 503)
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "error", "-protocol_whitelist", "file", "-show_entries",
             "stream=codec_type,codec_name,width,height,avg_frame_rate,color_transfer:stream_side_data=rotation"
             ":stream_tags=rotate:format=duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=PROBE_TIMEOUT,
        )
        data = json.loads(proc.stdout or "{}") if proc.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        data = None
    if data is None:
        raise AssetError("영상 파일을 읽지 못했어요. Flow·휴대폰에서 받은 mp4·mov·webm인지 확인해 주세요.", 415)
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video" and s.get("width")), None)
    if video is None:
        raise AssetError("영상이 들어 있지 않은 파일이에요", 415)
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    rotation = 0
    try:
        for side in video.get("side_data_list") or []:
            if "rotation" in side:
                rotation = int(float(side["rotation"]))
        rotation = rotation or int(float((video.get("tags") or {}).get("rotate") or 0))
    except (TypeError, ValueError):
        rotation = 0
    if abs(rotation) % 180 == 90:
        width, height = height, width
    try:
        seconds = round(float((data.get("format") or {}).get("duration") or 0), 3)
    except (TypeError, ValueError):
        seconds = 0.0
    if seconds <= 0:
        raise AssetError("영상 길이를 읽지 못했어요. 다른 형식(mp4)으로 다시 받아 올려 주세요.", 415)
    if seconds > VIDEO_MAX_SECONDS:
        raise AssetError(f"영상 조각은 {int(VIDEO_MAX_SECONDS)}초까지예요({seconds:.1f}초). 장면에 쓸 부분만 잘라 올려 주세요.", 413)
    return {
        "seconds": seconds, "width": width, "height": height, "codec": str(video.get("codec_name") or ""),
        "fps": clip_media._rate(video.get("avg_frame_rate")), "transfer": str(video.get("color_transfer") or ""),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def quality_warnings(kind: str, width: int, height: int) -> list[str]:
    """세로가 아니거나 1080×1920보다 작으면 경고(받기는 한다)."""
    what = "영상" if kind in models.SF_ASSET_VIDEO_KINDS else "그림"
    warnings = []
    if width >= height:
        warnings.append(NOT_VERTICAL_WARNING.format(what=what, w=width, h=height))
    if min(width, height) < TARGET_W or max(width, height) < TARGET_H:
        warnings.append(SMALL_WARNING.format(w=width, h=height))
    return warnings


# ---------- 줄 바꾸기 ----------

def _absolute(relative: str) -> Path:
    return Path(get_settings().upload_dir) / relative


def drop_files(sf_id: int, relatives: list[str]) -> None:
    """버린 줄의 파일을 지운다(그 숏폼 폴더 바로 안에 있는 것만). 커밋한 뒤에 부른다."""
    folder = jobs.shortform_dir(sf_id).resolve()
    for relative in relatives:
        path = _absolute(relative)
        if path.resolve().parent == folder:
            path.unlink(missing_ok=True)
            thumbs.remove(path)


_set_meta = jobs.set_asset_meta


def meta_of(sf: models.Shortform, asset_id: int) -> dict:
    return dict(((sf.options or {}).get(META_KEY) or {}).get(str(asset_id)) or {})


def _redrawn(sf: models.Shortform, numbers: list[int]) -> None:
    from app.shortform import refit  # refit이 이 파일을 부른다(순환 피하기)

    refit.redrawn(sf, numbers)


def reject_live(sf: models.Shortform, n: int) -> list[str]:
    """그 장면의 살아 있는 줄을 버린다. 사용자가 올린 것·카드는 path를 비우고 그 파일(업로드 폴더 기준)을 돌려준다
    (커밋 뒤에 drop_files로 지운다). AI 그림은 돈 든 결과라 파일·path를 둔다. 속이 드러난 뒤 그림은 앞 그림에 딸린 것이라 파일까지
    함께 버린다(이슈 #140). 이전 대본이나 [돌아가기 취소]가 쥐고 있는 것은 어느 것이든 줄만 버리고 파일·표시를 둔다(kept.holds, #145)."""
    files = jobs.drop_after(sf, n)
    for asset in sf.assets:
        if asset.scene_no == n and asset.status != models.SF_ASSET_REJECTED:
            asset.status = models.SF_ASSET_REJECTED
            if kept.holds(sf, asset.id):
                continue
            _set_meta(sf, asset.id, None)
            if asset.path and asset.kind != models.SF_ASSET_GEN_IMAGE:
                files.append(asset.path)
                asset.path = ""
    return files


def _touch(sf: models.Shortform) -> None:
    sf.updated_at = _now()  # 줄만 바꿔도 덮어쓰기 방지 시각이 바뀌게


def attach_upload(session, sf: models.Shortform, n: int, saved: Saved) -> tuple[models.ShortformAsset, list]:
    """올린 파일을 그 장면의 새 줄로. 예전 줄은 버린다. (새 줄, 지울 예전 줄)을 돌려준다(커밋은 부르는 쪽)."""
    scene = scene_of(sf, n)
    old = reopen(sf) + reject_live(sf, n)
    asset = models.ShortformAsset(
        scene_no=n, kind=saved.kind, status=models.SF_ASSET_DONE, provider="upload",
        prompt=str((scene.get("visual") or {}).get("prompt") or "")[:4000], path=jobs._relative(saved.path),
        seconds=saved.seconds, ai_generated=False,
    )
    sf.assets.append(asset)
    session.flush()
    _set_meta(sf, asset.id, {"width": saved.width, "height": saved.height,
                             "warnings": quality_warnings(saved.kind, saved.width, saved.height), **saved.extra})
    _redrawn(sf, [n])
    _touch(sf)
    return asset, old


def remove(sf: models.Shortform, n: int) -> list:
    """그 장면의 그림·영상을 뺀다(장면은 '그림 없음'이 되어 [영상 만들기] 전에 다시 채워야 한다)."""
    scene_of(sf, n)
    if n not in jobs.live_assets(sf):
        raise AssetError(f"{n}번 장면에는 뺄 그림·영상이 없어요", 409)
    old = reopen(sf) + reject_live(sf, n)
    _redrawn(sf, [n])
    _touch(sf)
    return old


def _movable(sf: models.Shortform, n: int) -> models.ShortformAsset | None:
    """장면 n에서 옮길 올린 것. 비었거나 AI가 만들다 실패한 장면이면 None. AI가 만든 것이 있으면 AssetError."""
    scene_of(sf, n)
    asset = jobs.live_assets(sf).get(n)
    if asset is None or asset.kind in models.SF_ASSET_USER_KINDS:
        return asset
    if asset.status == models.SF_ASSET_FAILED:
        return None
    raise AssetError(f"{n}번 장면에는 직접 올린 것이 아닌 그림이 있어요. 직접 올린 영상과 그림만 자리를 바꿀 수 있어요", 409)


def swap(session, sf: models.Shortform, a: int, b: int) -> list[str]:
    """두 장면에 올린 것을 서로 바꾼다(이슈 #216). 한쪽이 비었으면 그 장면으로 옮긴다. 이전 대본과 [돌아가기 취소]가 줄을 id로 쥐므로 번호를
    고치지 않고 새 줄로 옮긴다(cut._move_assets와 같다). 커밋한 뒤 지울 파일을 돌려준다(옮긴 파일은 지우지 않는다)."""
    if a == b:
        raise AssetError("서로 다른 두 장면을 골라 주세요", 409)
    moving = {b: _movable(sf, a), a: _movable(sf, b)}  # 갈 장면 → 옮길 줄
    if not any(moving.values()):
        raise AssetError(f"{a}번과 {b}번 장면에는 올린 것이 없어요", 409)
    old = reopen(sf)
    metas = {n: meta_of(sf, asset.id) for n, asset in moving.items() if asset}
    copies = {}
    for n, asset in moving.items():
        if asset is None:
            continue
        copies[n] = models.ShortformAsset(
            scene_no=n, kind=asset.kind, status=asset.status, provider=asset.provider, model=asset.model, error=asset.error, path=asset.path,
            prompt=str((scene_of(sf, n).get("visual") or {}).get("prompt") or "")[:4000], seconds=asset.seconds, ai_generated=asset.ai_generated,
            created_at=asset.created_at)
    old += reject_live(sf, a) + reject_live(sf, b)
    sf.assets.extend(copies.values())
    session.flush()
    for n, copy in copies.items():
        _set_meta(sf, copy.id, metas[n])
    _redrawn(sf, [a, b])
    _touch(sf)
    return kept.unused(sf, old)


def card_file(sf: models.Shortform, asset: models.ShortformAsset) -> None:
    """글자 카드 그림을 그려 asset.path에 둔다. 글꼴이 없는 등 실패하면 path를 비워 둔다(영상 만들기 걸음이
    jobs.RenderStep에서 한 번 더 그리고, 그래도 없으면 영상을 만들지 않는다)."""
    try:
        scene = scene_of(sf, asset.scene_no)
        text = cards.card_text(scene, sf.research, asset.prompt)
        folder = jobs.shortform_dir(sf.id)
        background = jobs.card_background(sf, asset)  # 그림 카드(이슈 #114): 배경 그림 위에. 없거나 못 열면 검은 바탕
        path = cards.save(text, folder / _new_name(asset.scene_no, ".png"), _absolute(background) if background else None)
        asset.path = jobs._relative(path)
    except Exception:  # 카드 그림 실패가 승인·워커를 막지 않게
        logger.warning("shortform card draw failed", exc_info=True,
                       extra={"job_id": f"shortform-{sf.id}", "stage": "shortform_card"})
        asset.path = ""


def backdrop_of(sf: models.Shortform, live: models.ShortformAsset | None) -> str:
    """글자 카드의 배경으로 이어 쓸 그림(업로드 폴더 기준): 다 된 그림 카드의 배경, 또는 다 된 AI 그림(이슈 #116, 새로 그리지 않는다).
    사용자가 올린 그림은 쓰지 않는다. 없으면 빈 값(검은 바탕 카드)."""
    if live is None or live.status != models.SF_ASSET_DONE:
        return ""
    if live.kind == models.SF_ASSET_GEN_IMAGE and live.ai_generated and live.path:
        return live.path
    return jobs.card_background(sf, live)


def use_card(session, sf: models.Shortform, n: int, main: str, sub: str) -> tuple[models.ShortformAsset, list]:
    """그 장면을 글자 카드로 바꾼다(큰 글자를 비우면 장면에서 고르고, 작은 글자만 적으면 그것은 쓴다). 카드는 바로 그린다.
    이미 그림 카드였으면 배경 그림을 이어 쓴다(이슈 #114: 문구만 고친다)."""
    scene_of(sf, n)
    live = jobs.live_assets(sf).get(n)
    background = backdrop_of(sf, live)
    old = reopen(sf) + reject_live(sf, n)
    prompt = cards.to_prompt(main, sub)
    asset = models.ShortformAsset(scene_no=n, kind=models.SF_ASSET_CARD, status=models.SF_ASSET_DONE, provider="sseobom",
                                  prompt=prompt)
    sf.assets.append(asset)
    session.flush()
    if background:
        jobs.set_card_background(sf, asset.id, background)
        asset.ai_generated = True  # 배경이 AI 그림(설명란 AI 표시)
    card_file(sf, asset)
    _redrawn(sf, [n])  # 카드 문구를 고쳤다
    _touch(sf)
    return asset, old


# ---------- AI 그림 만들기·다시 그리기(이슈 #90) ----------

def missing_for_ai(sf: models.Shortform) -> list[int]:
    """[AI 그림 모두 만들기]가 채울 장면: 그림·영상 조각이 준비되지 않은 장면 가운데 비었거나 AI 그림 만들기가 실패한 것.
    사용자가 올린 영상 조각·그림은 준비되지 않았어도(길이 모르는 영상 조각 등) 절대 버리지 않는다(PR #92 [메인] 검토).
    대기·하는 중인 줄도 건드리지 않는다. 그런 장면은 장면별 [다시 그리기]로만 바꾼다."""
    live = jobs.live_assets(sf)
    out = []
    for n in jobs.missing_pictures(sf):
        asset = live.get(n)
        if asset is None or (asset.kind in (models.SF_ASSET_GEN_IMAGE, models.SF_ASSET_DOLL) and asset.status == models.SF_ASSET_FAILED):
            out.append(n)
    return out


def ai_redrawable(sf: models.Shortform) -> list[int]:
    """[AI 그림 전체 다시 그리기](이슈 #110)가 새로 그릴 장면: 지금 붙은 것이 AI 그림 또는 글자 카드(다 됐거나 실패)인 장면 모두.
    카드는 배경 그림을 새로 그린다(이슈 #114, 예전 편의 그림 없는 카드도). 사용자가 올린 그림·영상 조각, 빈 장면은 넣지 않는다
    (빈 장면은 [AI 그림 모두 만들기]로 채운다)."""
    wanted = set(jobs.scene_numbers(sf))
    return [n for n, asset in sorted(jobs.live_assets(sf).items())
            if n in wanted and asset.kind in (models.SF_ASSET_GEN_IMAGE, models.SF_ASSET_CARD, models.SF_ASSET_DOLL)
            and asset.status in (models.SF_ASSET_DONE, models.SF_ASSET_FAILED)]


def mark_shot_fill(sf: models.Shortform) -> bool:
    """예전 편(그림 장면에 shot·setting이 없음)이면 다음 그림 걸음이 샷 계획만 먼저 채우게 표시한다(이슈 #110). 표시했으면 True."""
    if not writer.needs_shot_plan(sf.scenes):
        return False
    sf.options = {**(sf.options or {}), jobs.SHOT_FILL_KEY: True}
    return True


def _draws_card(sf: models.Shortform, n: int, picture_only: bool) -> bool:
    """이 장면을 새로 그리면 글자 카드의 배경 그림인가. [글자 빼고 그림만]은 카드 장면도 순수 AI 그림 줄로(이슈 #116)."""
    live = jobs.live_assets(sf).get(n)
    kind = live.kind if live is not None else (scene_of(sf, n).get("visual") or {}).get("kind")
    return kind == models.SF_ASSET_CARD and not picture_only


def pictures_to_draw(sf: models.Shortform, numbers: list[int], picture_only: bool = False) -> int:
    """이 장면들을 새로 그릴 때 만들 그림 장수(예산): 앞 그림 + 속이 드러난 뒤 그림(이슈 #140)."""
    return len(numbers) + len(jobs.wanted_afters(sf, [n for n in numbers if not _draws_card(sf, n, picture_only)]))


def queue_ai(sf: models.Shortform, numbers: list[int], shot_fill: bool = False, picture_only: bool = False, wish: str = "") -> list[str]:
    """장면들을 AI 그림 대기 줄로 바꾸고 그림 대기로 보낸다(워커가 한 장씩, 첫 AI 그림을 기준 그림으로 화풍을 맞춘다).
    예전 줄은 버린다(올린 파일·카드 파일은 커밋 뒤 지우고 AI 그림 파일은 둔다, reject_live). 영상 확인에서 하면
    '그림·목소리 고르기'를 거쳐 가므로 승인 ③만 풀리고 예전 영상을 지운다(#82 규칙, reopen).
    커밋한 뒤 지울 파일(업로드 폴더 기준)을 돌려준다(커밋은 부르는 쪽).
    움직이는 인형 편(또는 AI 그림을 모두 버려 인형 편이 되는 것, 이슈 #179)이면 그림 대신 인형 장면을 새로 짠다. wish는 그때 사용자가 적은 바람."""
    if not numbers:
        raise AssetError("AI 그림으로 채울 장면이 없어요", 409)
    scenes = {n: scene_of(sf, n) for n in numbers}
    old = reopen(sf)  # 남은 샷 계획 표시도 여기서 지운다
    if shot_fill:  # [AI 그림 전체 다시 그리기]만 새로 표시한다(예전 편이면)
        mark_shot_fill(sf)
    before, drawn_as_card = jobs.live_assets(sf), {n: _draws_card(sf, n, picture_only) for n in numbers}
    for n in numbers:
        live, card = before.get(n), drawn_as_card[n]
        jobs.keep_card_background(sf, n, backdrop_of(sf, live) if card else "")  # 다시 그리다 실패하면 이 그림 카드를 지킨다
        old += reject_live(sf, n)
    if look.is_doll(sf):  # 버린 뒤에 본다: 느낌을 바꾸고 전체를 다시 그리면 이때 새 느낌이 된다
        from app.shortform import doll  # doll이 이 파일을 부른다(순환 피하기)

        doll.queue(sf, {n: before.get(n) for n in numbers}, wish, anew=shot_fill)
        scenes = {}
    for n, scene in scenes.items():
        live, card = before.get(n), drawn_as_card[n]
        # 글자 카드 장면은 카드 그대로 배경 그림만 새로(이슈 #114, 카드 문구는 이어 쓴다), 그 밖은 AI 그림
        sf.assets.append(jobs.new_card_asset(n, live.prompt if live is not None and live.kind == models.SF_ASSET_CARD else "")
                         if card else jobs.new_ai_asset(n, scene))
    _redrawn(sf, numbers)
    try:
        states.move(sf, models.SF_ASSETS_QUEUED)
    except states.StateError as exc:
        raise AssetError(str(exc), 409)
    sf.error = ""
    _touch(sf)
    return old


def use_picture_only(session, sf: models.Shortform, n: int) -> list[str] | None:
    """[글자 빼고 그림만](이슈 #116): 카드 장면을 글자 없는 순수 그림으로. 이미 배경 그림(AI 그림 카드의 배경)이 있으면 새로 그리지
    않고 그대로 쓴다. 이때 (지울 예전 파일)을 돌려주고, 배경이 없으면 None을 돌려준다(부르는 쪽이 AI 그림을 새로 그리게 한다)."""
    live = jobs.live_assets(sf).get(n)
    if live is None or live.kind != models.SF_ASSET_CARD:
        raise AssetError(f"{n}번 장면은 글자 카드가 아니에요", 409)
    background = backdrop_of(sf, live)
    if not background:
        return None
    old = reopen(sf) + reject_live(sf, n)
    sf.assets.append(models.ShortformAsset(
        scene_no=n, kind=models.SF_ASSET_GEN_IMAGE, status=models.SF_ASSET_DONE, provider=live.provider or "sseobom",
        model=live.model, cost_usd=0, prompt=jobs.image_prompt(jobs.scene_by_no(sf, n)), path=background, ai_generated=True))
    _redrawn(sf, [n])
    _touch(sf)
    return old


# ---------- 속이 드러난 뒤 그림(이슈 #140) ----------

def after_picture(session, sf: models.Shortform, scene_no: int) -> Path | None:
    """장면의 '속이 드러난' 뒤 그림(절대 경로). 쓸 수 있을 때만: 다 됐고, 지금 앞 그림에서 만든 것이고, 앞 그림과 크기가 같고(자리 맞춤은
    저장할 때 끝났다), 두 파일이 다 있다. 아니면 None. 그림에 무엇이 보이는지는 장면의 visual.reveal에 있다. 움직임 부품(이슈 #141)이 부른다."""
    after = jobs.live_afters(sf).get(scene_no)
    front = jobs.after_front(sf, scene_no)
    if (after is None or front is None or after.status != models.SF_ASSET_DONE or not after.path
            or meta_of(sf, after.id).get(jobs.AFTER_FRONT) != front.id):
        return None
    path = _absolute(after.path)
    try:
        with Image.open(path) as opened, Image.open(_absolute(front.path)) as before:
            return path if opened.size == before.size else None
    except (OSError, ValueError):
        return None


def remove_after(sf: models.Shortform, n: int) -> list[str]:
    """[속 그림 빼기]: 뒤 그림을 버리고 장면의 reveal도 지운다(앞 그림을 다시 그려도 다시 만들지 않는다). 앞 그림은 그대로.
    커밋한 뒤 지울 파일을 돌려준다. 영상 확인에서 하면 다른 그림 바꾸기처럼 승인 ③이 풀린다."""
    scene = scene_of(sf, n)
    if not writer.reveal_of(scene):
        raise AssetError(f"{n}번 장면에는 속 그림이 없어요", 409)
    old = reopen(sf) + jobs.drop_after(sf, n)
    sf.scenes = [{**s, "visual": {k: v for k, v in (s.get("visual") or {}).items() if k != "reveal"}} if s is scene else s
                 for s in sf.scenes]
    _touch(sf)
    return old


def redo_after(session, sf: models.Shortform, n: int) -> list[str]:
    """[속 그림 다시]: 앞 그림은 그대로 두고 뒤 그림만 새로 만든다(실패했거나 마음에 안 들 때). 지금 뒤 그림은 새것이 될 때까지 옆에
    두고(jobs.set_aside_after), 새로 만들지 못하면 그것으로 돌아간다(#145). 커밋한 뒤 지울 파일을 돌려준다."""
    scene_of(sf, n)
    if jobs.after_front(sf, n) is None:
        raise AssetError(f"{n}번 장면은 속 그림만 다시 만들 수 없어요. [다시 그리기]를 해 주세요", 409)
    old = reopen(sf)
    before = jobs.set_aside_after(sf, n)
    old += jobs.drop_after(sf, n)
    jobs.plan_afters(session, sf)
    if before is not None and (row := jobs.live_afters(sf).get(n)) is not None:
        jobs.put_asset_meta(sf, row.id, **{jobs.AFTER_INSTEAD: before.id})
    states.move(sf, models.SF_ASSETS_QUEUED)
    sf.error = ""
    _touch(sf)
    return old


def after_view(sf: models.Shortform, n: int) -> dict | None:
    """화면용: 뒤 그림 줄의 상태(queued·working·done·failed)와 까닭. 지금 앞 그림의 것이 없으면 None."""
    after = jobs.live_afters(sf).get(n)
    after = after if after and jobs.after_fits(sf, after) else None
    return {"asset_id": after.id, "status": after.status, "error": after.error, "has_file": bool(after.path),
            "file_v": thumbs.version(after.id, after.path) if after.path else ""} if after else None


def set_style(sf: models.Shortform, text: str) -> None:
    options = dict(sf.options or {})
    options[STYLE_KEY] = " ".join(str(text or "").split())[:STYLE_MAX]
    sf.options = options


# ---------- [지시문 복사] ----------

def style_of(sf: models.Shortform) -> str:
    return str((sf.options or {}).get(STYLE_KEY) or "")


def scene_seconds(sf: models.Shortform, scene: dict) -> float:
    """장면 길이(초): 대본이 적은 값, 없으면 목표 길이를 장면 수로 나눈 값."""
    try:
        seconds = float(scene.get("seconds") or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    if seconds > 0:
        return round(seconds, 2)
    count = max(1, len(sf.scenes or []))
    return round(float(sf.target_seconds or limits.TARGET_SECONDS) / count, 2)


def full_prompt(sf: models.Shortform, scene: dict) -> str:
    """Flow·Gemini 앱에 붙여 넣을 완성 지시문: 장면 지시문 + 한 편 공통 화풍 + 고정 문구. 글자 카드 장면은 빈 값."""
    visual = scene.get("visual") or {}
    kind = visual.get("kind") or models.SF_ASSET_CARD
    prompt = str(visual.get("prompt") or "").strip()
    if kind == models.SF_ASSET_CARD or not prompt:
        return ""
    style = style_of(sf)
    picture_look = look.for_drawing(sf)
    parts = [writer.scene_prompt(visual, picture_look) if picture_look == picture.RENDER3D else prompt]
    if style:
        parts.append(f"화풍: {style}")
    if kind in models.SF_ASSET_VIDEO_KINDS:
        parts.append(FIXED_VIDEO.format(seconds=f"{scene_seconds(sf, scene):g}"))
    else:
        parts.append(FIXED_IMAGE)
    return "\n".join(parts)


# ---------- 영상 조각 길이 맞추기 ----------

@dataclass(frozen=True)
class VideoPlan:
    """영상 조각을 장면 길이에 맞추는 계획(이슈 #149). 원본 take초를 speed배로 쓰고, 그래도 모자라면 마지막 화면을 freeze초 멈추고,
    남으면 trimmed초를 버린다. made면 영상을 만든 결과, 아니면 만들기 전 어림(멈춘 구간을 덜면 trimmed가 줄 수 있다). unfitted면 지금
    영상에는 이 조각을 맞춘 기록이 없다(맞추기가 생기기 전에 만들었거나, 만든 뒤 조각이 바뀌었다). failed면 맞추다 실패해 원래 속도로 넣었다."""
    scene_seconds: float
    take_seconds: float
    freeze_seconds: float
    trimmed_seconds: float
    speed: float = 1.0
    made: bool = False
    unfitted: bool = False
    failed: bool = False

    def as_dict(self) -> dict:
        return {"scene_seconds": self.scene_seconds, "take_seconds": self.take_seconds,
                "freeze_seconds": self.freeze_seconds, "trimmed_seconds": self.trimmed_seconds,
                "speed": self.speed, "made": self.made, "unfitted": self.unfitted, "failed": self.failed}


def plan_video(clip_seconds: float, scene_secs: float) -> VideoPlan:
    clip_seconds, scene_secs = max(0.0, float(clip_seconds or 0)), max(0.0, float(scene_secs or 0))
    speed = 1.0 if abs(clip_seconds - scene_secs) <= clip_fit.SAME else clip_fit.speed_for(clip_seconds, scene_secs)
    take = min(clip_seconds, speed * scene_secs)
    return VideoPlan(round(scene_secs, 3), round(take, 3), round(max(0.0, scene_secs - take / speed), 3),
                     round(max(0.0, clip_seconds - take), 3), round(speed, 3))


def plan_of(sf: models.Shortform, n: int, clip_seconds: float, scene_secs: float, path: str = "") -> VideoPlan:
    """만든 영상이 있으면 그때 맞춘 결과, 없으면 어림. path는 지금 조각: 기록이 다른 조각의 것이면 쓰지 않는다(예전 영상을 둔 채 바꿈, #145)."""
    plan = plan_video(clip_seconds, scene_secs)
    fits = ((sf.options or {}).get(jobs.CLIP_FIT_KEY) or {}) if sf.video_path else {}
    # 장면을 빼 번호가 당겨졌으면(#167) 같은 조각 파일의 기록을 찾는다
    made = next((one for one in fits.values() if path and isinstance(one, dict) and one.get("path") == path), fits.get(str(n)))
    if not isinstance(made, dict) or made.get("path", path) != path:
        return replace(plan, unfitted=bool(sf.video_path))
    trimmed = float(made.get("trimmed") or 0)
    return VideoPlan(plan.scene_seconds, round(max(0.0, clip_seconds - trimmed - float(made.get("cut") or 0)), 3),
                     float(made.get("freeze") or 0), trimmed, float(made.get("speed") or 1), True, failed=bool(made.get("failed")))


def plan_warnings(plan: VideoPlan, n: int) -> list[str]:
    """속도로 다 맞추지 못해 끝이 잘리거나 멈추는 장면만 알린다."""
    if plan.failed:
        return [f"장면 {n}: 영상 조각을 장면 길이에 맞추지 못해 원래 속도로 넣었어요. "
                + (f"끝 {plan.trimmed_seconds:.1f}초가 잘려요" if plan.trimmed_seconds >= clip_fit.NOTE_LEAST
                   else f"마지막 화면에서 {plan.freeze_seconds:.1f}초 멈춰요")]
    if plan.speed == 1.0:
        return []
    if plan.unfitted:
        return [f"장면 {n}: 지금 영상은 이 조각을 장면 길이에 맞추지 않고 만든 거예요. 다시 만들면 맞춰져요"]
    if not plan.made and plan.trimmed_seconds >= clip_fit.NOTE_LEAST:
        return [f"장면 {n}: 영상 조각이 {clip_fit.FAST:g}배로 돌려도 {plan.trimmed_seconds:.1f}초 길어요. 멈춘 곳을 먼저 덜고, 그래도 남으면 끝이 잘려요"]
    found = clip_fit.note(n, plan.trimmed_seconds, plan.freeze_seconds)
    return [found] if found else []


def render_plans(sf: models.Shortform) -> dict[int, VideoPlan]:
    """영상 조각 장면마다 계획(대본의 장면 길이 기준). 렌더(이슈 #5)는 실제 목소리에 맞춘 길이로 Visual.plan을 다시 부를 수 있다."""
    live = jobs.live_assets(sf)
    plans = {}
    for index, scene in enumerate(sf.scenes or [], start=1):
        n = int(scene.get("n") or index)
        asset = live.get(n)
        if asset is not None and asset.kind in models.SF_ASSET_VIDEO_KINDS and asset.seconds > 0:
            plans[n] = plan_video(asset.seconds, scene_seconds(sf, scene))
    return plans


# ---------- 화면용 장면별 보기 ----------

def scene_visuals(sf: models.Shortform) -> list[dict]:
    """장면마다: 바라는 종류·지시문·완성 지시문, 지금 붙은 그림·영상, 경고, 영상 조각 길이 계획, 카드 문구."""
    live = jobs.live_assets(sf)
    sheet = ((sf.options or {}).get("doll") or {}).get("sheet") or {}
    out = []
    for index, scene in enumerate(sf.scenes or [], start=1):
        n = int(scene.get("n") or index)
        visual = scene.get("visual") or {}
        asset = live.get(n)
        warnings: list[str] = []
        plan = None
        card = None
        meta = meta_of(sf, asset.id) if asset else {}
        told, more = looked.view(meta.get("looked") or "", meta.get("looked_fixes"), meta.get("looked_end") or "", looked.names_for(sheet, asset.prompt) if meta.get("looked") else None)
        if asset is not None:
            warnings += list(meta_of(sf, asset.id).get("warnings") or [])
            if asset.kind in models.SF_ASSET_VIDEO_KINDS and asset.seconds > 0:
                plan = plan_of(sf, n, asset.seconds, scene_seconds(sf, scene), asset.path)
                warnings += plan_warnings(plan, n)
            if asset.kind == models.SF_ASSET_CARD:
                text = cards.card_text(scene, sf.research, asset.prompt)
                card = {"main": text.main, "sub": text.sub}
        if scene.get("picture_note"):  # 그림 지시를 새 문장에 못 맞춤(refit.NOTE_KEY, 이슈 #170)
            warnings.append(f"장면 {n}: {scene['picture_note']}")
        out.append({
            "n": n, "kind": str(visual.get("kind") or models.SF_ASSET_CARD), "prompt": str(visual.get("prompt") or ""),
            "full_prompt": full_prompt(sf, scene), "scene_seconds": scene_seconds(sf, scene),
            "asset_id": asset.id if asset else None, "asset_kind": asset.kind if asset else "",
            "file_v": thumbs.version(asset.id, asset.path) if asset and asset.path else "",
            "has_file": bool(asset and asset.path), "ready": bool(asset and jobs.asset_ready(asset)),
            "clip_seconds": asset.seconds if asset else 0.0, "video_plan": {**plan.as_dict(), "notes": plan_warnings(plan, n)} if plan else None,
            "quality_warnings": warnings, "card": card, "reveal": writer.reveal_of(scene), "after": after_view(sf, n),
            "change": str(visual.get("change") or ""), "looked": told, "looked_more": more,
        })
    return out
