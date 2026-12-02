"""후기 첨삭 요청 만들기(app/reviews.py에서 옮김, 2026-12-02). 워커(app/worker.py)와 후기 API(api.py)가 쓴다.

다른 구매자 리뷰 본문(peer_texts), 말투·분량 샘플(style_samples), 첨삭 요청 내용(polish_request).
polish_request가 체형 설정 행을 읽으므로 get_settings_row도 여기에 둔다(api.py가 가져다 쓴다).
이 모듈은 api.py를 가져오지 않는다.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models


def get_settings_row(session: Session, owner_id: int) -> models.ReviewSettings | None:
    return session.scalars(select(models.ReviewSettings).where(models.ReviewSettings.owner_id == owner_id)).first()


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
    """첨삭 요청 내용. 상품 정보(판매자 설명 요약), 체형 정보를 쓰는 쇼핑몰(무신사)이면 체형 정보, 말투 샘플(다른 구매자 리뷰 → 블로그 문체 샘플)을 넣는다."""
    from app.ai.reviews import BodyInfo, ReviewRequest, peer_topics
    from app.reviews.rules import rules_for

    source, samples = style_samples(session, review)
    body = None
    if rules_for(review.platform, review.kind).body_info and review.owner_id is not None:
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
