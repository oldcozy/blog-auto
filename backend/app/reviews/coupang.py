"""쿠팡 주소·키 해석(app/review_agent.py에서 옮김, 2026-12-02).

리뷰 작성 화면 주소·상품 번호 정규식, 후기의 상품 번호(product_id), 연결기가 읽어 온 상품 한 개(SyncItem)로
리뷰 작성 화면 주소와 상품 페이지 주소를 만드는 일(coupang_urls). 서버는 쿠팡 페이지를 읽지 않는다.
이 모듈은 후기의 다른 모듈을 가져오지 않는다.
"""

import re
from datetime import date
from urllib.parse import parse_qs, urlencode, urlsplit

from pydantic import BaseModel, Field

from app import models

SYNC_KEY = re.compile(r"[0-9]{1,30}")  # 쿠팡 completedOrderVendorItemId
COUPANG_REVIEW_URL = re.compile(r"https://my\.coupang\.com/productreview/register\?[^\s<>\"']{1,900}")
COUPANG_PRODUCT_ID = re.compile(r"coupang\.com/vp/products/([0-9]{1,20})")
REVIEW_URL_PRODUCT_ID = re.compile(r"[?&]productId=([0-9]{1,20})(?:&|$)")


def product_id(review: models.ProductReview) -> str:
    """쿠팡 상품 번호(상품 링크 또는 리뷰 작성 화면 주소의 productId). 모르면 빈 값."""
    match = COUPANG_PRODUCT_ID.search(review.product_url or "") or REVIEW_URL_PRODUCT_ID.search(review.review_url or "")
    return match.group(1) if match else ""


class SyncItem(BaseModel):
    key: str = Field(max_length=200)
    product_name: str = Field(default="", max_length=300)
    option_text: str = Field(default="", max_length=300)
    quantity: int | None = Field(default=None, ge=0, le=9999)
    delivered_at: str = Field(default="", max_length=20)
    review_url: str = Field(default="", max_length=1000)
    image_url: str = Field(default="", max_length=1000)
    # 카드의 리뷰 작성 기한·남은 기간(날짜면 YYYY-MM-DD, 아니면 화면 문구). 없으면 빈 값. answers["deadline"]에 둔다
    deadline: str = Field(default="", max_length=60)
    # [리뷰 작성] 버튼 data-reference의 다른 값(2026-11-17). 서버가 review_url·product_url을 만든다(숫자·날짜만 받음)
    product_id: str = Field(default="", max_length=40)
    vendor_item_id: str = Field(default="", max_length=40)
    delivery_date: str = Field(default="", max_length=20)


ITEM_NUMBER = re.compile(r"[0-9]{1,20}")
ISO_DAY = re.compile(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}")


def _query_value(url: str, name: str) -> str:
    values = parse_qs(urlsplit(url).query).get(name) or [""]
    return values[0].strip()


def coupang_urls(key: str, item: SyncItem) -> tuple[str, str]:
    """(review_url, product_url). Aside가 준 리뷰 작성 화면 주소가 있으면 그대로 쓰고, 없으면 data-reference 값
    (completedOrderVendorItemId=key, productId, deliveryDate, vendorItemId)이 모두 맞는 형식일 때만 만든다.
    상품 페이지 주소는 productId만 있으면 만든다(vendorItemId는 있으면 붙인다)."""
    given = item.review_url.strip()
    given = given if COUPANG_REVIEW_URL.fullmatch(given) else ""
    pid = item.product_id.strip() or (_query_value(given, "productId") if given else "")
    vid = item.vendor_item_id.strip() or (_query_value(given, "vendorItemId") if given else "")
    day = item.delivery_date.strip()
    pid = pid if ITEM_NUMBER.fullmatch(pid) else ""
    vid = vid if ITEM_NUMBER.fullmatch(vid) else ""
    try:
        day = day if ISO_DAY.fullmatch(day) and date.fromisoformat(day) else ""
    except ValueError:
        day = ""
    review_url = given
    if not review_url and SYNC_KEY.fullmatch(key) and pid and vid and day:
        review_url = ("https://my.coupang.com/productreview/register?"
                      + urlencode({"completedOrderVendorItemId": key, "productId": pid, "deliveryDate": day, "vendorItemId": vid}))
    product_url = ""
    if pid:
        product_url = f"https://www.coupang.com/vp/products/{pid}" + (f"?vendorItemId={vid}" if vid else "")
    return review_url, product_url
