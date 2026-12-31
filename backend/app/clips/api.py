"""클립 API(/api/clips, docs/tasks/clips.md).

- 클립에는 자기 글만 넣는다. 목록은 scope=all|mine|others, 다른 사람 것은 보기·내려받기만(바꾸려 하면 403)
- 대본 만들기·영상 만들기는 상태 칸을 대기열로 쓰고 워커가 하나씩 처리한다(app/worker.py 클립 부분)
- 장면 표·설명글·음악 고치기는 덮어쓰기 방지(base_updated_at이 다르면 409)
- 음악은 계정별(남의 음악은 목록에도 안 보이고 고를 수도 없다)
- 영상 스타일(기본·쇼츠 자막형·정보형)은 클립마다 고르고 바꿀 수 있다. 바꾸면 만든 영상은 '예전 영상'
- 직접 찍은 소재(5단계): 클립마다 영상·세로 사진을 하나씩 올린다(/clips/{id}/media). 영상은 워커가 바꾼 뒤 장면에 쓴다.
  소리(sound)는 음악만 / 현장 소리 + 음악 / 현장 소리만
"""

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, NamedTuple

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from app import models
from app import muse as muse_api
from app.auth import current_user
from app.cards import short_area
from app.clips import effects as fx_rules
from app.clips import media as media_files
from app.clips import music as music_files
from app.clips import scenes as limits
from app.clips import share
from app.clips import voice as voice_files
from app.db import get_session
from app.routes_common import _check_not_stale, _scope_filter, _upload_root, logger, settings
from app.schemas import HomeStat, HomeSummary, HomeTodo, OwnerOut, photo_url

router = APIRouter(prefix="/api")

CLIPS_DIR = "clips"  # 업로드 폴더 아래 clips/<id>/clip-<시각>.mp4
STATUS_LABELS = {
    models.CLIP_NEW: "대본 전",
    models.CLIP_SCRIPT_QUEUED: "대본 대기",
    models.CLIP_SCRIPTING: "대본 쓰는 중",
    models.CLIP_READY: "영상 전",
    models.CLIP_RENDER_QUEUED: "영상 대기",
    models.CLIP_RENDERING: "영상 만드는 중",
    models.CLIP_DONE: "완성",
    models.CLIP_FAILED: "실패",
}
EDITABLE = (models.CLIP_NEW, models.CLIP_READY, models.CLIP_DONE, models.CLIP_FAILED)
ClipStyle = Literal["basic", "shorts", "info", "story"]
ClipSound = Literal["music", "mix", "live"]
ClipMaker = Literal["sseobom", "muse"]  # 만들 곳(뮤즈 3단계): 써봄 워커가 영상을 만들기 / 장면표·디자인을 굳혀 뮤즈에게 맡기기
MUSE_CAPTION = "hand"  # 뮤즈를 고르면 미리 골라 두는 자막 모양(12-12 사용자: 제목 자막·글꼴은 써봄 손글씨가 낫다)
SOUND_LABELS = {"music": "음악만", "mix": "현장 소리 + 음악", "live": "현장 소리만"}


def clip_dir(clip_id: int) -> Path:
    return _upload_root() / CLIPS_DIR / str(clip_id)


def _log(clip_id: int, stage: str) -> dict:
    return {"job_id": f"clip-{clip_id}", "stage": stage}


# ---------- 형식 ----------

class SceneIn(BaseModel):
    """글 사진(photo) 또는 직접 올린 소재(media = clip_media id, 영상은 start초부터) 중 하나."""
    photo: int | None = Field(default=None, ge=1, le=100)
    media: int | None = Field(default=None, ge=1)
    start: float = Field(default=0, ge=0, le=media_files.MAX_SECONDS)
    text: str = Field(default="", max_length=200)
    seconds: float = Field(ge=limits.SECONDS_MIN, le=limits.SECONDS_MAX)


class ClipCreate(BaseModel):
    post_id: int
    make_script: bool = True  # 만들면서 바로 대본 만들기를 대기열에 넣는다(사용자가 누른 것)
    style: ClipStyle = models.CLIP_STYLE_BASIC  # 화면은 쇼츠 자막형을 먼저 골라 둔다
    maker: ClipMaker = models.CLIP_MAKER_SSEOBOM


class EffectsIn(BaseModel):
    """편집 효과. preset만 보내면 묶음 기본값, 효과를 같이 보내면 그것만 바꾼다.
    caption(자막 스타일, 7단계)만 보내면 효과는 그대로 두고 자막 스타일만 바꾼다."""

    preset: Literal["off", "light", "normal", "strong"] | None = None
    beat: bool | None = None
    speed: bool | None = None
    transitions: bool | None = None
    motion: bool | None = None
    karaoke: bool | None = None
    color: Literal["none", "warm", "clean", "film"] = "none"
    caption: Literal["clean", "outline", "band", "hand", "box", "round", "serif", "bold"] | None = None
    blog_tag: bool | None = None  # 해설형 끝의 작은 '자세한 후기는 블로그에'(8단계)


class ClipUpdate(BaseModel):
    base_updated_at: str | None = None
    scenes: list[SceneIn] | None = Field(default=None, max_length=limits.SCENES_MAX)
    caption: str | None = Field(default=None, max_length=limits.CAPTION_MAX)
    hashtags: list[str] | None = Field(default=None, max_length=30)
    music_id: int | None = None  # 보낼 때만 바꾼다. null이면 '음악 없음'
    style: ClipStyle | None = None
    headline: str | None = Field(default=None, max_length=100)  # 위 제목(정보형 한 줄 20자, 쇼츠 '작은 줄\n큰 줄')
    sound: ClipSound | None = None
    effects: EffectsIn | None = None
    blog_url: str | None = Field(default=None, max_length=1000)  # 글의 네이버 블로그 글 주소(8단계). 빈 값이면 지운다
    maker: ClipMaker | None = None  # 만들 곳. 자막 모양은 화면이 effects.caption으로 같이 보낸다



class ClipAction(BaseModel):
    base_updated_at: str | None = None


class ClipMuseAction(ClipAction):
    note: str = Field(default="", max_length=200)  # 뮤즈에게 남길 메모(선택)


class ClipMuseVoiceAction(ClipMuseAction):
    voice: str = Field(default="", max_length=40)  # 뮤즈 목소리 이름(빈 값이면 지난번 고른 것, 없으면 기본값)


class ConceptIn(BaseModel):
    title: str = Field(min_length=1, max_length=60)
    idea: str = Field(default="", max_length=200)
    hook: str = Field(default="", max_length=100)


class ClipScriptAction(ClipAction):
    """[대본 다시 만들기]. 둘 다 없으면 처음처럼 기획 3개부터(docs/tasks/clips.md '기획')."""
    concept: ConceptIn | None = None  # 이 기획으로 대본 다시 만들기
    avoid: list[str] | None = Field(default=None, max_length=30)  # 다른 기획 3개 더 보기: 이것들과 다른 각도로


class MediaOut(BaseModel):
    id: int
    kind: str  # video | photo
    status: str  # queued | converting | ready | failed
    status_label: str
    original_name: str
    size_bytes: int
    seconds: float
    width: int
    height: int
    has_audio: bool
    note: str
    error: str
    url: str  # 비면 아직 쓸 파일 없음
    thumb_url: str
    created_at: datetime


class MediaNote(BaseModel):
    note: str = Field(default="", max_length=media_files.NOTE_MAX)


class ClipPhotoOut(BaseModel):
    position: int
    id: int
    url: str
    note: str


class ClipPostOut(BaseModel):
    id: int
    title: str
    name: str  # 가게 이름(없으면 장소)
    area: str
    status: str
    photos: list[ClipPhotoOut]


class ClipOut(BaseModel):
    id: int
    status: str
    status_label: str
    style: str
    style_label: str
    headline: str
    plan: dict  # 대본 기획. 예전 클립·대본 없는 클립은 {}(화면은 기획 칸을 숨김)
    post_id: int | None
    post: ClipPostOut | None  # 글이 지워졌으면 null(영상은 남는다)
    scenes: list[dict]
    total_seconds: float
    caption: str
    share_text: str  # 올릴 때 설명란 글(요약 → 📍가게·위치 → 블로그 안내, 해시태그 빼고). app/clips/share.py
    share_texts: dict[str, str]  # 올릴 곳(naver·youtube·instagram)마다 설명란 글(8단계: 글 주소가 있으면 블로그 줄이 다르다)
    blog_url: str  # 글의 네이버 블로그 글 주소(posts.blog_url). 글이 지워졌으면 빈 값
    hashtags: list[str]
    music_id: int | None
    music_title: str
    sound: str
    sound_label: str
    media: list[MediaOut]
    media_max_files: int
    media_max_mb: int
    video_url: str  # 비면 영상 없음
    video_seconds: float
    video_bytes: int
    video_stale: bool  # 영상을 만든 뒤 장면 표·음악을 고침
    capcut_url: str  # 해설형: 장면 자막 없는 CapCut용 영상(비면 없음)
    srt_url: str  # 장면 자막 대본(SRT). 장면이 없으면 빈 값
    script_text: str  # 해설 한 흐름(장면 자막을 이은 글, 복사용)
    voice_status: str  # ''(없음) | queued | working | ready | failed
    voice_name: str
    voice_seconds: float
    voice_error: str  # 실패 문구, 또는 ready인데 대략 맞춘 까닭 한 줄
    voice_url: str
    voice_approx: bool  # 지금 대본과 목소리를 대략(음절 비례) 맞춤
    effects: dict  # 지금 쓰는 편집 효과(묶음 + 효과별 값 + 색감, 저장값이 없으면 스타일 기본)
    rendered_at: datetime | None
    error: str
    created_at: datetime
    updated_at: datetime
    owner: OwnerOut | None
    can_edit: bool
    maker: str  # sseobom | muse
    # 이 클립으로 뮤즈에게 맡긴 가장 최근 요청(muse.request_view: status·notes·results 등). 없으면 null. 자기 클립만
    muse: dict | None = None
    # 이 클립으로 맡긴 요청 중 결과 영상이 있는 가장 최근 것(읽기 전용, 목록에서 써봄/뮤즈 비교용). 없으면 null. 자기 클립만
    muse_result: dict | None = None
    muse_connected: bool = False  # 켜진 뮤즈 열쇠가 있는가(자기 클립만, 없으면 [뮤즈에게 맡기기]를 막는다)
    # 목소리 입히기(kind=voice) 요청: muse·muse_result와 같은 모양, 자막 요청과 따로 센다
    muse_voice: dict | None = None
    muse_voice_result: dict | None = None
    muse_voice_last: str = ""  # 지난번 고른 목소리(없으면 기본값). 자기 클립만
    muse_voice_blocked: str = ""  # 목소리를 입힐 수 없는 까닭(녹음한 목소리가 들어 있을 때). 자기 클립만
    muse_video_count: int = 0  # 클립을 지우면 같이 지워질 뮤즈 결과 영상 수(자기 클립만, 확인 문구용)


class MusicOut(BaseModel):
    id: int
    title: str
    original_name: str
    size_bytes: int
    url: str
    created_at: datetime


class MusicList(BaseModel):
    items: list[MusicOut]
    max_files: int
    max_mb: int


class CandidateOut(BaseModel):
    id: int
    title: str
    name: str
    area: str
    status: str
    photo_count: int
    thumb_url: str
    clip_count: int  # 이 글로 이미 만든 클립 수
    updated_at: datetime


def _post_name(post: models.Post) -> str:
    return (post.store_name or "").strip() or (post.place or "").strip()


def _post_out(post: models.Post | None) -> ClipPostOut | None:
    if post is None:
        return None
    return ClipPostOut(
        id=post.id, title=post.title or "", name=_post_name(post), area=short_area(post.store_address or ""),
        status=post.status,
        photos=[
            ClipPhotoOut(position=p.position, id=p.id, url=photo_url(p.id, bool(p.blur_faces)), note=p.note or "")
            for p in post.photos
        ],
    )


def _video_url(clip: models.Clip) -> str:
    if not clip.video_path:
        return ""
    stamp = int(clip.rendered_at.timestamp()) if clip.rendered_at else 0
    return f"/api/clips/{clip.id}/video?v={stamp}"


def media_out(item: models.ClipMedia) -> MediaOut:
    base = f"/api/clips/{item.clip_id}/media/{item.id}"
    return MediaOut(
        id=item.id, kind=item.kind, status=item.status,
        status_label=media_files.STATUS_LABELS.get(item.status, item.status), original_name=item.original_name or "",
        size_bytes=item.size_bytes or 0, seconds=item.seconds or 0, width=item.width or 0, height=item.height or 0,
        has_audio=bool(item.has_audio), note=item.note or "", error=item.error or "",
        url=f"{base}/file" if item.filename else "", thumb_url=f"{base}/thumb" if item.thumb else "",
        created_at=item.created_at,
    )


def media_map(clip: models.Clip) -> dict[int, limits.MediaRef]:
    return {item.id: limits.MediaRef(id=item.id, kind=item.kind, status=item.status, seconds=item.seconds or 0)
            for item in clip.media}


def capcut_path(clip: models.Clip) -> Path | None:
    """마지막 영상과 같이 만든 CapCut용 영상(clips/<id>/capcut-<시각>.mp4). 해설형만 있다."""
    if not clip.video_path:
        return None
    path = _upload_root() / clip.video_path
    capcut = path.with_name(path.name.replace("clip-", "capcut-", 1))
    return capcut if capcut.is_file() else None


def voice_timing(clip: models.Clip):
    """지금 장면 표와 목소리를 맞춘 결과(목소리가 ready일 때만, 아니면 None)."""
    if clip.voice_status != "ready" or not clip.scenes:
        return None
    texts = [str(scene.get("text") or "") for scene in clip.scenes]
    return voice_files.align(texts, clip.voice_words, float(clip.voice_seconds or 0))


def _voice_kept(clip: models.Clip) -> bool:
    """다시 올린 목소리를 못 써서 앞 목소리를 그대로 쓰는 중인가."""
    return clip.voice_status == "ready" and (clip.voice_error or "").startswith(voice_files.KEPT_OLD)


def _voice_shown(clip: models.Clip) -> tuple[str, float]:
    """화면에 보일 목소리 이름과 길이. 다시 올린 것을 맞추는 동안은 새 이름만(길이는 아직 모른다)."""
    if clip.voice_status in ("queued", "working") and (name := voice_files.pending_name(_upload_root(), clip.voice_source)):
        return name, 0
    return clip.voice_name or "", clip.voice_seconds or 0


def script_text(scenes: list[dict]) -> str:
    """대본 전체(장면마다 한 줄: 읽기 쉽고 CapCut 글자→음성이 줄마다 쉰다)."""
    return "\n".join(" ".join(limits.plain_text(str(s.get("text") or "")).split()) for s in scenes if s.get("text")).strip()


def plan_out(plan: dict | None) -> dict:
    """화면에 내보낼 기획(워커에게 넘기는 'request'는 뺀다). 기획안이 없으면 {}."""
    if not isinstance(plan, dict) or not plan.get("concepts"):
        return {}
    return {key: value for key, value in plan.items() if key != "request"}


def clip_out(clip: models.Clip, user: models.User, muse: dict | None = None, connected: bool = False,
             muse_result: dict | None = None, muse_videos: int = 0,
             muse_voice: dict | None = None, muse_voice_result: dict | None = None,
             voice_last: str = "") -> ClipOut:
    owner = clip.owner
    post = clip.post
    blog_url = (post.blog_url or "") if post else ""
    share_args = (clip.caption or "", _post_name(post) if post else "", short_area(post.store_address or "") if post else "")
    return ClipOut(
        id=clip.id, status=clip.status, status_label=STATUS_LABELS.get(clip.status, clip.status),
        style=clip.style, style_label=limits.STYLE_LABELS.get(clip.style, clip.style), headline=clip.headline or "",
        plan=plan_out(clip.plan),
        post_id=clip.post_id, post=_post_out(clip.post), scenes=list(clip.scenes or []),
        total_seconds=limits.total_seconds(clip.scenes or []),
        caption=clip.caption or "", hashtags=list(clip.hashtags or []),
        share_text=share.description(*share_args), share_texts=share.descriptions(*share_args, blog_url),
        blog_url=blog_url,
        music_id=clip.music_id, music_title=(clip.music.title if clip.music else ""),
        sound=clip.sound or "music", sound_label=SOUND_LABELS.get(clip.sound or "music", ""),
        media=[media_out(item) for item in clip.media],
        media_max_files=media_files.MEDIA_MAX_FILES, media_max_mb=media_files.MEDIA_MAX_MB,
        video_url=_video_url(clip), video_seconds=clip.video_seconds or 0, video_bytes=clip.video_bytes or 0,
        video_stale=bool(clip.video_path) and clip.status != models.CLIP_DONE,
        capcut_url=(_video_url(clip) + "&variant=capcut") if capcut_path(clip) else "",
        srt_url=f"/api/clips/{clip.id}/captions.srt" if clip.scenes else "",
        script_text=script_text(list(clip.scenes or [])),
        voice_status=clip.voice_status or "", voice_name=_voice_shown(clip)[0], voice_seconds=_voice_shown(clip)[1],
        voice_error=clip.voice_error or "",
        voice_url=f"/api/clips/{clip.id}/voice/file" if clip.voice_file and clip.voice_status == "ready" else "",
        voice_approx=bool(timing.approx) if (timing := voice_timing(clip)) else False,
        effects=fx_rules.resolve(clip.effects, clip.style or models.CLIP_STYLE_BASIC).as_dict(),
        rendered_at=clip.rendered_at,
        # 화면은 voice_error를 실패일 때만 보여 준다: 앞 목소리를 남긴 까닭은 위 알림 자리에도 싣는다
        error=clip.error or (clip.voice_error if _voice_kept(clip) else ""),
        created_at=clip.created_at, updated_at=clip.updated_at,
        owner=OwnerOut(id=owner.id, display_name=owner.display_name) if owner else None,
        can_edit=clip.owner_id == user.id,
        maker=clip.maker or models.CLIP_MAKER_SSEOBOM,
        muse=muse if clip.owner_id == user.id else None,
        muse_result=muse_result if clip.owner_id == user.id else None,
        muse_connected=connected if clip.owner_id == user.id else False,
        muse_video_count=muse_videos if clip.owner_id == user.id else 0,
        muse_voice=muse_voice if clip.owner_id == user.id else None,
        muse_voice_result=muse_voice_result if clip.owner_id == user.id else None,
        muse_voice_last=voice_last if clip.owner_id == user.id else "",
        muse_voice_blocked=muse_api.recorded_voice_reason(clip) if clip.owner_id == user.id else "",
    )


class MuseExtra(NamedTuple):
    requests: dict[int, dict]
    results: dict[int, dict]
    videos: dict[int, int]
    connected: bool
    voice_requests: dict[int, dict] = {}
    voice_results: dict[int, dict] = {}
    voice_last: str = ""


def _muse_videos(session: Session, clip_ids: list[int], owner_id: int) -> dict[int, int]:
    """클립마다 그 클립으로 맡긴 (자기) 뮤즈 요청의 결과 영상 수(클립을 지우면 같이 지워진다)."""
    if not clip_ids:
        return {}
    rows = session.execute(
        select(models.MuseRequest.clip_id, func.count(models.MuseResult.id))
        .join(models.MuseResult, models.MuseResult.request_id == models.MuseRequest.id)
        .where(models.MuseRequest.clip_id.in_(clip_ids), models.MuseRequest.owner_id == owner_id)
        .group_by(models.MuseRequest.clip_id))
    return {clip_id: int(count) for clip_id, count in rows}


def _muse_extra(session: Session, clips: list[models.Clip], user: models.User) -> MuseExtra:
    """자기 클립의 뮤즈 요청(클립마다 최근 것·결과가 있는 최근 것)·결과 영상 수와 열쇠 연결 여부(한 번에 읽는다)."""
    own = [clip.id for clip in clips if clip.owner_id == user.id]
    return MuseExtra(requests=muse_api.clip_requests(session, own), results=muse_api.clip_result_requests(session, own),
                     videos=_muse_videos(session, own, user.id), connected=muse_api.connected(session, user.id),
                     voice_requests=muse_api.clip_requests(session, own, voice=True),
                     voice_results=muse_api.clip_result_requests(session, own, voice=True),
                     voice_last=muse_api.last_voice(session, user.id))


def _clip_out(clip: models.Clip, user: models.User, extra: MuseExtra) -> ClipOut:
    return clip_out(clip, user, extra.requests.get(clip.id), extra.connected, extra.results.get(clip.id),
                    extra.videos.get(clip.id, 0), extra.voice_requests.get(clip.id), extra.voice_results.get(clip.id),
                    extra.voice_last)


def _query():
    return select(models.Clip).options(
        selectinload(models.Clip.post).selectinload(models.Post.photos),
        selectinload(models.Clip.owner),
        selectinload(models.Clip.music),
        selectinload(models.Clip.media),
    )


def _fresh(session: Session, clip_id: int, user: models.User) -> ClipOut:
    session.expire_all()
    clip = session.scalars(_query().where(models.Clip.id == clip_id)).one()
    return _clip_out(clip, user, _muse_extra(session, [clip], user))


def _get(clip_id: int, session: Session, user: models.User, *, write: bool = True, lock: bool = False) -> models.Clip:
    clip = session.get(models.Clip, clip_id, with_for_update=lock)
    if clip is None:
        raise HTTPException(404, "클립을 찾을 수 없어요")
    if write and clip.owner_id != user.id:
        raise HTTPException(403, "다른 사람 클립은 볼 수만 있어요")
    return clip


def _require(clip: models.Clip, *allowed: str) -> None:
    if clip.status not in allowed:
        label = STATUS_LABELS.get(clip.status, clip.status)
        raise HTTPException(409, f"지금 상태({label})에서는 할 수 없어요. 진행 중이면 멈춘 뒤 해 주세요")


def _own_post(session: Session, post_id: int | None, user: models.User) -> models.Post:
    post = session.get(models.Post, post_id) if post_id else None
    if post is None:
        raise HTTPException(409, "글이 지워져서 대본이나 영상을 새로 만들 수 없어요. 지금 영상은 내려받을 수 있어요")
    if post.owner_id != user.id:
        raise HTTPException(403, "다른 사람 글로는 클립을 만들 수 없어요")
    if not post.photos:
        raise HTTPException(400, "사진이 있는 글만 클립으로 만들 수 있어요")
    return post


# ---------- 글 고르기 ----------

@router.get("/clips/candidates", response_model=list[CandidateOut])
def clip_candidates(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> list[CandidateOut]:
    """클립으로 만들 수 있는 내 글(사진이 있는 초안·승인·발행 글), 최근 것부터."""
    counts = dict(session.execute(
        select(models.Clip.post_id, func.count()).where(models.Clip.owner_id == user.id).group_by(models.Clip.post_id)
    ).all())
    posts = session.scalars(
        select(models.Post).options(selectinload(models.Post.photos))
        .where(models.Post.owner_id == user.id)
        .where(models.Post.status.in_([models.DRAFT, models.APPROVED, models.PUBLISHED]))
        .order_by(models.Post.updated_at.desc())
    )
    return [
        CandidateOut(
            id=post.id, title=post.title or "", name=_post_name(post), area=short_area(post.store_address or ""),
            status=post.status, photo_count=len(post.photos),
            thumb_url=photo_url(post.photos[0].id, bool(post.photos[0].blur_faces)),
            clip_count=counts.get(post.id, 0), updated_at=post.updated_at,
        )
        for post in posts if post.photos
    ]


# ---------- 음악(계정별). /clips/{clip_id}보다 먼저 등록해야 /clips/music이 클립 번호로 읽히지 않는다 ----------

def _music_out(track: models.ClipMusic) -> MusicOut:
    return MusicOut(
        id=track.id, title=track.title, original_name=track.original_name, size_bytes=track.size_bytes,
        url=f"/api/clips/music/{track.id}/file", created_at=track.created_at,
    )


@router.get("/clips/music", response_model=MusicList)
def list_music(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> MusicList:
    tracks = session.scalars(
        select(models.ClipMusic).where(models.ClipMusic.owner_id == user.id).order_by(models.ClipMusic.id.desc())
    )
    return MusicList(items=[_music_out(t) for t in tracks], max_files=settings.clip_music_max_files,
                     max_mb=settings.clip_music_max_mb)


@router.post("/clips/music", status_code=201, response_model=MusicOut)
def upload_music(
    file: UploadFile = File(...), title: str = Form(default="", max_length=200),
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> MusicOut:
    count = session.scalar(select(func.count()).select_from(models.ClipMusic).where(models.ClipMusic.owner_id == user.id))
    if count >= settings.clip_music_max_files:
        raise HTTPException(409, f"음악은 {settings.clip_music_max_files}개까지 올릴 수 있어요. 안 쓰는 음악을 지운 뒤 올려 주세요")
    original = Path(file.filename or "").name[:300]
    try:
        relative, size = music_files.save(
            file.file, original, user.id, _upload_root(), settings.clip_music_max_mb * 1024 * 1024
        )
    except music_files.MusicError as exc:
        raise HTTPException(exc.status, str(exc))
    track = models.ClipMusic(
        owner_id=user.id, title=(title.strip() or Path(original).stem or "음악")[:200],
        filename=relative, original_name=original, size_bytes=size,
    )
    session.add(track)
    session.commit()
    return _music_out(track)


@router.delete("/clips/music/{music_id}", status_code=204)
def delete_music(music_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    """음악을 지운다. 이 음악을 고른 클립은 '음악 없음'이 된다(이미 만든 영상은 그대로)."""
    track = session.get(models.ClipMusic, music_id)
    if track is None or track.owner_id != user.id:
        raise HTTPException(404, "음악을 찾을 수 없어요")
    busy = session.scalar(
        select(func.count()).select_from(models.Clip)
        .where(models.Clip.music_id == music_id, models.Clip.status.in_([models.CLIP_RENDER_QUEUED, models.CLIP_RENDERING]))
    )
    if busy:
        raise HTTPException(409, "이 음악으로 영상을 만드는 중이에요. 끝난 뒤 지워 주세요")
    session.execute(
        update(models.Clip).where(models.Clip.music_id == music_id)
        .values(music_id=None, status=models.CLIP_READY).where(models.Clip.status == models.CLIP_DONE)
    )
    session.execute(update(models.Clip).where(models.Clip.music_id == music_id).values(music_id=None))
    path = _upload_root() / track.filename
    session.delete(track)
    session.commit()
    path.unlink(missing_ok=True)


@router.get("/clips/music/{music_id}/file")
def get_music_file(music_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> FileResponse:
    track = session.get(models.ClipMusic, music_id)
    if track is None or track.owner_id != user.id:
        raise HTTPException(404, "음악을 찾을 수 없어요")
    path = _upload_root() / track.filename
    if not path.is_file():
        raise HTTPException(404, "음악 파일이 없어요")
    return FileResponse(path, media_type=music_files.EXTENSIONS.get(path.suffix.lower(), "application/octet-stream"))


# ---------- 클립 ----------

@router.get("/clips", response_model=list[ClipOut])
def list_clips(
    scope: Literal["all", "mine", "others"] = "mine",
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> list[ClipOut]:
    query = _query().where(_scope_filter(models.Clip, scope, user)).order_by(models.Clip.id.desc())
    clips = list(session.scalars(query))
    extra = _muse_extra(session, clips, user)
    return [_clip_out(clip, user, extra) for clip in clips]


HOME_CLIPS_TODO_LIMIT = 5
HOME_STALE_DAYS = 14


def _home_clip_name(clip: models.Clip) -> str:
    """홈 한 줄 이름: 연결된 글의 가게 이름·지역, 없으면 첫 장면 자막, 그래도 없으면 번호."""
    name = _post_name(clip.post) if clip.post is not None else ""
    if not name and clip.scenes:
        name = str((clip.scenes[0] or {}).get("text") or "").replace(" / ", " ").strip()[:30]
    return name or f"클립 {clip.id}번"


@router.get("/home/clips", response_model=HomeSummary)
def home_clips(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> HomeSummary:
    """홈 '클립' 요약(docs/tasks/home.md). 로그인한 사용자 자기 것만.

    stats: 만드는 중(대본·영상 대기와 진행) · 영상 전(대본 확인 필요) · 완성 · 실패. 누르면 클립 목록.
    todos: 실패(priority 15, 다시 만들기)가 먼저, 대본은 있는데 영상 전이고 14일 안에 손댄 것(priority 20, 대본 확인·영상 만들기),
    각각 최근 것부터, 합쳐 최대 5개. 만드는 중·완성은 할 일이 아니다.
    """
    counts = dict(
        session.execute(
            select(models.Clip.status, func.count()).where(models.Clip.owner_id == user.id).group_by(models.Clip.status)
        ).all()
    )
    stats = [
        HomeStat(key="working", label="만드는 중", value=sum(counts.get(s, 0) for s in models.CLIP_WORKING), href="/clips"),
        HomeStat(key="ready", label="영상 전", value=counts.get(models.CLIP_READY, 0), href="/clips"),
        HomeStat(key="done", label="완성", value=counts.get(models.CLIP_DONE, 0), href="/clips"),
        HomeStat(key="failed", label="실패", value=counts.get(models.CLIP_FAILED, 0), href="/clips"),
    ]
    todos: list[HomeTodo] = []
    stale_before = datetime.now(timezone.utc) - timedelta(days=HOME_STALE_DAYS)
    for status in (models.CLIP_FAILED, models.CLIP_READY):
        query = (
            select(models.Clip)
            .options(selectinload(models.Clip.post))
            .where(models.Clip.owner_id == user.id, models.Clip.status == status,
                   # 실패는 그대로, 대본 확인은 14일 넘게 손대지 않았으면 뺀다
                   *([models.Clip.updated_at >= stale_before] if status == models.CLIP_READY else []))
            .order_by(models.Clip.updated_at.desc(), models.Clip.id.desc())
            .limit(HOME_CLIPS_TODO_LIMIT - len(todos))
        )
        for clip in session.scalars(query):
            name = _home_clip_name(clip)
            if status == models.CLIP_FAILED:
                error = (clip.error or "").strip()
                detail = error.splitlines()[0][:60] if error else "대본을 만들지 못했어요"
                todos.append(HomeTodo(key=f"clip-{clip.id}", title=f"{name} 다시 만들기", detail=detail,
                                      href=f"/clips/{clip.id}", action="다시 만들기", priority=15))
            else:
                todos.append(HomeTodo(key=f"clip-{clip.id}", title=f"{name} 대본 확인", detail="대본이 다 됐어요, 확인하고 영상을 만들어요",
                                      href=f"/clips/{clip.id}", action="확인하기", priority=20))
    return HomeSummary(stats=stats, todos=todos, updated_at=datetime.now(timezone.utc))


@router.post("/clips", status_code=201, response_model=ClipOut)
def create_clip(data: ClipCreate, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> ClipOut:
    post = session.get(models.Post, data.post_id)
    if post is None:
        raise HTTPException(422, "글을 찾을 수 없어요. 목록을 새로고침해 주세요")
    _own_post(session, post.id, user)
    clip = models.Clip(
        owner_id=user.id, post_id=post.id, style=data.style, maker=data.maker,
        status=models.CLIP_SCRIPT_QUEUED if data.make_script else models.CLIP_NEW,
    )
    if data.maker == models.CLIP_MAKER_MUSE and fx_rules.captions.default_key(data.style):
        clip.effects = {"caption": MUSE_CAPTION}  # 뮤즈는 손글씨를 미리 골라 둔다(써봄 기본은 그대로)
    session.add(clip)
    session.commit()
    logger.info("clip created", extra=_log(clip.id, "upload"))
    return _fresh(session, clip.id, user)


@router.get("/clips/{clip_id}", response_model=ClipOut)
def get_clip(clip_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> ClipOut:
    _get(clip_id, session, user, write=False)
    return _fresh(session, clip_id, user)


@router.patch("/clips/{clip_id}", response_model=ClipOut)
def update_clip(
    clip_id: int, data: ClipUpdate, session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> ClipOut:
    """장면 표·설명글·해시태그·음악·스타일·위 제목 고치기. 대본·영상을 만드는 중에는 못 고친다.
    영상 뒤 장면·음악·스타일(정보형이면 위 제목도)을 바꾸면 '예전 영상'."""
    clip = _get(clip_id, session, user, lock=True)
    _require(clip, *EDITABLE)
    _check_not_stale(clip, data.base_updated_at)
    changed_video = False
    if data.scenes is not None:
        post = _own_post(session, clip.post_id, user)
        refs = media_map(clip)
        scenes = []
        for index, s in enumerate(data.scenes, start=1):
            seconds = round(s.seconds, 1)
            text = limits.clean_scene_text(s.text)
            if (s.photo is None) == (s.media is None):
                raise HTTPException(422, f"{index}번째 장면에 사진이나 영상 하나를 골라 주세요.")
            if s.media is not None:
                start = limits.clean_start(s.start, refs.get(s.media), seconds)
                scenes.append({"media": s.media, "start": start, "text": text, "seconds": seconds})
            else:
                scenes.append({"photo": s.photo, "text": text, "seconds": seconds})
        problem = limits.check_scenes(scenes, len(post.photos), refs)
        if problem:
            raise HTTPException(422, problem)
        changed_video = changed_video or scenes != list(clip.scenes or [])
        clip.scenes = scenes
    if data.caption is not None:
        clip.caption = data.caption.strip()
    if data.hashtags is not None:
        clip.hashtags = limits.clean_hashtags(data.hashtags)
    if "music_id" in data.model_fields_set:
        if data.music_id is not None:
            track = session.get(models.ClipMusic, data.music_id)
            if track is None or track.owner_id != user.id:
                raise HTTPException(422, "고른 음악을 찾을 수 없어요. 음악 목록을 새로고침해 주세요")
        changed_video = changed_video or data.music_id != clip.music_id
        clip.music_id = data.music_id
    if data.style is not None:
        changed_video = changed_video or data.style != clip.style
        clip.style = data.style
    if data.sound is not None:
        changed_video = changed_video or data.sound != clip.sound
        clip.sound = data.sound
    if data.effects is not None:
        value = dict(clip.effects or {})
        if data.effects.preset is not None:  # 효과 묶음을 바꾸면 효과 값은 새로, 자막 스타일은 남긴다
            overrides = {key: item for key, item in data.effects.model_dump().items()
                         if key in fx_rules.TOGGLES and item is not None}
            value = fx_rules.stored(data.effects.preset, overrides, data.effects.color, value.get("caption"),
                                    value.get("blog_tag"))
        if data.effects.caption is not None:
            value["caption"] = fx_rules.captions.ALIASES.get(data.effects.caption, data.effects.caption)
        if data.effects.blog_tag is not None:
            value["blog_tag"] = data.effects.blog_tag
        if value != (clip.effects or {}):
            changed_video = changed_video or (fx_rules.resolve(value, clip.style or "")
                                              != fx_rules.resolve(clip.effects, clip.style or ""))
            clip.effects = value
    if data.blog_url is not None:  # 글에 저장(같은 글의 다른 클립에도 보인다). 영상과는 상관없다
        try:
            blog_url = share.clean_blog_url(data.blog_url)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        post = session.get(models.Post, clip.post_id) if clip.post_id else None
        if post is None:
            raise HTTPException(409, "글이 지워져서 글 주소를 저장할 수 없어요")
        if post.owner_id != user.id:
            raise HTTPException(403, "다른 사람 글의 주소는 바꿀 수 없어요")
        if blog_url != (post.blog_url or ""):
            post.blog_url = blog_url
    if data.maker is not None:
        clip.maker = data.maker  # 영상과는 상관없다(써봄 영상은 그대로 남는다)
    if data.headline is not None:
        headline = limits.headline_for_style(data.headline, clip.style)  # 쇼츠·해설형은 '작은 줄\n큰 줄', 정보형은 한 줄
        changed_video = changed_video or (
            headline != clip.headline and clip.style in (models.CLIP_STYLE_INFO, models.CLIP_STYLE_SHORTS, models.CLIP_STYLE_STORY))
        clip.headline = headline
    if clip.scenes and clip.status in (models.CLIP_NEW, models.CLIP_FAILED):
        clip.status = models.CLIP_READY
        clip.error = ""
    elif changed_video and clip.status == models.CLIP_DONE:
        clip.status = models.CLIP_READY
    clip.updated_at = models._now()  # 설명글만 고쳐도 덮어쓰기 방지 값을 바꾼다
    session.commit()
    return _fresh(session, clip_id, user)


@router.post("/clips/{clip_id}/script", response_model=ClipOut)
def request_script(
    clip_id: int, data: ClipScriptAction, session: Session = Depends(get_session),
    user: models.User = Depends(current_user),
) -> ClipOut:
    """[대본 만들기] Claude로 기획·장면 표·설명글·해시태그를 (다시) 만든다. 지금 장면 표는 새 대본으로 바뀐다.

    concept: 그 기획으로 다시 쓴다. avoid: 이미 본 기획(지금까지 본 이름도 더함)과 다른 기획 3개부터.
    요청은 plan['request']에 남기고 워커가 읽는다."""
    if data.concept is not None and data.avoid is not None:
        raise HTTPException(422, "기획 고르기와 다른 기획 더 보기는 함께 보낼 수 없어요")
    clip = _get(clip_id, session, user, lock=True)
    _require(clip, *EDITABLE)
    _check_not_stale(clip, data.base_updated_at)
    _own_post(session, clip.post_id, user)
    plan = {key: value for key, value in (clip.plan or {}).items() if key != "request"}
    seen = [str(title) for title in plan.get("seen") or []]
    if data.concept is not None:
        plan["request"] = {"concept": data.concept.model_dump(), "seen": seen}
    elif data.avoid is not None:
        plan["request"] = {"avoid": [*seen, *(title for title in data.avoid if title not in seen)]}
    clip.plan = plan  # 새 dict로 바꿔 넣어야 JSON 칸 변경이 저장된다
    clip.status = models.CLIP_SCRIPT_QUEUED
    clip.error = ""
    session.commit()
    logger.info("clip script requested", extra=_log(clip_id, "script"))
    return _fresh(session, clip_id, user)


@router.post("/clips/{clip_id}/render", response_model=ClipOut)
def request_render(
    clip_id: int, data: ClipAction, session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> ClipOut:
    """[영상 만들기] 지금 장면 표와 음악으로 영상을 (다시) 만든다."""
    clip = _get(clip_id, session, user, lock=True)
    _require(clip, models.CLIP_READY, models.CLIP_DONE)
    _check_not_stale(clip, data.base_updated_at)
    post = _own_post(session, clip.post_id, user)
    problem = limits.check_scenes(list(clip.scenes or []), len(post.photos), media_map(clip), ready=True)
    if problem:
        raise HTTPException(422, problem)
    if clip.voice_status in ("queued", "working"):
        raise HTTPException(422, "목소리를 맞추는 중이에요. 끝난 뒤 영상을 만들어 주세요")
    clip.status = models.CLIP_RENDER_QUEUED
    clip.error = ""
    if _voice_kept(clip):  # 앞 목소리로 만들기로 한 것: 안내를 접는다
        clip.voice_error = ""
    session.commit()
    logger.info("clip render requested", extra=_log(clip_id, "render"))
    return _fresh(session, clip_id, user)


@router.post("/clips/{clip_id}/muse", response_model=ClipOut)
def entrust_muse(
    clip_id: int, data: ClipMuseAction, session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> ClipOut:
    """[뮤즈에게 맡기기](뮤즈 3단계): 지금 장면표·디자인을 굳혀 뮤즈 요청을 만든다(app/muse.py entrust_clip)."""
    clip = _get(clip_id, session, user, lock=True)
    if (clip.maker or models.CLIP_MAKER_SSEOBOM) != models.CLIP_MAKER_MUSE:
        raise HTTPException(409, "만들 곳을 뮤즈로 고른 클립만 맡길 수 있어요")
    _require(clip, models.CLIP_READY, models.CLIP_DONE)
    _check_not_stale(clip, data.base_updated_at)
    post = _own_post(session, clip.post_id, user)
    problem = limits.check_scenes(list(clip.scenes or []), len(post.photos), media_map(clip), ready=True)
    if problem:
        raise HTTPException(422, problem)
    muse_api.entrust_clip(session, clip, user, data.note)
    return _fresh(session, clip_id, user)


@router.post("/clips/{clip_id}/muse-voice", response_model=ClipOut)
def entrust_muse_voice(
    clip_id: int, data: ClipMuseVoiceAction, session: Session = Depends(get_session),
    user: models.User = Depends(current_user),
) -> ClipOut:
    """[뮤즈에게 목소리 입히기]: 완성된 써봄 영상에 뮤즈가 목소리만 입혀 돌려주게 맡긴다(app/muse.py entrust_voice).
    녹음한 목소리가 들어 있으면 409, 남의 클립은 403."""
    clip = _get(clip_id, session, user, lock=True)
    _require(clip, models.CLIP_DONE)
    _check_not_stale(clip, data.base_updated_at)
    voice = data.voice.strip() or muse_api.last_voice(session, user.id)
    muse_api.entrust_voice(session, clip, user, voice, data.note)
    return _fresh(session, clip_id, user)


@router.post("/clips/{clip_id}/cancel", response_model=ClipOut)
def cancel_clip(clip_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> ClipOut:
    """대본·영상 만들기를 멈춘다. 워커가 이미 하고 있으면 끝난 결과를 버린다."""
    clip = _get(clip_id, session, user, lock=True)
    _require(clip, *models.CLIP_WORKING)
    if clip.status in (models.CLIP_SCRIPT_QUEUED, models.CLIP_SCRIPTING):
        clip.status = models.CLIP_READY if clip.scenes else models.CLIP_NEW
    else:
        clip.status = models.CLIP_READY
    clip.error = ""
    session.commit()
    return _fresh(session, clip_id, user)


@router.delete("/clips/{clip_id}", status_code=204)
def delete_clip(clip_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> None:
    """클립과 영상 파일을 지운다. 글은 그대로 둔다. 만드는 중이면 먼저 멈춰야 한다.

    그 클립으로 맡긴 (자기) 뮤즈 요청·결과도 같이 지운다(12-13 infra 결정: 열린 요청은 취소한 뒤 지움,
    파일은 뮤즈 지우기와 같은 길 muse.drop_requests → 커밋 → muse.remove_request_disk).
    이미 clip_id가 빈 예전 요청은 건드리지 않는다(목록 '뮤즈 요청' 묶음에서 사용자가 지운다)."""
    clip = _get(clip_id, session, user, lock=True)
    _require(clip, *EDITABLE, models.CLIP_SCRIPT_QUEUED, models.CLIP_RENDER_QUEUED)
    requests = list(session.scalars(select(models.MuseRequest).where(
        models.MuseRequest.clip_id == clip_id, models.MuseRequest.owner_id == user.id).with_for_update()))
    dropped = muse_api.drop_requests(session, requests, user.id)
    # 남의 요청이 걸려 있을 리 없지만 남으면 clip_id만 비운다(SQLite는 외래 키 SET NULL을 안 한다)
    session.execute(update(models.MuseRequest).where(models.MuseRequest.clip_id == clip_id).values(clip_id=None))
    session.delete(clip)
    session.commit()
    shutil.rmtree(clip_dir(clip_id), ignore_errors=True)
    muse_api.remove_request_disk(dropped)
    logger.info("clip deleted", extra=_log(clip_id, "delete"))


@router.delete("/clips/{clip_id}/video", response_model=ClipOut)
def delete_video(clip_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> ClipOut:
    """써봄 영상만 지운다(영상 파일·CapCut용 파일과 영상 칸). 장면표·클립·목소리·뮤즈 요청은 그대로.

    만드는 중(영상 대기·만드는 중)이면 409. 파일은 이 클립 폴더(업로드 폴더 안) 안에 있을 때만 지운다."""
    clip = _get(clip_id, session, user, lock=True)
    if clip.status in (models.CLIP_RENDER_QUEUED, models.CLIP_RENDERING):
        raise HTTPException(409, "영상을 만드는 중이에요. 멈추거나 끝난 뒤 지워 주세요")
    files = [path for path in (_upload_root() / clip.video_path if clip.video_path else None, capcut_path(clip)) if path]
    clip.video_path = ""
    clip.video_seconds = 0
    clip.video_bytes = 0
    clip.rendered_at = None
    if clip.status == models.CLIP_DONE:
        clip.status = models.CLIP_READY
    clip.updated_at = models._now()
    session.commit()
    folder = clip_dir(clip_id).resolve()
    for path in files:
        if path.resolve().parent == folder and path.is_file() and not path.is_symlink():
            path.unlink(missing_ok=True)
    logger.info("clip video deleted", extra=_log(clip_id, "delete_video"))
    return _fresh(session, clip_id, user)


@router.get("/clips/{clip_id}/captions.srt")
def get_srt(clip_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    """장면 자막 대본(SRT, CapCut PC·웹에서 가져와 '텍스트 음성 변환'). 시간은 지금 장면 표의 장면 자리."""
    from fastapi.responses import Response

    clip = _get(clip_id, session, user, write=False)
    if not clip.scenes:
        raise HTTPException(404, "아직 장면이 없어요")
    name = f"clip-{clip.id}.srt"
    scenes = list(clip.scenes)
    timing = voice_timing(clip)
    if timing is not None:  # 목소리가 있으면 영상과 같은 장면 길이
        scenes = [{**scene, "seconds": seconds} for scene, seconds in zip(scenes, timing.seconds)]
    return Response(limits.srt(scenes), media_type="application/x-subrip; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/clips/{clip_id}/video")
def get_video(
    clip_id: int, download: bool = False, variant: Literal["", "capcut"] = "",
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> FileResponse:
    """영상(MP4). 다른 사람 클립도 보기·내려받기는 된다. download=1이면 내려받기 이름을 붙인다.
    variant=capcut이면 장면 자막 없는 CapCut용 영상(해설형만)."""
    clip = _get(clip_id, session, user, write=False)
    path = _upload_root() / clip.video_path if clip.video_path else None
    if variant == "capcut":
        path = capcut_path(clip)
    if path is None or not path.is_file():
        raise HTTPException(404, "아직 만든 영상이 없어요")
    tail = "-capcut" if variant == "capcut" else ""
    name = f"clip-{clip.id}{tail}.mp4"
    if clip.post is not None and _post_name(clip.post):
        name = f"{_post_name(clip.post)}-clip-{clip.id}{tail}.mp4"
    return FileResponse(
        path, media_type="video/mp4",
        filename=name if download else None,
        content_disposition_type="attachment" if download else "inline",
    )


# ---------- 직접 찍은 소재(5단계): 영상·세로 사진 ----------

def _media(clip: models.Clip, media_id: int) -> models.ClipMedia:
    item = next((m for m in clip.media if m.id == media_id), None)
    if item is None:
        raise HTTPException(404, "영상·사진을 찾을 수 없어요")
    return item


@router.post("/clips/{clip_id}/media", status_code=201, response_model=MediaOut)
def upload_media(
    clip_id: int, file: UploadFile = File(...), note: str = Form(default="", max_length=media_files.NOTE_MAX),
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> MediaOut:
    """영상·세로 사진 하나를 올린다(한 요청에 하나, 95MB까지). 사진은 바로 쓸 수 있고, 영상은 워커가 바꾼 뒤 쓸 수 있다."""
    clip = _get(clip_id, session, user)
    if len(clip.media) >= media_files.MEDIA_MAX_FILES:
        raise HTTPException(409, f"영상·사진은 클립 하나에 {media_files.MEDIA_MAX_FILES}개까지 올릴 수 있어요. 안 쓰는 것을 지운 뒤 올려 주세요")
    original = Path(file.filename or "").name[:300]
    root = _upload_root()
    try:
        kind = media_files.kind_of(original)
        if kind == models.MEDIA_VIDEO:
            source, size = media_files.save_video(file.file, original, clip.id, root,
                                                  media_files.MEDIA_MAX_MB * 1024 * 1024)
            item = models.ClipMedia(clip_id=clip.id, kind=kind, status=models.MEDIA_QUEUED, original_name=original,
                                    source=source, size_bytes=size)
        else:
            filename, thumb, size, width, height = media_files.save_photo(
                file.file, clip.id, root, media_files.PHOTO_MAX_MB * 1024 * 1024)
            item = models.ClipMedia(clip_id=clip.id, kind=kind, status=models.MEDIA_READY, original_name=original,
                                    filename=filename, thumb=thumb, size_bytes=size, width=width, height=height)
    except media_files.MediaError as exc:
        raise HTTPException(exc.status, str(exc))
    item.note = note.strip()
    session.add(item)
    session.commit()
    logger.info("clip media uploaded", extra=_log(clip.id, "media"))
    return media_out(item)


@router.patch("/clips/{clip_id}/media/{media_id}", response_model=MediaOut)
def update_media(
    clip_id: int, media_id: int, data: MediaNote,
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> MediaOut:
    """메모 고치기(대본 재료. 영상에는 안 나오므로 만든 영상은 그대로)."""
    item = _media(_get(clip_id, session, user), media_id)
    item.note = data.note.strip()
    session.commit()
    return media_out(item)


@router.delete("/clips/{clip_id}/media/{media_id}", status_code=204)
def delete_media(
    clip_id: int, media_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> None:
    """소재를 지운다. 장면이 쓰고 있으면 먼저 장면에서 빼야 한다(만든 영상은 그대로)."""
    clip = _get(clip_id, session, user, lock=True)
    item = _media(clip, media_id)
    used = [i for i, scene in enumerate(clip.scenes or [], start=1) if limits.scene_media(scene) == media_id]
    if used:
        raise HTTPException(409, f"{used[0]}번째 장면이 이 영상·사진을 쓰고 있어요. 장면에서 먼저 바꾼 뒤 지워 주세요")
    paths = [item.source, item.filename, item.thumb]
    session.delete(item)
    session.commit()
    root = _upload_root()
    for relative in paths:
        if relative:
            (root / relative).unlink(missing_ok=True)


def _media_file(clip_id: int, media_id: int, session: Session, user: models.User, which: str) -> FileResponse:
    item = _media(_get(clip_id, session, user, write=False), media_id)
    relative = item.thumb if which == "thumb" else item.filename
    path = _upload_root() / relative if relative else None
    if path is None or not path.is_file():
        raise HTTPException(404, "아직 쓸 수 있는 파일이 없어요")
    kind = "video/mp4" if path.suffix == ".mp4" else "image/jpeg"
    return FileResponse(path, media_type=kind)


@router.get("/clips/{clip_id}/media/{media_id}/file")
def get_media_file(clip_id: int, media_id: int, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> FileResponse:
    """바꾼 영상(mp4)이나 사진(jpg). 다른 사람 클립도 보기는 된다."""
    return _media_file(clip_id, media_id, session, user, "file")


@router.get("/clips/{clip_id}/media/{media_id}/thumb")
def get_media_thumb(clip_id: int, media_id: int, session: Session = Depends(get_session),
                    user: models.User = Depends(current_user)) -> FileResponse:
    return _media_file(clip_id, media_id, session, user, "thumb")


# ---------- 목소리(6단계 추가 4): 사용자가 먼저 만든 해설 소리 ----------

@router.post("/clips/{clip_id}/voice", response_model=ClipOut)
def upload_voice(
    clip_id: int, file: UploadFile = File(...),
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
) -> ClipOut:
    """목소리 파일 하나를 올린다(있으면 바꾼다). 워커가 소리를 뽑고 낱말 시간을 찾는다. 영상을 만드는 중이면 409."""
    clip = _get(clip_id, session, user, lock=True)
    if clip.status in (models.CLIP_RENDER_QUEUED, models.CLIP_RENDERING):
        raise HTTPException(409, "영상을 만드는 중이에요. 끝난 뒤 목소리를 올려 주세요")
    original = Path(file.filename or "").name[:300]
    root = _upload_root()
    try:
        source, _ = voice_files.save(file.file, original, clip.id, root, voice_files.MAX_MB * 1024 * 1024)
    except voice_files.VoiceError as exc:
        raise HTTPException(exc.status, str(exc))
    voice_files.drop_source(root, clip.voice_source)
    clip.voice_source = source
    if clip.voice_file and (root / clip.voice_file).is_file():  # 실패해도 앞 목소리의 이름이 남게
        voice_files.name_file(root / source).write_text(original, encoding="utf-8")
    else:
        clip.voice_name = original
    clip.voice_status = "queued"
    clip.voice_error = ""
    session.commit()
    logger.info("clip voice uploaded", extra=_log(clip.id, "voice"))
    return _fresh(session, clip_id, user)


@router.delete("/clips/{clip_id}/voice", response_model=ClipOut)
def delete_voice(clip_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> ClipOut:
    """목소리를 뺀다(영상은 다시 읽는 속도로 맞춘다). 만든 영상은 '예전 영상'."""
    clip = _get(clip_id, session, user, lock=True)
    if clip.status in (models.CLIP_RENDER_QUEUED, models.CLIP_RENDERING):
        raise HTTPException(409, "영상을 만드는 중이에요. 끝난 뒤 빼 주세요")
    root = _upload_root()
    voice_files.drop_source(root, clip.voice_source)
    if clip.voice_file:
        (root / clip.voice_file).unlink(missing_ok=True)
    had = bool(clip.voice_file)
    clip.voice_source = clip.voice_file = clip.voice_name = clip.voice_error = ""
    clip.voice_status = ""
    clip.voice_seconds = 0
    clip.voice_words = None
    if had and clip.status == models.CLIP_DONE:
        clip.status = models.CLIP_READY
    session.commit()
    return _fresh(session, clip_id, user)


@router.get("/clips/{clip_id}/voice/file")
def get_voice_file(clip_id: int, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)) -> FileResponse:
    clip = _get(clip_id, session, user, write=False)
    path = _upload_root() / clip.voice_file if clip.voice_file else None
    if path is None or not path.is_file():
        raise HTTPException(404, "목소리 파일이 없어요")
    return FileResponse(path, media_type="audio/mp4")
