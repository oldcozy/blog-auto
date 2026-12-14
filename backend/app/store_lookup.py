"""가게 찾기(2026-12-14, 이슈 #34): 네이버 검색 API(공식 지역검색)와 플레이스 글자 붙여 넣어 나누기.

네이버 페이지를 읽지 않는다(CLAUDE.md "발행 방식": 자동화·비공식 API 금지). 사용자가 직접 복사해 붙여 넣은 글자만 규칙으로 나눈다(AI 호출 없음).
글자에 없는 값은 만들지 않는다.
"""
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

LOCAL_URL = "https://openapi.naver.com/v1/search/local.json"
MAX_RESULTS = 5
TIMEOUT_SECONDS = 5
MAX_PASTE_CHARS = 20000


class LookupError_(Exception):
    """네이버 검색을 못 했다(사용자에게 보일 문구)."""


_TAG = re.compile(r"<[^>]*>")
_SPACE = re.compile(r"\s+")


def clean_text(value: object) -> str:
    """태그와 HTML 엔티티를 없애고 공백을 정리한다."""
    text = html.unescape(_TAG.sub("", str(value or "")))
    text = html.unescape(text)  # &amp;lt; 처럼 두 겹으로 온 것
    return _SPACE.sub(" ", _TAG.sub("", text)).strip()


def _place(item: dict) -> dict:
    return {
        "name": clean_text(item.get("title")),
        "category": clean_text(item.get("category")),
        "address": clean_text(item.get("roadAddress")) or clean_text(item.get("address")),
        "phone": clean_text(item.get("telephone")),
        "link": clean_text(item.get("link")),
    }


def search_places(query: str, client_id: str, client_secret: str) -> list[dict]:
    """공식 지역검색 API로 가게 후보를 최대 5곳 찾는다."""
    url = f"{LOCAL_URL}?{urllib.parse.urlencode({'query': query, 'display': MAX_RESULTS})}"
    request = urllib.request.Request(
        url, headers={"X-Naver-Client-Id": client_id, "X-Naver-Client-Secret": client_secret}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        raise LookupError_("네이버 검색에 연결하지 못했어요. 잠시 뒤 다시 해 보세요") from None
    items = data.get("items") if isinstance(data, dict) else None
    places = [_place(item) for item in (items or [])[:MAX_RESULTS] if isinstance(item, dict)]
    return [place for place in places if place["name"]]


# ---- 붙여 넣은 글자 나누기 ----

_PRICE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d{3,6})\s*원")
_TIME = re.compile(r"\d{1,2}\s*:\s*\d{2}")
_BULLET = re.compile(r"^[\s\-–•·*▪■●○▶▷※✔✓]+")
_LABELS = ("영업시간", "영업 시간", "운영시간", "운영 시간", "영업", "주차", "오시는 길", "오시는길", "찾아가는 길", "찾아오는 길", "길안내", "교통")
_HOURS_START = ("영업시간", "영업 시간", "운영시간", "운영 시간", "영업 중", "영업중", "영업 종료", "브레이크", "라스트오더", "라스트 오더", "휴무", "정기휴무", "매일", "월 ", "화 ", "수 ", "목 ", "금 ", "토 ", "일 ")
_TRANSIT = re.compile(r"(오시는\s*길|찾아가는\s*길|찾아오는\s*길|길안내|\d+\s*번\s*출구|출구|도보|버스|지하철|[가-힣0-9]+역\b|정류장)")


def _strip_label(line: str) -> str:
    """줄 앞의 '영업시간', '주차' 같은 이름표를 뗀다."""
    text = line
    for label in _LABELS:
        if text.startswith(label):
            text = text[len(label):].lstrip(" :·-")
            break
    return text.strip()


def _is_hours(line: str) -> bool:
    if _PRICE.search(line):
        return False
    return bool(_TIME.search(line)) or line.startswith(_HOURS_START[:7])


def parse_paste(text: str) -> dict:
    """플레이스에서 복사한 글자를 영업시간·주차·교통·메뉴 후보로 나눈다. 못 나누면 빈 값."""
    lines = [_BULLET.sub("", raw).strip() for raw in (text or "")[:MAX_PASTE_CHARS].splitlines()]
    lines = [line for line in lines if line]
    hours: list[str] = []
    parking: list[str] = []
    transit: list[str] = []
    rest: list[str] = []
    for line in lines:
        if "주차" in line:
            parking.append(_strip_label(line))
        elif _TRANSIT.search(line) and not _PRICE.search(line):
            transit.append(_strip_label(line))
        elif _is_hours(line):
            hours.append(_strip_label(line))
        else:
            rest.append(line)

    menus: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(name: str, price: str) -> None:
        name = name.strip(" :·-–—…~").strip()
        key = (name, price)
        if name and key not in seen and len(name) <= 60:
            seen.add(key)
            menus.append({"name": name, "price": price})

    previous = ""
    for line in rest:
        match = _PRICE.search(line)
        if not match:
            previous = line
            continue
        price = f"{match.group(1)}원"
        name = line[: match.start()].strip()
        if not name and previous and not _PRICE.search(previous):
            name = previous  # 이름 줄 다음 줄에 가격만 있는 꼴
        add(name, price)
        previous = ""

    return {
        "hours": "\n".join(item for item in hours if item),
        "parking": " ".join(item for item in parking if item),
        "transit": " ".join(item for item in transit if item),
        "menus": menus,
    }
