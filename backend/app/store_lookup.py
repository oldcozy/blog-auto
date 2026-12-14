"""가게 찾기(2026-12-14, 이슈 #34): NAVER API HUB 지역 검색(공식, 이슈 #40에서 옛 openapi.naver.com 대신)와 플레이스 글자 붙여 넣어 나누기.

네이버 페이지를 읽지 않는다(CLAUDE.md "발행 방식": 자동화·비공식 API 금지). 사용자가 직접 복사해 붙여 넣은 글자만 규칙으로 나눈다(AI 호출 없음).
글자에 없는 값은 만들지 않는다.
"""
import html
import json
import logging
import re
import threading
from dataclasses import dataclass
from datetime import date
import urllib.error
import urllib.parse
import urllib.request

from app.timeutil import kst_date, now

LOCAL_URL = "https://naverapihub.apigw.ntruss.com/search/v1/local"  # NAVER API HUB 지역 검색(옛 openapi.naver.com 아님)
MAX_RESULTS = 5
TIMEOUT_SECONDS = 5
MAX_PASTE_CHARS = 20000
LIMIT_MESSAGE = "오늘 검색 한도를 다 썼어요. 내일 다시 하거나 아래에 직접 적어 주세요"

# 본문 오류 코드(문서의 SE01~SE06·SE99). 화면에는 쉬운 말로만 보이고, 모르는 코드는 "검색 실패"
BODY_ERRORS = {
    "SE01": "검색어 형식이 맞지 않아요. 가게 이름을 다시 적어 주세요",
    "SE02": "검색 개수 설정이 맞지 않아요(앱 점검이 필요해요)",
    "SE03": "검색 시작 위치 설정이 맞지 않아요(앱 점검이 필요해요)",
    "SE04": "검색 정렬 설정이 맞지 않아요(앱 점검이 필요해요)",
    "SE05": "검색 API 주소가 맞지 않아요(앱 점검이 필요해요)",
    "SE06": "검색어 글자 형식이 맞지 않아요. 가게 이름을 다시 적어 주세요",
    "SE99": "네이버 검색 쪽에 문제가 생겼어요. 잠시 뒤 다시 해 보세요",
}
UNKNOWN_FAILURE = "검색 실패"


class LookupError_(Exception):
    """네이버 검색을 못 했다(사용자에게 보일 문구)."""


# ---- 하루 호출 상한(STORE_LOOKUP_DAILY_MAX) ----
# 백엔드 프로세스가 하나라 메모리 셈으로 충분하다(재시작하면 0부터). 한국 날짜가 바뀌면 0부터.
_calls = {"day": None, "count": 0}
_calls_lock = threading.Lock()


def _today() -> date:
    return kst_date(now())


def reserve_call(daily_max: int) -> None:
    """네이버를 부르기 전에 호출 수를 센다. 상한(0이면 막지 않음)을 넘으면 부르지 않고 안내한다."""
    with _calls_lock:
        today = _today()
        if _calls["day"] != today:
            _calls["day"], _calls["count"] = today, 0
        if daily_max > 0 and _calls["count"] >= daily_max:
            raise LookupError_(LIMIT_MESSAGE)
        _calls["count"] += 1


def calls_today() -> int:
    with _calls_lock:
        return _calls["count"] if _calls["day"] == _today() else 0


_TAG = re.compile(r"<[^>]*>")
_SPACE = re.compile(r"\s+")


def clean_text(value: object) -> str:
    """태그와 HTML 엔티티를 없애고 공백을 정리한다."""
    text = html.unescape(_TAG.sub("", str(value or "")))
    text = html.unescape(text)  # &amp;lt; 처럼 두 겹으로 온 것
    return _SPACE.sub(" ", _TAG.sub("", text)).strip()


def _place(item: dict) -> dict:
    # telephone은 문서상 늘 빈 값이다. 값이 오면 그대로 쓰고, 비면 AI 찾기(find_store)의 전화 후보로 채운다
    return {
        "name": clean_text(item.get("title")),
        "category": clean_text(item.get("category")),
        "address": clean_text(item.get("roadAddress")) or clean_text(item.get("address")),
        "phone": clean_text(item.get("telephone")),
        "link": clean_text(item.get("link")),
        "description": clean_text(item.get("description")),
        "mapx": clean_text(item.get("mapx")),
        "mapy": clean_text(item.get("mapy")),
    }


def _error_code(body: bytes | str | None) -> str:
    """오류 본문에서 SE 코드를 찾는다(최상위 또는 error 안). 못 읽으면 빈 문자열."""
    try:
        data = json.loads(body or b"")
    except (ValueError, TypeError):
        return ""
    if not isinstance(data, dict):
        return ""
    inner = data.get("error") if isinstance(data.get("error"), dict) else {}
    code = data.get("errorCode") or inner.get("errorCode") or inner.get("code") or data.get("code")
    return str(code or "")[:20]


def _body_error(code: str) -> str:
    return BODY_ERRORS.get(code, UNKNOWN_FAILURE)


def search_places(query: str, client_id: str, client_secret: str, daily_max: int = 0) -> list[dict]:
    """NAVER API HUB 지역 검색으로 가게 후보를 최대 5곳 찾는다. 키·본문은 로그에 남기지 않는다."""
    log = logging.getLogger("app")
    reserve_call(daily_max)
    params = {"query": query, "display": MAX_RESULTS, "start": 1, "sort": "random", "format": "json"}
    request = urllib.request.Request(
        f"{LOCAL_URL}?{urllib.parse.urlencode(params)}",
        headers={"X-NCP-APIGW-API-KEY-ID": client_id, "X-NCP-APIGW-API-KEY": client_secret},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:  # URLError의 하위라 먼저 잡는다. 로그에는 상태 코드·오류 코드만 남긴다
        try:
            code = _error_code(error.read())
        except OSError:
            code = ""
        log.warning("naver apihub local search http error", extra={"stage": "store_lookup", "status": error.code, "error_code": code})
        if error.code == 401:
            raise LookupError_("키를 확인해 주세요(검색 키가 틀렸어요)") from None
        if error.code == 403:
            raise LookupError_("API 사용 허용을 확인해 주세요(NAVER API HUB에서 이 앱의 검색 사용이 켜져 있는지, https인지)") from None
        if error.code == 429:
            raise LookupError_("오늘 검색 한도를 다 썼어요. 내일 다시 하거나 아래에 직접 적어 주세요") from None
        if code:
            raise LookupError_(_body_error(code)) from None
        raise LookupError_("네이버 검색에 연결하지 못했어요. 잠시 뒤 다시 해 보세요") from None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        raise LookupError_("네이버 검색에 연결하지 못했어요. 잠시 뒤 다시 해 보세요") from None
    code = _error_code(json.dumps(data)) if isinstance(data, dict) and ("errorCode" in data or "error" in data) else ""
    if code:  # 200인데 본문이 오류인 경우
        log.warning("naver apihub local search body error", extra={"stage": "store_lookup", "error_code": code})
        raise LookupError_(_body_error(code))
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


# ---- AI 웹 검색으로 찾기(2026-12-14, [메인] 범위 바꿈) ----
# 영업시간·주차·교통·메뉴·가격을 Codex가 웹 검색으로 찾아 후보로 적는다. 칸마다 출처 링크가 있어야 하고,
# 출처 없는 값은 finish_find가 버린다(AI가 지어낸 값이 글에 들어가지 않게). 네이버 페이지를 긁지 않고 로그인·자동화 브라우저도 없다.

FIND_FIELDS = ("hours", "parking", "transit", "phone")
MAX_MENUS = 20
_FIELD_MAX = 300


@dataclass
class FindRequest:
    name: str
    address: str = ""


def build_find_prompt(request: FindRequest) -> str:
    where = f"\n주소: {request.address}" if request.address else ""
    return (
        "웹 검색으로 아래 가게의 공개 정보를 찾아 JSON으로만 답해.\n"
        f"가게 이름: {request.name}{where}\n\n"
        "찾을 것: hours(영업시간·휴무·라스트오더), parking(주차 가능 여부와 방법), transit(대중교통·오시는 길), "
        "phone(가게 대표 전화번호, 지역번호 포함), "
        "menus(대표 메뉴 이름과 가격).\n"
        "규칙:\n"
        "- 검색 결과에서 확인한 값만 적는다. 짐작·일반 상식·비슷한 가게 정보로 채우지 않는다.\n"
        "- 값마다 확인한 웹 페이지 주소(source, http로 시작)를 반드시 적는다. 주소를 대지 못하는 값은 value를 빈 문자열로 둔다.\n"
        "- date는 그 페이지에 적힌 날짜(YYYY-MM-DD, 알 수 있을 때만). 모르면 빈 문자열.\n"
        "- 같은 가게가 아닌 것 같으면(이름·주소가 다름) 그 정보는 쓰지 않는다.\n"
        "- 가격은 페이지에 적힌 그대로 '12,000원' 꼴로. 못 찾은 메뉴는 만들지 않는다.\n"
        "- 네이버에 로그인하거나 사진을 보는 등의 일은 하지 않는다. 일반 웹 검색 결과만 읽는다.\n"
        "- 못 찾은 칸은 value를 빈 문자열로 둔다. menus는 못 찾으면 빈 목록."
    )


def _source(value: object) -> str:
    url = clean_text(value)
    parsed = urllib.parse.urlparse(url)
    return url[:500] if parsed.scheme in ("http", "https") and parsed.netloc else ""


def _date(value: object) -> str:
    text = clean_text(value)
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else ""


def finish_find(raw: dict) -> dict:
    """AI 답을 화면에 줄 후보로 정리한다. 태그·엔티티를 없애고, 출처 링크가 없는 값은 버린다.

    칸: {found, value, source, date}(못 찾았거나 출처가 없으면 found=False에 빈 값), menus: [{name, price, source, date}].
    """
    out: dict = {}
    for key in FIND_FIELDS:
        item = raw.get(key) if isinstance(raw, dict) else None
        item = item if isinstance(item, dict) else {}
        value, source = clean_text(item.get("value"))[:_FIELD_MAX], _source(item.get("source"))
        if value and source:
            out[key] = {"found": True, "value": value, "source": source, "date": _date(item.get("date"))}
        else:
            out[key] = {"found": False, "value": "", "source": "", "date": ""}
    menus: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in (raw.get("menus") if isinstance(raw, dict) else None) or []:
        if not isinstance(item, dict):
            continue
        name, price, source = clean_text(item.get("name"))[:60], clean_text(item.get("price"))[:30], _source(item.get("source"))
        if name and source and (name, price) not in seen:
            seen.add((name, price))
            menus.append({"name": name, "price": price, "source": source, "date": _date(item.get("date"))})
    out["menus"] = menus[:MAX_MENUS]
    return out
