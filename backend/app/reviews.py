"""상품 후기 API(/api/reviews, docs/tasks/product-reviews.md '블로그 담당').

사용자가 초안·사진을 올리면(draft) 첨삭을 요청하고(polishing → 워커 → polished), 전/후를 보고 고친 등록용 글로
승인하면(approved) PC 연결기가 쇼핑몰에 등록한다(posting → posted/failed/needs_review, 연결기 쪽은 review_agent.py).
계정 규칙: 자기 후기만(남의 것은 404). 사진은 업로드와 같은 전처리, 얼굴 가리기는 블로그 사진과 같은 규칙.
"""

import json
import logging
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session, selectinload

from app import models
from app.auth import current_user
from app.config import get_settings
from app.db import get_session
from app.ai.reviews import MUSINSA_SURVEY_DEFAULT, REVIEW_TITLE_MAX, SELLER_VALUES, TIP_MAX
from app.trials.schemas import musinsa_product_url
from app.images import FaceBlurError, InvalidImage, blur_relative, make_blurred, process_image

logger = logging.getLogger("reviews")
router = APIRouter(prefix="/api/reviews", tags=["reviews"])

# 상태(models.REVIEW_STATUSES)
TODO, DRAFT, POLISHING, POLISHED, APPROVED = "todo", "draft", "polishing", "polished", "approved"
POSTING, POSTED, FAILED, NEEDS_REVIEW = "posting", "posted", "failed", "needs_review"
KINDS = ("purchase", "trial")
# 사용자가 글·사진을 고칠 수 있는 상태. 첨삭 중·등록 대기/중·등록 완료에는 막는다(등록 대기는 [등록 취소] 뒤 고친다)
# todo는 쇼핑몰에서 가져온 '작성할 상품'(초안 없음). 초안을 적으면(PATCH) draft가 된다
EDITABLE = (TODO, DRAFT, POLISHED, FAILED, NEEDS_REVIEW)
POLISHABLE = (TODO, DRAFT, POLISHED, FAILED)
APPROVABLE = (DRAFT, POLISHED, FAILED)

MAX_PHOTOS = 10
MAX_PHOTO_BYTES = 25 * 1024 * 1024
DRAFT_MAX = 5000
FINAL_MAX = 3000
MIN_DRAFT_TO_POLISH = 10
ANSWERS_MAX_BYTES = 4000
# 쇼핑몰별 상품 링크 주소(서버는 이 페이지를 읽지 않는다. 다른 사이트 링크를 잘못 붙여 넣는 것만 막는다)
PLATFORM_HOSTS = {"coupang": "coupang.com", "musinsa": "musinsa.com"}

STATUS_LOCKED = {
    POLISHING: "첨삭 중이에요. 끝난 뒤에 고쳐 주세요.",
    APPROVED: "등록 대기 중이에요. [등록 취소]를 누른 뒤 고쳐 주세요.",
    POSTING: "쇼핑몰에 등록하는 중이라 고칠 수 없어요.",
    POSTED: "이미 등록한 후기는 고칠 수 없어요.",
}


def _upload_root() -> Path:
    return Path(get_settings().upload_dir)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- 응답 모양

class ReviewPhotoOut(BaseModel):
    id: int
    position: int
    url: str
    width: int
    height: int
    blur_faces: bool
    original_name: str


class ReviewOut(BaseModel):
    id: int
    platform: str
    kind: str
    trial_id: int | None
    product_url: str
    product_name: str
    option_text: str
    purchased_at: datetime | None
    rating: int | None
    answers: dict
    draft: str
    polished: str
    final_text: str
    title: str
    status: str
    error: str
    # 쇼핑몰에서 가져온 상품(DB 0026): 쇼핑몰 안 고유값, 리뷰 작성 화면 주소, 상품 이미지(외부 주소), 배송일
    source_key: str | None
    review_url: str
    image_url: str
    delivered_at: datetime | None
    # 가져오기 목록(쿠팡 '리뷰 쓸 수 있는 상품')에서 사라진 때(DB 0029). 다시 보이면 비워진다
    missing_since: datetime | None = None
    post_detail: str
    posted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    photos: list[ReviewPhotoOut]
    # 첨삭 말투 샘플로 쓰는 것(상세·첨삭 요청 응답에만): {source: reviews|blog|none, count}
    style_ref: dict | None = None
    # 연결된 체험단(docs/tasks/musinsa-trial-review.md): {id, title, status, source, review_due, review_days_left}
    trial: dict | None = None


def _trial_info(review: models.ProductReview) -> dict | None:
    """연결된 체험단의 머리 표시용 정보. 후기 마감은 무신사가 보여 준 날짜(review_due_at), 없으면 받은 날 + 10일."""
    # 마감 계산은 체험단 카드(TrialOut)와 같은 함수 하나로
    from app.trials.schemas import kst_date, review_due_date

    session = object_session(review)
    if review.trial_id is None or session is None:
        return None
    trial = session.get(models.Trial, review.trial_id)
    if trial is None or trial.owner_id != review.owner_id:
        return None
    due = review_due_date(trial.review_due_at, trial.received_at)
    return {
        "id": trial.id, "title": trial.title, "status": trial.status, "source": trial.source,
        "review_due": due.isoformat() if due else None,
        "review_days_left": (due - kst_date(_now())).days if due else None,
    }


def _out(review: models.ProductReview) -> ReviewOut:
    # claim_token·aside_session(연결기 인증값)은 내보내지 않는다
    return ReviewOut(
        trial=_trial_info(review),
        id=review.id, platform=review.platform, kind=review.kind, trial_id=review.trial_id,
        product_url=review.product_url, product_name=review.product_name, option_text=review.option_text,
        purchased_at=review.purchased_at, rating=review.rating, answers=review.answers or {},
        draft=review.draft, polished=review.polished, final_text=review.final_text, title=review.title,
        status=review.status, error=review.error, source_key=review.source_key, review_url=review.review_url,
        image_url=review.image_url, delivered_at=review.delivered_at, missing_since=review.missing_since,
        post_detail=review.post_detail, posted_at=review.posted_at,
        created_at=review.created_at, updated_at=review.updated_at,
        photos=[
            ReviewPhotoOut(id=p.id, position=p.position, url=f"/api/reviews/{review.id}/photos/{p.id}?b={int(p.blur_faces)}",
                           width=p.width, height=p.height, blur_faces=p.blur_faces, original_name=p.original_name)
            for p in review.photos
        ],
    )


# ---------------------------------------------------------------- 검사

def _check_platform(platform: str) -> str:
    platform = platform.strip()
    if platform not in models.REVIEW_PLATFORMS:
        raise HTTPException(422, "쇼핑몰은 쿠팡이나 무신사만 고를 수 있어요.")
    return platform


def _check_kind(kind: str) -> str:
    kind = kind.strip()
    if kind not in KINDS:
        raise HTTPException(422, "후기 종류가 올바르지 않아요.")
    return kind


def _check_url(url: str, platform: str) -> str:
    url = url.strip()
    if not url:
        return ""
    if len(url) > 1000:
        raise HTTPException(422, "상품 링크가 너무 길어요.")
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    domain = PLATFORM_HOSTS[platform]
    if parsed.scheme not in ("http", "https") or not (host == domain or host.endswith("." + domain)):
        name = "쿠팡" if platform == "coupang" else "무신사"
        raise HTTPException(422, f"{name} 상품 링크를 붙여 넣어 주세요.")
    return url


def _check_rating(rating: int | None) -> int | None:
    if rating is None:
        return None
    if not 1 <= rating <= 5:
        raise HTTPException(422, "별점은 1~5 사이로 골라 주세요.")
    return rating


def _check_answers(answers) -> dict:
    """answers: {seller: up|down, usage_period: str, checks: [str], size_fit: str, recommend_for: str}.

    값은 글자나 글자 목록만. seller(쿠팡 판매자 만족도)는 up/down만, 없으면 연결기가 건드리지 않는다.
    """
    if answers is None:
        return {}
    if not isinstance(answers, dict):
        raise HTTPException(422, "문항 답 형식이 올바르지 않아요.")
    clean: dict = {}
    for key, value in answers.items():
        if not isinstance(key, str) or len(key) > 40:
            raise HTTPException(422, "문항 답 형식이 올바르지 않아요.")
        if key == "survey":
            value = _check_survey(value)
        elif isinstance(value, list):
            if not all(isinstance(item, str) for item in value):
                raise HTTPException(422, "문항 답 형식이 올바르지 않아요.")
            value = [item.strip() for item in value if item.strip()]
        elif isinstance(value, str):
            value = value.strip()
        elif value is not None:
            raise HTTPException(422, "문항 답 형식이 올바르지 않아요.")
        if value:
            clean[key] = value
    if len(clean.get("tip", "")) > TIP_MAX:
        raise HTTPException(422, f"나만의 팁은 {TIP_MAX}자까지 쓸 수 있어요.")
    if "seller" in clean and clean["seller"] not in SELLER_VALUES:
        raise HTTPException(422, "판매자 만족도는 좋아요나 싫어요만 고를 수 있어요.")
    if len(json.dumps(clean, ensure_ascii=False).encode()) > ANSWERS_MAX_BYTES:
        raise HTTPException(422, "문항 답이 너무 길어요.")
    return clean


SURVEY_MAX_ITEMS = 6
SURVEY_TEXT_KEYS = {"key": 40, "question": 200, "left": 40, "right": 40}


def _check_survey(value) -> list[dict]:
    """무신사 만족도: [{key, question, left, right, step?}]. step은 1(왼쪽 끝)~5(오른쪽 끝), 안 골랐으면 없음."""
    if not isinstance(value, list) or len(value) > SURVEY_MAX_ITEMS:
        raise HTTPException(422, "만족도 형식이 올바르지 않아요.")
    out = []
    for item in value:
        if not isinstance(item, dict) or set(item) - {*SURVEY_TEXT_KEYS, "step"}:
            raise HTTPException(422, "만족도 형식이 올바르지 않아요.")
        clean = {}
        for name, limit in SURVEY_TEXT_KEYS.items():
            text = item.get(name)
            if not isinstance(text, str) or not text.strip() or len(text.strip()) > limit:
                raise HTTPException(422, "만족도 형식이 올바르지 않아요.")
            clean[name] = text.strip()
        step = item.get("step")
        if step is not None:
            if isinstance(step, bool) or not isinstance(step, int) or not 1 <= step <= 5:
                raise HTTPException(422, "만족도는 5칸 중 하나를 골라 주세요.")
            clean["step"] = step
        out.append(clean)
    return out


def _parse_answers(text: str) -> dict:
    if not text.strip():
        return {}
    try:
        return _check_answers(json.loads(text))
    except ValueError:
        raise HTTPException(422, "문항 답 형식이 올바르지 않아요.")


def _check_date(value: str) -> datetime | None:
    value = value.strip()
    if not value:
        return None
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(422, "구매일은 2026-11-17처럼 적어 주세요.")


def _check_len(value: str, limit: int, name: str) -> str:
    value = value.strip()
    if len(value) > limit:
        raise HTTPException(422, f"{name}은(는) {limit}자까지 쓸 수 있어요.")
    return value


def _blur_flags(flags: list[str] | None, count: int) -> list[bool]:
    flags = flags if flags is not None else ["0"] * count
    if len(flags) != count or any(flag.strip() not in ("0", "1") for flag in flags):
        raise HTTPException(422, "얼굴 가리기 값이 사진 수와 맞지 않아요.")
    return [flag.strip() == "1" for flag in flags]


# ---------------------------------------------------------------- 읽기 도우미

def _get(review_id: int, session: Session, user: models.User, *, lock: bool = False) -> models.ProductReview:
    review = session.get(models.ProductReview, review_id, with_for_update=lock)
    if review is None or review.owner_id != user.id:
        raise HTTPException(404, "후기를 찾을 수 없어요.")
    return review


def _editable(review: models.ProductReview) -> None:
    if review.status not in EDITABLE:
        raise HTTPException(409, STATUS_LOCKED.get(review.status, "지금은 고칠 수 없어요."))


def photo_path(photo: models.ProductReviewPhoto, upload_root: Path | None = None) -> Path:
    """보여 주거나 쓸 후기 사진 파일. 얼굴 가리기가 켜져 있으면 모자이크 파일(없으면 이때 만든다, 원본이 새지 않게).

    연결기 사진 내려받기(review_agent)와 첨삭 워커도 이 함수를 쓴다.
    """
    root = upload_root or _upload_root()
    if not photo.blur_faces:
        return root / photo.filename
    dest = root / blur_relative(photo.filename)
    if not dest.is_file():
        make_blurred(root / photo.filename, dest)
    return dest


def _save_photos(review: models.ProductReview, uploads: list[UploadFile], blur: list[bool]) -> None:
    """사진을 전처리해 reviews/<후기 id>/<번호>.jpg로 저장하고 행을 더한다."""
    if len(review.photos) + len(uploads) > MAX_PHOTOS:
        raise HTTPException(422, f"사진은 {MAX_PHOTOS}장까지 넣을 수 있어요.")
    root = _upload_root()
    used = {p.filename for p in review.photos}
    next_position = max((p.position for p in review.photos), default=0) + 1
    number = 1
    for upload, flag in zip(uploads, blur):
        data = upload.file.read(MAX_PHOTO_BYTES + 1)
        if len(data) > MAX_PHOTO_BYTES:
            raise HTTPException(413, f"{upload.filename}: 사진 한 장은 25MB까지 올릴 수 있어요.")
        while f"reviews/{review.id}/{number}.jpg" in used or (root / f"reviews/{review.id}/{number}.jpg").exists():
            number += 1
        relative = f"reviews/{review.id}/{number}.jpg"
        used.add(relative)
        try:
            width, height = process_image(data, root / relative, get_settings().max_image_px)
        except InvalidImage:
            raise HTTPException(400, f"{upload.filename}: 이미지 파일이 아니거나 열 수 없어요.")
        photo = models.ProductReviewPhoto(position=next_position, filename=relative,
                                          original_name=(upload.filename or "")[:300],
                                          width=width, height=height, blur_faces=flag)
        review.photos.append(photo)
        next_position += 1
        if flag:
            try:
                photo_path(photo, root)
            except FaceBlurError:
                logger.exception("face blur failed", extra={"job_id": f"review-{review.id}", "stage": "upload"})


def _renumber(review: models.ProductReview) -> None:
    for position, photo in enumerate(sorted(review.photos, key=lambda p: p.position), start=1):
        photo.position = position


# ---------------------------------------------------------------- 체형 설정

class ReviewSettingsIn(BaseModel):
    height_cm: int | None = Field(default=None, ge=100, le=230)
    weight_kg: int | None = Field(default=None, ge=25, le=200)
    usual_size: str = Field(default="", max_length=200)
    # 쿠팡 리뷰 상품 하루 한 번 자동 가져오기(DB 0029). 보내지 않으면 그대로 둔다
    auto_sync: bool | None = None


class ReviewSettingsOut(BaseModel):
    height_cm: int | None = None
    weight_kg: int | None = None
    usual_size: str = ""
    auto_sync: bool = True
    daily_sync_hour: int = 10  # 자동 가져오기 시각(한국 시간, 화면 안내용. 값은 review_agent.DAILY_SYNC_HOUR)


def _settings_out(row: models.ReviewSettings | None) -> ReviewSettingsOut:
    from app.review_agent import DAILY_SYNC_HOUR

    if row is None:
        return ReviewSettingsOut(daily_sync_hour=DAILY_SYNC_HOUR)
    return ReviewSettingsOut(height_cm=row.height_cm, weight_kg=row.weight_kg, usual_size=row.usual_size,
                             auto_sync=True if row.auto_sync is None else bool(row.auto_sync),
                             daily_sync_hour=DAILY_SYNC_HOUR)


def get_settings_row(session: Session, owner_id: int) -> models.ReviewSettings | None:
    return session.scalars(select(models.ReviewSettings).where(models.ReviewSettings.owner_id == owner_id)).first()


@router.get("/settings", response_model=ReviewSettingsOut)
def read_settings(session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    return _settings_out(get_settings_row(session, user.id))


@router.put("/settings", response_model=ReviewSettingsOut)
def save_settings(body: ReviewSettingsIn, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)):
    row = get_settings_row(session, user.id)
    if row is None:
        row = models.ReviewSettings(owner_id=user.id)
        session.add(row)
    row.height_cm, row.weight_kg, row.usual_size = body.height_cm, body.weight_kg, body.usual_size.strip()
    if body.auto_sync is not None:
        row.auto_sync = body.auto_sync
    elif row.auto_sync is None:
        row.auto_sync = True
    session.commit()
    return _settings_out(row)


# ---------------------------------------------------------------- 목록·만들기·읽기

@router.get("", response_model=list[ReviewOut])
def list_reviews(status: str = "", session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)):
    """내 후기 목록(최근 것부터). status는 쉼표로 여러 개(예: approved,posting)."""
    query = (select(models.ProductReview).options(selectinload(models.ProductReview.photos))
             .where(models.ProductReview.owner_id == user.id)
             .order_by(models.ProductReview.id.desc()))
    wanted = [s.strip() for s in status.split(",") if s.strip()]
    if wanted:
        if any(s not in models.REVIEW_STATUSES for s in wanted):
            raise HTTPException(422, "알 수 없는 상태예요.")
        query = query.where(models.ProductReview.status.in_(wanted))
    return [_out(review) for review in session.scalars(query)]


@router.post("", status_code=201, response_model=ReviewOut)
def create_review(
    platform: str = Form("coupang"),
    kind: str = Form("purchase"),
    product_url: str = Form(""),
    product_name: str = Form(""),
    option_text: str = Form(""),
    purchased_at: str = Form(""),
    rating: int | None = Form(None),
    answers: str = Form(""),
    draft: str = Form(""),
    trial_id: int | None = Form(None),
    photos: list[UploadFile] | None = File(None),
    photo_blur: list[str] | None = Form(None),
    session: Session = Depends(get_session), user: models.User = Depends(current_user),
):
    platform = _check_platform(platform)
    kind = _check_kind(kind)
    uploads = photos or []
    if len(uploads) > MAX_PHOTOS:
        raise HTTPException(422, f"사진은 {MAX_PHOTOS}장까지 넣을 수 있어요.")
    blur = _blur_flags(photo_blur, len(uploads))
    if trial_id is not None:
        trial = session.get(models.Trial, trial_id)
        if trial is None or trial.owner_id != user.id:
            raise HTTPException(404, "체험단을 찾지 못했어요.")
    review = models.ProductReview(
        owner_id=user.id, platform=platform, kind=kind, trial_id=trial_id,
        product_url=_check_url(product_url, platform),
        product_name=_check_len(product_name, 300, "상품명"),
        option_text=_check_len(option_text, 300, "옵션"),
        purchased_at=_check_date(purchased_at),
        rating=_check_rating(rating),
        answers=_parse_answers(answers),
        draft=_check_len(draft, DRAFT_MAX, "초안"),
        status=DRAFT,
    )
    session.add(review)
    session.flush()
    try:
        _save_photos(review, uploads, blur)
        session.commit()
    except BaseException:
        session.rollback()
        shutil.rmtree(_upload_root() / "reviews" / str(review.id), ignore_errors=True)
        raise
    session.refresh(review)
    logger.info("review created", extra={"job_id": f"review-{review.id}", "stage": "upload"})
    return _with_style_ref(session, review)


class FromTrialOut(BaseModel):
    review: ReviewOut
    created: bool


def first_option(options: str) -> str:
    """체험단 options(자유 형식, 우선순위 순)의 첫 옵션. 예: 'M/95, 없으면 L/100' → 'M/95', 'BLACK(39) / 055' → 그대로.
    무신사 옵션 안에 '/'가 들어가므로 '/'에서는 자르지 않는다. 줄바꿈·쉼표·'없으면'·'→'·'>'에서만 자른다."""
    for part in re.split(r"[\n,>→]|없으면", options or ""):
        part = re.sub(r"^\s*(?:\d{1,2}\s*순위\s*[:.)]?\s*|\d{1,2}[.)]\s+|[-·*•]\s*)", "", part)  # 앞 '1순위:'·번호·글머리표
        part = " ".join(part.split())
        if part:
            return part[:300]
    return ""


def _trial_defaults(trial: models.Trial) -> dict[str, str]:
    """체험단에서 채울 상품 칸: 상품 주소(썸네일 경로의 상품 번호), 상품명(체험단 제목), 옵션(첫 옵션)."""
    return {"product_url": musinsa_product_url(trial.image_url),
            "product_name": (trial.title or "").strip()[:300],
            "option_text": first_option(trial.options)}


def _fill_blanks(review: models.ProductReview, trial: models.Trial) -> bool:
    """이미 연결된 후기의 빈 상품 칸만 체험단 값으로 채운다. 등록 중·등록 완료는 그대로, 사용자가 적은 값은 덮지 않는다."""
    if review.status in (POSTING, POSTED) or (review.status == APPROVED and review.claim_token):
        return False
    changed = False
    for key, value in _trial_defaults(trial).items():
        if value and not (getattr(review, key) or "").strip():
            setattr(review, key, value)
            changed = True
    return changed


@router.post("/from-trial/{trial_id}", response_model=FromTrialOut)
def from_trial(trial_id: int, response: Response, session: Session = Depends(get_session),
               user: models.User = Depends(current_user)):
    """체험단 카드의 [무신사 후기 쓰기](docs/tasks/musinsa-trial-review.md '후기 담당' 1).
    그 체험단에 연결된 후기가 있으면 가장 최근 것(200, created false), 없으면 무신사 체험단 후기를 새로 만든다(201)."""
    trial = session.get(models.Trial, trial_id, with_for_update=True)
    if trial is None or trial.owner_id != user.id:
        raise HTTPException(404, "체험단을 찾지 못했어요.")
    if trial.source != models.TRIAL_SOURCE_MUSINSA:
        raise HTTPException(409, "무신사 체험단만 앱에서 무신사 후기를 쓸 수 있어요.")
    existing = session.scalars(
        select(models.ProductReview).where(models.ProductReview.owner_id == user.id,
                                           models.ProductReview.trial_id == trial.id)
        .order_by(models.ProductReview.id.desc())
    ).first()
    if existing is not None:
        if _fill_blanks(existing, trial):
            session.flush()
        session.commit()  # 잠금 풀기
        session.refresh(existing)
        response.status_code = 200
        return FromTrialOut(review=_with_style_ref(session, existing), created=False)
    review = models.ProductReview(
        owner_id=user.id, platform="musinsa", kind="trial", trial_id=trial.id,
        **_trial_defaults(trial),
        answers={"survey": [dict(item) for item in MUSINSA_SURVEY_DEFAULT]}, draft="", status=TODO,
    )
    session.add(review)
    session.commit()
    session.refresh(review)
    logger.info("review created from trial", extra={"job_id": f"review-{review.id}", "stage": "from_trial"})
    response.status_code = 201
    return FromTrialOut(review=_with_style_ref(session, review), created=True)


@router.get("/{review_id}", response_model=ReviewOut)
def get_review(review_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    return _with_style_ref(session, _get(review_id, session, user))


def _with_style_ref(session: Session, review: models.ProductReview) -> ReviewOut:
    from app.ai.reviews import peer_topics

    out = _out(review)
    source, samples = style_samples(session, review)
    peers = peer_texts(review)
    # count: 참고하는 샘플 수, peer_count: 읽어 온 다른 구매자 리뷰 수, topics: 그 리뷰에 자주 나오는 항목(짧은 초안 질문용),
    # product_info: 상품 페이지에서 읽은 판매자 설명 요약(DB 0028, 상세에서 접어 보여 줌), peer_read_at: 상품 페이지를 읽은 때
    read_at = getattr(review, "peer_reviews_at", None)
    out.style_ref = {"source": source or "none", "count": len(samples), "peer_count": len(peers),
                     "topics": peer_topics(peers), "peer_read_at": read_at.isoformat() if read_at else None,
                     "product_info": getattr(review, "product_info", "") or ""}
    return out


@router.post("/{review_id}/peers/refresh")
def refresh_peers(review_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    """[다른 구매자 리뷰 다시 읽기]: 이 후기를 '아직 안 읽음'으로 되돌리고 쿠팡 가져오기를 시작한다(DB 변경 없음).
    가져오기 작업이 목록을 읽은 뒤 이 상품의 베스트 리뷰를 다시 읽는다. 이미 가져오는 중이면 다음 가져오기 때 읽는다."""
    from app import review_agent

    review = _get(review_id, session, user, lock=True)
    if review.platform != "coupang":
        raise HTTPException(422, "다른 구매자 리뷰는 쿠팡 후기만 읽을 수 있어요.")
    if review.status not in review_agent.PEER_STATUSES:
        raise HTTPException(409, "등록 전(작성할 상품·작성 중·확인 대기) 후기만 다시 읽을 수 있어요.")
    if not review_agent.product_id(review):
        raise HTTPException(422, "상품 링크(coupang.com/vp/products/…)를 넣어야 다른 구매자 리뷰를 읽을 수 있어요.")
    review.peer_reviews_at = None
    review.updated_at = _now()  # 다음 가져오기에서 맨 앞에 읽는다
    session.commit()
    started, message = True, "쿠팡 가져오기를 시작했어요. 목록을 읽은 뒤 이 상품의 다른 구매자 리뷰를 읽어요."
    try:
        review_agent.start_sync(None, session, user)
    except HTTPException as exc:
        started, message = False, (f"{exc.detail}. 그 작업에서 이 상품도 읽어요(이미 다른 구매자 리뷰를 읽는 중이면 끝난 뒤 다시 눌러 주세요)."
                                   if exc.status_code == 409 else str(exc.detail))
    session.refresh(review)
    return {"review": _with_style_ref(session, review), "started": started, "message": message}


class ReviewUpdate(BaseModel):
    platform: str | None = None
    kind: str | None = None
    product_url: str | None = Field(default=None, max_length=1000)
    product_name: str | None = Field(default=None, max_length=300)
    option_text: str | None = Field(default=None, max_length=300)
    purchased_at: str | None = None  # "YYYY-MM-DD", 빈 값이면 지움
    rating: int | None = None
    clear_rating: bool = False
    answers: dict | None = None
    draft: str | None = Field(default=None, max_length=DRAFT_MAX)
    final_text: str | None = Field(default=None, max_length=FINAL_MAX)
    title: str | None = Field(default=None, max_length=REVIEW_TITLE_MAX)


@router.patch("/{review_id}", response_model=ReviewOut)
def update_review(review_id: int, changes: ReviewUpdate, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)):
    """고치기. 첨삭 중·등록 대기/중·등록 완료에는 409."""
    review = _get(review_id, session, user, lock=True)
    _editable(review)
    platform = _check_platform(changes.platform) if changes.platform is not None else review.platform
    if changes.platform is not None:
        review.platform = platform
    if changes.kind is not None:
        review.kind = _check_kind(changes.kind)
    if changes.product_url is not None or changes.platform is not None:
        review.product_url = _check_url(
            changes.product_url if changes.product_url is not None else review.product_url, platform
        )
    if changes.product_name is not None:
        review.product_name = changes.product_name.strip()
    if changes.option_text is not None:
        review.option_text = changes.option_text.strip()
    if changes.purchased_at is not None:
        review.purchased_at = _check_date(changes.purchased_at)
    if changes.clear_rating:
        review.rating = None
    elif changes.rating is not None:
        review.rating = _check_rating(changes.rating)
    if changes.answers is not None:
        review.answers = _check_answers(changes.answers)
    if changes.draft is not None:
        review.draft = changes.draft.strip()
        if review.status == TODO and review.draft:
            review.status = DRAFT  # 가져온 상품에 초안을 적으면 '작성 중'으로
    if changes.final_text is not None:
        review.final_text = changes.final_text.strip()
    if changes.title is not None:
        review.title = changes.title.strip()
    session.commit()
    session.refresh(review)
    return _with_style_ref(session, review)


@router.delete("/{review_id}", status_code=204)
def delete_review(review_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    review = _get(review_id, session, user, lock=True)
    if review.status == POSTING or (review.status == APPROVED and review.claim_token):
        raise HTTPException(409, "쇼핑몰에 등록하는 중이라 지울 수 없어요. 끝난 뒤에 지워 주세요.")
    session.delete(review)
    session.commit()
    shutil.rmtree(_upload_root() / "reviews" / str(review_id), ignore_errors=True)


# ---------------------------------------------------------------- 첨삭·등록 흐름

@router.post("/{review_id}/polish", response_model=ReviewOut)
def polish(review_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    """첨삭 요청. 워커가 첨삭해 polished로 바꾼다(실패면 failed + error, 초안은 그대로)."""
    review = _get(review_id, session, user, lock=True)
    if review.status not in POLISHABLE:
        raise HTTPException(409, STATUS_LOCKED.get(review.status, "지금은 첨삭할 수 없어요."))
    if len(review.draft.strip()) < MIN_DRAFT_TO_POLISH:
        raise HTTPException(422, f"초안을 {MIN_DRAFT_TO_POLISH}자 이상 적어 주세요.")
    review.status = POLISHING
    review.error = ""
    session.commit()
    session.refresh(review)
    logger.info("review polish queued", extra={"job_id": f"review-{review.id}", "stage": "polish"})
    return _with_style_ref(session, review)


class ApproveIn(BaseModel):
    final_text: str = Field(min_length=1, max_length=FINAL_MAX)
    title: str | None = Field(default=None, max_length=REVIEW_TITLE_MAX)


@router.post("/{review_id}/approve", response_model=ReviewOut)
def approve(review_id: int, body: ApproveIn, session: Session = Depends(get_session),
            user: models.User = Depends(current_user)):
    """[이대로 등록]: 등록용 글을 확정하고 등록 대기(approved)로. PC 연결기가 가장 오래된 것부터 등록한다.
    연결기가 등록할 줄 아는 쇼핑몰(쿠팡)만. 무신사는 [직접 등록했어요](/manual-posted)로 끝낸다(BACKLOG R2).
    쿠팡은 별점이 필수다(없으면 Aside가 작성 화면에서 멈춰 헛돈다, BACKLOG R3)."""
    from app.review_agent import PLATFORMS as AGENT_PLATFORMS

    review = _get(review_id, session, user, lock=True)
    if review.status not in APPROVABLE:
        raise HTTPException(409, STATUS_LOCKED.get(review.status, "지금은 등록할 수 없어요."))
    if review.platform not in AGENT_PLATFORMS:
        raise HTTPException(409, MANUAL_ONLY_MESSAGE)
    if review.rating is None:
        raise HTTPException(422, "별점을 골라 주세요. 쿠팡은 별점이 있어야 등록할 수 있어요.")
    text = body.final_text.strip()
    if not text:
        raise HTTPException(422, "등록할 글을 적어 주세요.")
    review.final_text = text
    if body.title is not None:
        review.title = body.title.strip()
    review.status = APPROVED
    review.error = ""
    review.claim_token = ""
    review.claimed_at = None
    session.commit()
    session.refresh(review)
    logger.info("review approved", extra={"job_id": f"review-{review.id}", "stage": "approve"})
    return _with_style_ref(session, review)


MANUAL_ONLY_MESSAGE = "무신사 후기는 아직 앱이 대신 올리지 못해요. 등록할 글을 복사해 무신사에 직접 올린 뒤 [직접 등록했어요]를 눌러 주세요."


@router.post("/{review_id}/manual-posted", response_model=ReviewOut)
def manual_posted(review_id: int, body: ApproveIn, session: Session = Depends(get_session),
                  user: models.User = Depends(current_user)):
    """[직접 등록했어요]: 사용자가 쇼핑몰에 직접 올렸다. 등록용 글을 확정하고 등록됨(posted)으로(연결기는 손대지 않는다)."""
    review = _get(review_id, session, user, lock=True)
    if review.status not in APPROVABLE:
        raise HTTPException(409, STATUS_LOCKED.get(review.status, "지금은 등록됨으로 바꿀 수 없어요."))
    text = body.final_text.strip()
    if not text:
        raise HTTPException(422, "등록할 글을 적어 주세요.")
    review.final_text = text
    if body.title is not None:
        review.title = body.title.strip()
    review.status, review.error, review.posted_at = POSTED, "", _now()
    review.post_detail = "사용자가 쇼핑몰에 직접 등록함"
    _mark_trial_posted(session, review)
    session.commit()
    session.refresh(review)
    logger.info("review posted manually", extra={"job_id": f"review-{review.id}", "stage": "manual_posted"})
    return _with_style_ref(session, review)


def _mark_trial_posted(session: Session, review: models.ProductReview) -> None:
    """연결된 체험단이 선정·받음이면 '글 씀'(posted)으로. 이미 posted거나 다른 상태면 그대로."""
    if review.trial_id is None:
        return
    trial = session.get(models.Trial, review.trial_id, with_for_update=True)
    if trial is None or trial.owner_id != review.owner_id:
        return
    if trial.status in (models.TRIAL_SELECTED, models.TRIAL_RECEIVED):
        trial.status = models.TRIAL_POSTED
        logger.info("trial marked posted by review", extra={"job_id": f"review-{review.id}", "stage": "manual_posted"})


@router.post("/{review_id}/cancel", response_model=ReviewOut)
def cancel(review_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    """취소. 첨삭 중이면 첨삭을 멈추고(첨삭본이 있으면 확인 대기, 없으면 작성 중으로), 등록 대기(approved)이고
    연결기가 아직 가져가지 않았으면 확인 대기(polished)로 돌린다. 워커가 늦게 끝낸 첨삭 결과는 버린다."""
    review = _get(review_id, session, user, lock=True)
    if review.status == POLISHING:
        review.status = POLISHED if review.polished.strip() else DRAFT
        session.commit()
        session.refresh(review)
        return _out(review)
    if review.status != APPROVED or review.claim_token:
        raise HTTPException(409, "이미 등록을 시작해서 취소할 수 없어요." if review.status in (APPROVED, POSTING)
                            else "첨삭 중이거나 등록 대기 중인 후기만 취소할 수 있어요.")
    review.status = POLISHED
    session.commit()
    session.refresh(review)
    return _with_style_ref(session, review)


class ResolveIn(BaseModel):
    posted: bool


@router.post("/{review_id}/resolve", response_model=ReviewOut)
def resolve(review_id: int, body: ResolveIn, session: Session = Depends(get_session),
            user: models.User = Depends(current_user)):
    """확인 필요(needs_review): 사용자가 쇼핑몰에서 직접 보고 '등록됨'이면 posted, '안 됨'이면 확인 대기(polished)로."""
    review = _get(review_id, session, user, lock=True)
    if review.status != NEEDS_REVIEW:
        raise HTTPException(409, "확인이 필요한 후기만 정리할 수 있어요.")
    if body.posted:
        review.status = POSTED
        review.posted_at = review.posted_at or _now()
        review.post_detail = (review.post_detail + "\n사용자가 쇼핑몰에서 등록된 것을 확인함").strip()
    else:
        review.status = POLISHED
        review.post_detail = (review.post_detail + "\n사용자가 등록 안 된 것을 확인함").strip()
    session.commit()
    session.refresh(review)
    return _with_style_ref(session, review)


# ---------------------------------------------------------------- 사진

@router.get("/{review_id}/photos/{photo_id}")
def get_photo(review_id: int, photo_id: int, session: Session = Depends(get_session),
              user: models.User = Depends(current_user)) -> FileResponse:
    review = _get(review_id, session, user)
    photo = next((p for p in review.photos if p.id == photo_id), None)
    if photo is None or not (_upload_root() / photo.filename).is_file():
        raise HTTPException(404, "사진을 찾을 수 없어요.")
    try:
        path = photo_path(photo)
    except FaceBlurError as exc:
        raise HTTPException(500, str(exc)) from exc
    return FileResponse(path, media_type="image/jpeg")


@router.post("/{review_id}/photos", response_model=ReviewOut)
def add_photos(review_id: int, photos: list[UploadFile] = File(...), photo_blur: list[str] | None = Form(None),
               session: Session = Depends(get_session), user: models.User = Depends(current_user)):
    review = _get(review_id, session, user, lock=True)
    _editable(review)
    _save_photos(review, photos, _blur_flags(photo_blur, len(photos)))
    session.commit()
    session.refresh(review)
    return _with_style_ref(session, review)


@router.delete("/{review_id}/photos/{photo_id}", response_model=ReviewOut)
def remove_photo(review_id: int, photo_id: int, session: Session = Depends(get_session),
                 user: models.User = Depends(current_user)):
    review = _get(review_id, session, user, lock=True)
    _editable(review)
    photo = next((p for p in review.photos if p.id == photo_id), None)
    if photo is None:
        raise HTTPException(404, "사진을 찾을 수 없어요.")
    files = [_upload_root() / photo.filename, _upload_root() / blur_relative(photo.filename)]
    review.photos.remove(photo)
    _renumber(review)
    session.commit()
    for path in files:
        path.unlink(missing_ok=True)
    session.refresh(review)
    return _with_style_ref(session, review)


class PhotoOrderIn(BaseModel):
    photo_ids: list[int]


@router.put("/{review_id}/photos/order", response_model=ReviewOut)
def reorder_photos(review_id: int, body: PhotoOrderIn, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)):
    review = _get(review_id, session, user, lock=True)
    _editable(review)
    by_id = {p.id: p for p in review.photos}
    if sorted(body.photo_ids) != sorted(by_id):
        raise HTTPException(422, "이 후기의 사진을 빠짐없이 한 번씩 보내 주세요.")
    for position, photo_id in enumerate(body.photo_ids, start=1):
        by_id[photo_id].position = position
    session.commit()
    session.refresh(review)
    return _with_style_ref(session, review)


class PhotoBlurIn(BaseModel):
    blur_faces: bool


@router.patch("/{review_id}/photos/{photo_id}", response_model=ReviewOut)
def set_photo_blur(review_id: int, photo_id: int, body: PhotoBlurIn, session: Session = Depends(get_session),
                   user: models.User = Depends(current_user)):
    review = _get(review_id, session, user, lock=True)
    _editable(review)
    photo = next((p for p in review.photos if p.id == photo_id), None)
    if photo is None:
        raise HTTPException(404, "사진을 찾을 수 없어요.")
    photo.blur_faces = body.blur_faces
    if body.blur_faces:
        try:
            photo_path(photo)
        except FaceBlurError as exc:
            raise HTTPException(500, str(exc)) from exc
    session.commit()
    session.refresh(review)
    return _with_style_ref(session, review)


# ---------------------------------------------------------------- 워커가 쓰는 도우미

def peer_texts(review: models.ProductReview, with_option: bool = False) -> list[str]:
    """이 상품의 다른 구매자 리뷰 본문(DB 0027 peer_reviews [{rating, text, option?}], 연결기가 채움).
    글이 없는 리뷰(사진형 리뷰 등)는 뺀다. with_option이면 머리에 구매 옵션도 붙인다(첨삭 샘플용: 여러 기종·색·사이즈
    공통 상품에서 다른 옵션 리뷰를 구분하게, 2026-11-18 Aside 메모). 자주 나오는 항목 세기에는 옵션을 넣지 않는다.
    칸이 아직 없는 DB에서도 동작하게 getattr로 읽는다."""
    out = []
    for item in getattr(review, "peer_reviews", None) or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        rating = item.get("rating")
        head = [f"별 {rating}"] if isinstance(rating, int) and 1 <= rating <= 5 else []
        option = " ".join(str(item.get("option") or "").split())
        if with_option and option:
            head.append(f"옵션: {option}")
        out.append(f"({' · '.join(head)}) {text}" if head else text)
    return out


def style_samples(session: Session, review: models.ProductReview) -> tuple[str, list[str]]:
    """첨삭 말투·분량 샘플: (출처, 글 목록). 이 상품의 다른 구매자 리뷰(본문 긴 것부터) → 없으면 작업 주인의
    블로그 문체 샘플 → 둘 다 없으면 ("", [])."""
    from app.ai.reviews import STYLE_SOURCE_BLOG, STYLE_SOURCE_PEERS, style_sample_texts

    texts = style_sample_texts(sorted(peer_texts(review, with_option=True), key=len, reverse=True))
    if texts:
        return STYLE_SOURCE_PEERS, texts
    if review.owner_id is None:
        return "", []
    blog = session.scalars(
        select(models.StyleSample.body).where(models.StyleSample.owner_id == review.owner_id)
        .order_by(models.StyleSample.id)
    ).all()
    texts = style_sample_texts(list(blog))
    return (STYLE_SOURCE_BLOG, texts) if texts else ("", [])


def polish_request(session: Session, review: models.ProductReview):
    """첨삭 요청 내용. 상품 정보(판매자 설명 요약), 무신사면 체형 정보, 말투 샘플(다른 구매자 리뷰 → 블로그 문체 샘플)을 넣는다."""
    from app.ai.reviews import BodyInfo, ReviewRequest, peer_topics

    source, samples = style_samples(session, review)
    body = None
    if review.platform == "musinsa" and review.owner_id is not None:
        row = get_settings_row(session, review.owner_id)
        if row is not None:
            body = BodyInfo(height_cm=row.height_cm, weight_kg=row.weight_kg, usual_size=row.usual_size)
    return ReviewRequest(
        platform=review.platform, kind=review.kind, draft=review.draft, product_name=review.product_name,
        option_text=review.option_text, rating=review.rating, answers=dict(review.answers or {}),
        photo_count=len(review.photos), body=body,
        style_source=source, style_samples=samples, peer_topics=peer_topics(peer_texts(review)),
        product_info=getattr(review, "product_info", "") or "",
    )
