"""숏폼 사실 확인의 코드 부분(설계 6-1의 3번, 6-2): AI가 아니라 코드가 대본과 사실 목록을 글자로 대조하고 색을 매긴다.

- 숫자·단위·연도 뽑기와 한국어 표기 정규화(extract): "약 120m", "1.2km"=="1,200m", "천 명", "3억 5천만 원", "70년대",
  "50여 년", "절반", "3분의 1", "두 배", "19세기". 단위는 같은 갈래끼리 바꿔 비교한다(km↔m, kg↔g, %↔비율 …).
- 대본 대조(compare): 장면 글의 숫자·연도는 그 장면이 가리킨 사실(claim_ids)의 값과 맞아야 한다. 가리키지 않은 다른 사실의
  값이면 그 사실 번호를 장면에 이어 준다. 사실 목록 어디에도 없는 숫자·연도·이름은 빨강. "최초·유일·세계에서 가장" 같은 센
  표현은 그 장면의 사실을 노랑으로(사실이 없으면 장면 문제로 노랑).
- 색(apply): 출처 열어 보기(sources.py) 결과 + 다른 모델 판정(ai/shortform.check) + 대본 대조로 사실마다 green|yellow|red.
  빨강이 있으면 승인 ② 잠금, 노랑은 사람이 하나씩 [직접 확인함](review.confirm).

어림 표시: "약·쯤·정도·가량·안팎"은 반올림 범위 안(끝자리 단위의 반, 또는 5%), "여·남짓·넘는·이상"은 그 수부터 끝자리 한 단위
위까지("50여 년" = 50~59년), "가까이·미만·이하"는 한 단위 아래부터 그 수까지. 표시가 없으면 값이 같아야 한다(118m를
"120m"라고 쓰면 빨강, "약 120m"는 통과). "수십·수백·몇"처럼 값을 말하지 않는 말은 대조하지 않는다.
"""

import math
import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.clips.scenes import plain_text
from app.timeutil import now as _now

GREEN, YELLOW, RED = "green", "yellow", "red"

# 출처 종류(ai/shortform.SOURCE_KINDS와 같다). 1차 자료 / 2차 자료(백과·언론) / 단독 근거로 인정하지 않는 것
PRIMARY_KINDS = ("public", "academic", "official")
SECONDARY_KINDS = ("news", "encyclopedia", "other")
WEAK_KINDS = ("wiki", "blog")
# 도메인으로 본 '단독 근거로 인정하지 않는 곳'(AI가 종류를 잘못 적어도 코드가 내린다, 설계 6-2 출처 규칙)
WEAK_DOMAINS = (
    "namu.wiki", "blog.naver.com", "m.blog.naver.com", "cafe.naver.com", "m.cafe.naver.com", "kin.naver.com",
    "post.naver.com", "tistory.com", "brunch.co.kr", "velog.io", "medium.com", "youtube.com", "youtu.be",
    "instagram.com", "facebook.com", "x.com", "twitter.com", "tiktok.com", "threads.net", "blog.daum.net",
    "cafe.daum.net", "egloos.com", "wikidok.net",
)
# 다른 모델 판정
MATCH, MISMATCH, UNKNOWN = "match", "mismatch", "unknown"


# ---------- 글자 정리 ----------

def clean(text: str) -> str:
    """값 뽑기 전 정리: 강조·끊는 표시를 빼고 NFKC, 줄 바꿈은 띄어쓰기로."""
    return unicodedata.normalize("NFKC", plain_text(str(text or ""))).replace("\n", " ")


def norm(text: str) -> str:
    """대조용: NFKC, 소문자, 띄어쓰기·문장 부호·따옴표 없앰."""
    text = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return "".join(ch for ch in text if ch.isalnum())


# ---------- 숫자·단위 ----------

@dataclass(frozen=True)
class Quantity:
    """글에서 뽑은 값 하나. value는 기준 단위로 바꾼 값(m, g, 초, 비율 …)."""
    value: float
    unit: str  # 기준 단위 이름. ""는 단위 없는 수(어느 단위와도 값으로만 비교)
    raw: str
    approx: str = ""  # "" | about | over | under
    step: float = 1.0  # 끝자리 단위(기준 단위로). 어림 범위 계산에 쓴다
    alts: tuple[float, ...] = ()  # 다른 뜻(예: "20년대" = 1920 또는 2020)
    start: int = 0
    end: int = 0

    def values(self) -> tuple[float, ...]:
        return (self.value, *self.alts)


# 단위 표: 글자 → [(기준 단위, 곱)]. 뜻이 둘인 것("킬로")은 둘 다 둔다. 긴 것부터 찾는다
_UNITS: dict[str, list[tuple[str, float]]] = {}


def _unit(names: str, *options: tuple[str, float]) -> None:
    for name in names.split("|"):
        _UNITS[name] = list(options)


_unit("mm|밀리미터|밀리", ("m", 0.001))
_unit("cm|센티미터|센티", ("m", 0.01))
_unit("m|미터", ("m", 1.0))
_unit("km|킬로미터", ("m", 1000.0))
_unit("킬로", ("m", 1000.0), ("g", 1000.0))
_unit("mg|밀리그램", ("g", 0.001))
_unit("g|그램", ("g", 1.0))
_unit("kg|킬로그램", ("g", 1000.0))
_unit("t|톤", ("g", 1_000_000.0))
_unit("㎡|m²|m2|제곱미터|평방미터", ("m2", 1.0))
_unit("㎢|km²|km2|제곱킬로미터", ("m2", 1_000_000.0))
_unit("ha|헥타르", ("m2", 10_000.0))
_unit("평", ("평", 1.0))
_unit("ml|mL|㎖|밀리리터|cc", ("l", 0.001))
_unit("l|L|ℓ|리터", ("l", 1.0))
_unit("초", ("s", 1.0))
_unit("분", ("s", 60.0))
_unit("시간", ("s", 3600.0))
_unit("일", ("day", 1.0))
_unit("주|주일", ("day", 7.0))
_unit("개월|달", ("month", 1.0))
_unit("월", ("월", 1.0))
_unit("%|％|퍼센트|프로", ("ratio", 0.01))
_unit("%p|퍼센트포인트", ("pp", 1.0))
_unit("배", ("times", 1.0))
_unit("원", ("won", 1.0))
_unit("달러|불", ("usd", 1.0))
_unit("엔", ("jpy", 1.0))
_unit("유로", ("eur", 1.0))
_unit("위안", ("cny", 1.0))
_unit("KB|킬로바이트", ("byte", 1e3))
_unit("MB|메가바이트|메가", ("byte", 1e6))
_unit("GB|기가바이트|기가", ("byte", 1e9))
_unit("TB|테라바이트|테라", ("byte", 1e12))
_unit("Hz|헤르츠", ("hz", 1.0))
_unit("kHz", ("hz", 1e3))
_unit("MHz", ("hz", 1e6))
_unit("GHz", ("hz", 1e9))
_unit("W|와트", ("w", 1.0))
_unit("kW|킬로와트", ("w", 1e3))
_unit("MW|메가와트", ("w", 1e6))
_unit("V|볼트", ("v", 1.0))
_unit("mAh", ("mah", 1.0))
_unit("kcal|㎉|킬로칼로리|칼로리", ("kcal", 1.0))
_unit("℃|°C|도", ("도", 1.0))
_unit("살|세", ("age", 1.0))
_unit("km/h|㎞/h", ("kmh", 1.0))
_unit("m/s", ("ms", 1.0))
# 세는 말(바꾸지 않는다. 값과 말이 같아야 한다)
for _counter in ("명|인", "개|개의", "대", "곳|군데", "번|차례", "회", "층", "가지", "권", "마리", "잔", "그릇", "장", "편", "건",
                 "종|종류", "위|등", "채", "척", "칸", "줄", "쪽|페이지", "개국|나라", "인분", "호", "호선", "단계", "그루", "포기",
                 "알", "병", "봉지", "통", "벌", "켤레", "쌍", "개사|곳의"):
    names = _counter.split("|")
    _unit(_counter, ("n:" + names[0], 1.0))
_UNIT_NAMES = sorted(_UNITS, key=len, reverse=True)

_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_TERM = rf"(?:{_NUM}\s?[십백천]?\s?[만억조]?|[십백천]\s?[만억조]?|[만억조])"
# 뒤 마디는 십·백·천·만·억·조가 있어야 잇는다. 그런 말 바로 뒤에 붙은 수("4천500", "1만 2000")도 잇는다("2024 10"은 잇지 않음)
_MORE = rf"(?:(?:{_NUM})?\s?[십백천]\s?[만억조]?|(?:{_NUM})?\s?[만억조]|(?<=[십백천만억조])\s?{_NUM})"
_PHRASE = re.compile(rf"(?<![A-Za-z0-9.,_\-])(?:{_TERM})(?:\s?{_MORE})*")
_TERM_PARTS = re.compile(rf"({_NUM})?\s?([십백천])?\s?([만억조])?")
_SMALL = {"십": 10, "백": 100, "천": 1000}
_BIG = {"만": 10_000, "억": 100_000_000, "조": 1_000_000_000_000}
_NATIVE = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_SINO = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9, "십": 10}
# 값을 말하지 않는 수("수십 년", "몇 명", "수천만 원")는 대조하지 않는다
_VAGUE = re.compile(r"(?<![가-힣])(?:수\s?[십백천만억조]+|몇\s?[십백천만억조]*)")
# "3분의 1", "삼분의 일". 한자어 수는 띄어 쓰지 않은 삼~십만("이 분의 이야기"·"이분의"는 사람이다)
_FRACTION = re.compile(r"(?<![가-힣0-9])(\d+\s?|[삼사오육칠팔구십](?=분의))분의\s?(\d+|[일이삼사오육칠팔구](?![가-힣]{2}))(?![0-9])")
_TIMES = re.compile(r"(?<![가-힣])(한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s?배(?![추꼽달우송포신구경])")
_HALF = re.compile(r"절반")
_CENTURY = re.compile(r"(\d{1,2})\s?세기")
_BEFORE_ABOUT = ("약", "대략", "거의", "한", "대충", "얼추")
_BEFORE_OVER = ("최소", "적어도")
_BEFORE_UNDER = ("최대",)
_AFTER = (  # (붙는 말, 뜻) 긴 것부터
    ("남짓", "over"), ("이상", "over"), ("넘는", "over"), ("넘게", "over"), ("넘어", "over"), ("넘었", "over"),
    ("초과", "over"), ("쯤", "about"), ("정도", "about"), ("가량", "about"), ("안팎", "about"),
    ("내외", "about"), ("남짓이", "over"), ("가까이", "under"), ("가까운", "under"), ("미만", "under"),
    ("이하", "under"), ("못 되는", "under"), ("이 안 되는", "under"), ("안 되는", "under"), ("이내", "under"),
)
_SPEED_BEFORE = re.compile(r"(시속|초속)\s?$")


def _decimals(text: str) -> int:
    return len(text.split(".")[1]) if "." in text else 0


def _trailing_zeros(text: str) -> int:
    digits = text.replace(",", "").split(".")[0].lstrip("0") or "0"
    return len(digits) - len(digits.rstrip("0")) if "." not in text else 0


def _phrase_value(phrase: str) -> tuple[float, float]:
    """'3억 5천만' → (350000000, 끝자리 단위 10000000)."""
    total = 0.0
    section = 0.0
    step = 1.0
    for match in _TERM_PARTS.finditer(phrase):
        digits, small, big = match.groups()
        if not (digits or small or big):
            continue
        number = float(digits.replace(",", "")) if digits else 1.0
        term_step = 10.0 ** (-_decimals(digits)) if digits and "." in digits else 10.0 ** (_trailing_zeros(digits) if digits else 0)
        if small:
            number *= _SMALL[small]
            term_step *= _SMALL[small]
        if big:
            section += number
            total += section * _BIG[big]
            term_step *= _BIG[big]
            section = 0.0
        else:
            section += number
        step = term_step
    return total + section, step


# 한글 단위 바로 뒤에 붙어도 되는 글자(조사·어림 말의 첫 글자). 이 밖의 한글이 붙으면 다른 낱말이다('3주요' ≠ 3주)
_AFTER_UNIT_OK = set("이가을를은는에의로도와과만씩째간까부밖짜어뿐보처중쯤정여안내남넘미라란인였며고면대")


def _match_unit(text: str, at: int) -> tuple[str, int]:
    """at에서 시작하는 단위 글자(띄어쓰기 하나 허용)와 끝 위치. 없으면 ('', at)."""
    for gap in (0, 1):
        if gap and text[at:at + 1] != " ":
            break
        start = at + gap
        for name in _UNIT_NAMES:
            if not text.startswith(name, start):
                continue
            end = start + len(name)
            nxt = text[end:end + 1]
            if name.isascii():
                if nxt.isascii() and nxt.isalnum():
                    continue  # 'm' 뒤에 글자가 더 붙음(이름의 일부)
            elif "가" <= nxt <= "힣" and nxt not in _AFTER_UNIT_OK:
                continue
            return name, end
    return "", at


def _approx(text: str, start: int, end: int) -> str:
    before = text[max(0, start - 4):start].rstrip()
    for word in _BEFORE_ABOUT:
        if before.endswith(word) and (len(before) == len(word) or not before[-len(word) - 1].isalnum()):
            return "about"
    for word in _BEFORE_OVER:
        if before.endswith(word):
            return "over"
    for word in _BEFORE_UNDER:
        if before.endswith(word):
            return "under"
    stripped = text[end:end + 10].lstrip()
    for particle in ("이", "가", "을", "를", "은", "는", "에", "의", "로", "으로", "도", ""):
        if not stripped.startswith(particle):
            continue
        rest = stripped[len(particle):].lstrip()
        for word, meaning in _AFTER:
            if rest.startswith(word):
                return meaning
    return ""


def _year_now() -> int:
    return _now().year


# 숫자 없이 붙여 쓴 만·천·백+년: 이 낱말이거나, 뒤에 햇수를 뜻하는 말이 없으면 값이 아니다
_NYEON_WORDS = ("만년필", "만년설", "만년 2등", "백년초", "천년고도", "백년가게", "백년해로", "천년만년")
_NYEON_VALUE = ("동안", "간", "전", "째", "의", "만에")


def extract(text: str) -> list[Quantity]:
    """글에서 값(숫자·단위·연도)을 뽑는다. 강조·끊는 표시는 먼저 지운다. 위치(start·end)는 정리한 글 기준."""
    text = clean(text)
    found: list[Quantity] = []
    taken: list[tuple[int, int]] = []

    def free(start: int, end: int) -> bool:
        return all(end <= a or start >= b for a, b in taken)

    def add(q: Quantity) -> None:
        found.append(q)
        taken.append((q.start, q.end))

    for match in _VAGUE.finditer(text):
        taken.append(match.span())
    for match in _FRACTION.finditer(text):
        whole, part = match.groups()
        whole = whole.strip()
        whole_v = float(whole) if whole.isdigit() else _SINO.get(whole, 0)
        part_v = float(part) if part.isdigit() else _SINO.get(part, 0)
        if whole_v and free(*match.span()):
            # 분수는 원래 어림이다("3분의 1" ≈ 33%). 표시가 따로 있으면 그것을 따른다
            add(Quantity(part_v / whole_v, "ratio", match.group(0), approx=_approx(text, match.start(), match.end()) or "about",
                         step=0.01, start=match.start(), end=match.end()))
    for match in _HALF.finditer(text):
        approx = _approx(text, match.start(), match.end())
        # "절반 이상·절반이 넘게" = 50%부터 넉넉히(75% 앞까지), "절반" = 45~55%
        add(Quantity(0.5, "ratio", "절반", approx=approx, step=0.25 if approx in ("over", "under") else 0.1,
                     start=match.start(), end=match.end()))
    for match in _TIMES.finditer(text):
        if free(*match.span()):
            add(Quantity(float(_NATIVE[match.group(1)]), "times", match.group(0), start=match.start(), end=match.end()))
    for match in _CENTURY.finditer(text):
        if free(*match.span()):
            add(Quantity(float(match.group(1)), "century", match.group(0), start=match.start(), end=match.end()))

    for match in _PHRASE.finditer(text):
        start = match.start()
        phrase = match.group(0).rstrip()
        end = start + len(phrase)
        if not phrase or not free(start, end):
            continue
        has_digit = any(ch.isdigit() for ch in phrase)
        if not has_digit and start > 0 and text[start - 1].isalnum():
            continue  # '천천히'·'백화점'의 '천'·'백', '이것만'의 '만'
        value, step = _phrase_value(phrase)
        over = text.startswith("여", end) and not text.startswith(("여러", "여기", "여름"), end)
        at = end + 1 if over else end
        rest = text[at:]
        # 연대: "70년대", "1970년대"
        if rest.startswith(("년대", " 년대")) and has_digit:
            stop = at + rest.index("대") + 1
            year = int(value)
            if value < 100:
                options = [float(c) for c in (1900 + year, 2000 + year) if c <= _year_now() + 10]
                main = max(options) if year < 30 else min(options)
                add(Quantity(main, "decade", text[start:stop], alts=tuple(o for o in options if o != main),
                             start=start, end=stop))
            else:
                add(Quantity(float(year - year % 10), "decade", text[start:stop], start=start, end=stop))
            continue
        # 연도·햇수: "1973년", "50여 년", "50년 전", "3년 동안"
        if rest.startswith(("년", " 년")):
            if not has_digit and not over and rest.startswith("년") and (
                    text.startswith(_NYEON_WORDS, start) or not text[at + 1:].lstrip().startswith(_NYEON_VALUE)):
                taken.append((start, at + 1))
                continue  # '만년필·백년초·천년고도·백년가게': 숫자 없이 붙여 쓴 만·천·백+년 낱말('천년 동안·백년 전'은 값)
            stop = at + rest.index("년") + 1
            approx = "over" if over else _approx(text, start, stop)
            after = text[stop:]
            raw = text[start:stop]
            if after.lstrip().startswith("전") and not after.lstrip().startswith("전부"):
                year_now = _year_now()
                if approx == "over":  # "50여 년 전" = 50~59년 전
                    add(Quantity(float(year_now - value), "year", raw + " 전", approx="under", step=step, start=start, end=stop))
                else:
                    add(Quantity(float(year_now - value), "year", raw + " 전", approx="about", step=max(step, 2.0),
                                 start=start, end=stop))
                continue
            if value == 1 and after.startswith(("에 ", "당", "마다")):
                continue  # "1년에 약 2억 잔"
            duration = over or after.startswith(("간", " 동안", "동안", "째", " 만에", "만에", "이 걸", " 걸", "이나", "씩"))
            if has_digit and 1000 <= value <= 2999 and value.is_integer() and not duration and "," not in phrase:
                add(Quantity(value, "year", raw, approx=approx, start=start, end=stop))
            else:
                add(Quantity(value, "years", raw, approx=approx, step=step, start=start, end=stop))
            continue
        unit_text, unit_end = _match_unit(text, at)
        if value == 1 and unit_text and _UNITS[unit_text][0][0] in ("s", "day", "month") and \
                text[unit_end:].lstrip().startswith(("에 ", "당", "마다")):
            taken.append((start, unit_end))
            continue  # "1초에 0.5m", "1시간당"의 1은 비율의 분모다(값이 아니다)
        if not unit_text:
            if not has_digit:
                continue  # 숫자 없는 '천'·'만'은 뒤에 단위·세는 말이 있을 때만
            if at < len(text) and text[at].isascii() and text[at].isalpha():
                continue  # '5G', '3D' 같은 이름(이름 대조가 본다)
            add(Quantity(value, "", text[start:end], approx="over" if over else _approx(text, start, end), step=step,
                         start=start, end=at))
            continue
        approx = "over" if over else _approx(text, start, unit_end)
        options = _UNITS[unit_text]
        unit_name, factor = options[0]
        speed = _SPEED_BEFORE.search(text[:start])
        if speed and unit_name == "m":
            unit_name, factor = ("kmh", factor / 1000.0) if speed.group(1) == "시속" else ("ms", factor)
            options = [(unit_name, factor)]
        add(Quantity(value * factor, "|".join(dict.fromkeys(u for u, _ in options)), text[start:unit_end].strip(),
                     approx=approx, step=step * factor, start=start, end=unit_end))
    found.sort(key=lambda q: q.start)
    return found


def _units_meet(a: str, b: str) -> bool:
    if not a or not b:
        return True
    if a == b:
        return True
    if a in ("year", "years") and b in ("year", "years"):
        return False
    return bool(set(a.split("|")) & set(b.split("|")))


def _close(q: Quantity, f: Quantity, q_value: float, f_value: float) -> bool:
    eps = 1e-9 * max(1.0, abs(f_value))
    if abs(q_value - f_value) <= eps:
        return True
    approx = q.approx or ("about" if f.approx else "")
    step = max(q.step, f.step if f.approx else 0.0)
    year = "year" in (q.unit, f.unit)
    rel = 0.0 if year else abs(q_value) * 0.05  # 연도에 5%(약 100년)는 맞지 않다
    if approx == "about":  # 끝자리 단위의 반, 다만 10%를 넘지 않게("약 100만 명"이 145만 명을 덮지 않게)
        cap = math.inf if year else abs(q_value) * 0.1
        return abs(q_value - f_value) <= min(step / 2, cap) + eps
    if approx == "over":
        return q_value - eps <= f_value < q_value + max(step, rel) - eps
    if approx == "under":
        return q_value - max(step, rel) + eps < f_value <= q_value + eps
    return False


def same(q: Quantity, f: Quantity) -> bool:
    """대본 값 q가 사실 값 f와 맞는지(단위 갈래·어림 표시까지)."""
    if q.unit == "decade" and f.unit in ("year", "decade"):
        return any(int(f_v) // 10 * 10 == int(q_v) for q_v in q.values() for f_v in f.values())
    if q.unit == "century" and f.unit in ("year", "decade"):
        return any(int(f_v) // 100 + 1 == int(q_v) for q_v in q.values() for f_v in f.values())
    if q.unit in ("decade", "century") or f.unit in ("decade", "century"):
        return q.unit == f.unit and any(abs(a - b) < 1e-9 for a in q.values() for b in f.values())
    if not _units_meet(q.unit, f.unit):
        return False
    return any(_close(q, f, a, b) for a in q.values() for b in f.values())


def claim_quantities(claim: dict) -> list[Quantity]:
    """사실의 값(value + unit)과 사실 문장에서 뽑은 값들."""
    value = str(claim.get("value") or "").strip()
    unit = str(claim.get("unit") or "").strip()
    found: list[Quantity] = []
    if value:
        joined = value if not unit or value.endswith(unit) else f"{value}{unit}"
        if str(claim.get("kind")) == "year" and unit in ("", "년") and re.fullmatch(r"\d{3,4}", value):
            joined = f"{value}년"
        elif unit == "년" and str(claim.get("kind")) != "year":
            joined = f"{value}년간"  # 연도가 아닌 햇수("1200년" 된 절)
        found += extract(joined)
    found += extract(str(claim.get("text") or ""))
    found += extract(str(claim.get("basis") or ""))  # 기준("2024년 기준")도 대본 모델이 보는 값이다
    return found


def _year_spans(quantities: list[Quantity]) -> set[float]:
    years = sorted({v for q in quantities if q.unit == "year" for v in q.values()})
    return {abs(a - b) for i, a in enumerate(years) for b in years[i + 1:]}


def values_agree(a: str, b: str) -> bool:
    """출처 두 곳에 적힌 값이 같은지(둘 다 값을 읽을 수 있을 때만 다르다고 본다)."""
    qa, qb = extract(a), extract(b)
    if not qa or not qb:
        return True  # 값을 읽을 수 없으면 다르다고 하지 않는다(구절 대조·다른 모델이 본다)
    # 둘 다 연도가 있으면 연도끼리 견준다("2022년 9월"과 "2021년 9월"을 달(9월)이 같다고 같은 값으로 치지 않게)
    years_a, years_b = [q for q in qa if q.unit == "year"], [q for q in qb if q.unit == "year"]
    if years_a and years_b:
        qa, qb = years_a, years_b
    return any(same(x, y) or same(y, x) for x in qa for y in qb)


# ---------- 상대 날짜("지난해 9월") ----------

_RELATIVE_YEARS = {"지지난해": -2, "재작년": -2, "지난해": -1, "작년": -1, "전년": -1, "올해": 0, "금년": 0, "내년": 1}
_RELATIVE = re.compile(r"(?<![가-힣])(지지난해|재작년|지난해|작년|전년(?!\s?(?:대비|比|보다|동))|올해|금년|내년|(?:지난|오는|올)(?=\s?\d{1,2}\s?월))")
_MONTH = re.compile(r"\s?(\d{1,2})\s?월")


# 조사가 기준(basis)에 적은 기사 날짜: "2023년 3월 기사에서 지난해로 표현"
_BASIS_ARTICLE = re.compile(r"((?:19|20)\d\d)년(?:\s?(\d{1,2})월)?(?:\s?\d{1,2}일)?\s?(?:자\s?)?(?:기사|보도)")


def basis_published(basis: str) -> str:
    """기준에 적힌 기사 날짜("YYYY-MM"). 출처에 날짜가 없는 예전 편도 [다시 확인]으로 풀리게 한다(이슈 #152)."""
    found = _BASIS_ARTICLE.search(str(basis or ""))
    if not found:
        return ""
    return f"{found.group(1)}-{int(found.group(2)):02d}" if found.group(2) else found.group(1)


def absolute_dates(text: str, published: str) -> str | None:
    """"지난해 9월"·"지난 9월"을 기사 날짜(published, "YYYY-MM-DD")로 연도를 붙여 바꾼다. 상대 말이 없으면 그대로,
    기사 날짜를 몰라 바꿀 수 없으면 None."""
    text = clean(text)
    if not _RELATIVE.search(text):
        return text
    found = re.match(r"(\d{4})(?:\D(\d{1,2}))?", str(published or ""))
    if not found:
        return None
    year, month = int(found.group(1)), int(found.group(2) or 0)
    unknown = False

    def swap(match: re.Match) -> str:
        nonlocal unknown
        word = match.group(1)
        if word in _RELATIVE_YEARS:
            return f"{year + _RELATIVE_YEARS[word]}년"
        named = _MONTH.match(text, match.end())  # "지난 9월"·"오는 3월"·"올 9월"
        if word == "올":
            return f"{year}년"
        if not month or not named:
            unknown = True
            return word
        target = int(named.group(1))
        if word == "지난":
            return f"{year if target < month else year - 1}년"
        return f"{year if target >= month else year + 1}년"

    swapped = _RELATIVE.sub(swap, text)
    return None if unknown else swapped


# ---------- 이름 ----------

_LATIN_NAME = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9.+\-]*[A-Za-z0-9+]|(?<![A-Za-z0-9])\d+[A-Za-z][A-Za-z0-9\-]*")
GENERIC_NAMES = {norm(w) for w in (
    "AI", "IT", "TV", "PC", "SNS", "OK", "CCTV", "PDF", "QR", "ATM", "LED", "GPS", "Wi-Fi", "WiFi", "USB", "app", "PPT",
    "DIY", "CEO", "VS", "vs", "etc", "DNA", "OTT", "UI", "UX", "AS", "PM", "AM", "SW", "HW", "3D", "2D", "4K",
)}


def latin_names(text: str) -> list[str]:
    """글 속 로마자 이름(브랜드·제품·기관 약칭). 단위('km')·흔한 말('AI')은 뺀다."""
    plain = clean(text)
    for q in extract(plain):
        plain = plain[:q.start] + " " * (q.end - q.start) + plain[q.end:]
    names = []
    for match in _LATIN_NAME.finditer(plain):
        word = match.group(0).strip(".-")
        if len(word) < 2 or word in _UNITS or norm(word) in GENERIC_NAMES:
            continue
        names.append(word)
    return names


# ---------- 센 표현 ----------

STRONG = re.compile(
    r"(?:세계|국내)\s?(?:최[초대고장단다저소]?|처음|첫|유일|\d+대)|최초|유일|(?:세계|국내|한국|우리나라|아시아)에서\s?(?:가장|제일|처음|첫|유일)"
    r"|역사상|사상\s?(?:최|처음|첫)|처음으로|(?:최대|최장|최단|최고령|최다|최저|최소)(?!\s?[\d천만억])|단\s?하나뿐|1위"
    r"|가장\s?(?:많|큰|크|높|긴|길|오래|빠르|빠른|느린|작|적|무거|비싸|싼|넓|깊|먼|멀|뜨거|차가)"
)


def strong_words(text: str) -> list[str]:
    return [m.group(0) for m in STRONG.finditer(plain_text(str(text or "")))]


# ---------- 대본 대조 ----------

@dataclass
class Issue:
    """장면 문제 하나(빨강은 승인 잠금, 노랑은 [직접 확인함])."""
    scene: int
    kind: str  # number | name | strong | model | removed
    text: str
    color: str
    message: str

    def key(self) -> str:
        return f"{self.scene}|{self.kind}|{self.text}"


@dataclass
class Comparison:
    issues: list[Issue] = field(default_factory=list)
    links: dict[int, list[str]] = field(default_factory=dict)  # 장면 → 코드가 이어 준 사실 번호
    claim_yellow: dict[str, list[str]] = field(default_factory=dict)  # 사실 → 노랑 까닭(센 표현)
    used: set[str] = field(default_factory=set)  # 장면이 쓴 사실 번호


def _corpus(claims: list[dict], extra: list[str]) -> str:
    parts = list(extra)
    for claim in claims:
        parts += [str(claim.get(key) or "") for key in ("text", "value", "basis")]
    return norm(" ".join(parts))


def _without(text: str, fixed: list[str]) -> str:
    """고정 첫마디·맺음말(사용자가 정한 말)은 대조하지 않는다."""
    for phrase in fixed:
        phrase = " ".join(plain_text(str(phrase or "")).split())
        if phrase:
            text = " ".join(plain_text(text).split()).replace(phrase, " ")
    return text


def compare(scenes: list[dict], claims: list[dict], topic: str = "", title: str = "",
            fixed: list[str] | None = None, own_script: bool = False) -> Comparison:
    """대본의 숫자·연도·이름·센 표현을 사실 목록과 글자로 대조한다(AI 호출 없음).

    가리킨 사실 밖의 값: 단위까지 같은 다른 사실의 값이면 그 사실 번호를 장면에 이어 준다(사람이 번호를 고칠 수 없어서).
    단위 없는 수는 잇지 않고 빨강(어느 사실의 '3'인지 알 수 없다).
    own_script: 사람이 직접 써서 붙여 넣은 대본(#211). 조사한 사실이 없으니 숫자·이름마다 노랑으로 띄워 쓴 사람이 확인한다. 제목은 첫 줄에서
    저절로 온 것일 수 있어 제목에 있는 값도 봐주지 않는다."""
    if own_script:
        topic = title = ""
    result = Comparison()
    by_id = {str(c.get("id")): c for c in claims if c.get("id")}
    all_q = {cid: claim_quantities(c) for cid, c in by_id.items()}
    corpus = _corpus(claims, [topic, title])
    chosen = extract(clean(f"{topic} {title}"))  # 사람이 고른 주제·제목 속 수는 그 사람이 승인한 말이다
    for index, scene in enumerate(scenes, start=1):
        n = int(scene.get("n") or index)
        text = _without(str(scene.get("text") or ""), fixed or [])
        own = [str(c) for c in (scene.get("claim_ids") or []) if str(c) in by_id]
        result.used.update(own)
        own_q = [q for cid in own for q in all_q[cid]]
        spans = _year_spans(own_q)
        for q in extract(text):
            if any(same(q, f) for f in own_q) or any(q.raw == f.raw for f in chosen):
                continue
            if q.unit == "years" and not q.approx and any(abs(q.value - s) < 1e-9 for s in spans):
                continue  # "3년 걸려"(착공 1970 · 준공 1973)
            other = None if not q.unit else next(
                (cid for cid, qs in all_q.items() if cid not in own and any(f.unit and same(q, f) for f in qs)), None)
            if other:
                result.links.setdefault(n, []).append(other)
                own.append(other)
                own_q += all_q[other]
                result.used.add(other)
                continue
            if own_script:
                result.issues.append(Issue(n, "number", q.raw, YELLOW, f"장면 {n}의 '{q.raw}'이(가) 맞는지 직접 확인해 주세요"))
                continue
            where = "이 장면이 가리킨 사실" if own else "사실 목록"
            result.issues.append(Issue(n, "number", q.raw, RED, f"장면 {n}의 '{q.raw}'는 {where}에 없는 값이에요"))
        names = [str(x) for x in (scene.get("names") or []) if str(x).strip()]
        for name in dict.fromkeys(names + latin_names(text)):
            key = norm(name)
            if not key or key in GENERIC_NAMES or key in corpus:
                continue
            if own_script:
                result.issues.append(Issue(n, "name", name, YELLOW, f"장면 {n}의 이름 '{name}'이(가) 맞는지 직접 확인해 주세요"))
                continue
            result.issues.append(Issue(n, "name", name, RED, f"장면 {n}의 이름 '{name}'이(가) 사실 목록에 없어요"))
        for word in dict.fromkeys(strong_words(text)):
            if own:
                for cid in own:
                    result.claim_yellow.setdefault(cid, []).append(f"센 표현('{word}', 장면 {n}): 기준·범위를 사람이 확인해요")
            else:
                result.issues.append(Issue(n, "strong", word, YELLOW,
                                           f"장면 {n}의 센 표현 '{word}'에 근거 사실이 없어요. 낮추거나 직접 확인해 주세요"))
    return result


# ---------- 색 ----------

def domain(url: str) -> str:
    """대략의 등록 도메인(www. 빼고, go.kr·co.kr 같은 2단계는 세 마디)."""
    host = (urlsplit(str(url or "")).hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    labels = host.split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in (
            "co", "or", "go", "ac", "ne", "re", "pe", "com", "net", "org", "gov", "edu", "mil", "seoul", "busan"):
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def where(source: dict) -> str:
    """출처가 실제로 있는 주소: 열어 봤으면 redirect 뒤 주소(final_url), 아니면 적힌 주소."""
    return str(source.get("final_url") or source.get("url") or "")


def weak_source(source: dict) -> bool:
    """단독 근거로 인정하지 않는 출처(종류가 wiki·blog이거나 그런 도메인, redirect 뒤 주소 기준)."""
    host = domain(where(source))
    full = (urlsplit(where(source)).hostname or "").lower()
    return source.get("kind") in WEAK_KINDS or any(full == d or full.endswith("." + d) or host == d for d in WEAK_DOMAINS)


def color_claim(claim: dict, sources: dict[str, dict], verdict: dict | None, extra_yellow: list[str]) -> tuple[str, list[str]]:
    """사실 하나의 색과 까닭(설계 6-2 표)."""
    red: list[str] = []
    yellow: list[str] = []
    evidence = [e for e in (claim.get("evidence") or []) if isinstance(e, dict)]
    cited = [(e, sources.get(str(e.get("source_id")))) for e in evidence]
    cited = [(e, s) for e, s in cited if s is not None]
    if not cited:
        red.append("출처가 없어요")
    good_domains: dict[str, str] = {}  # 도메인 → 구절(같은 구절을 베낀 두 곳은 하나로)
    good_kinds: list[str] = []
    gone: list[str] = []  # 없는 주소(404·없는 이름)·내부 주소
    for item, source in cited:
        name = source.get("title") or source.get("url")
        fail = source.get("fail") or ""
        if fail == "refused":  # 내부 주소: 404와 달리 빼 주지 않는다
            red.append(f"내부 주소라 열지 않음({name}: {source.get('error') or fail})")
            continue
        if fail == "missing":
            gone.append(f"출처 주소가 열리지 않아요({name}: {source.get('error') or fail})")
            continue
        if not source.get("opened"):
            yellow.append(f"출처를 열어 보지 못했어요({name}: {source.get('error') or '확인 안 함'})")
            continue
        if weak_source(source):
            continue
        if item.get("found") is False:
            yellow.append(f"근거 구절을 출처 쪽에서 못 찾았어요({name})")
            continue
        if item.get("found") is None:
            yellow.append(f"출처 글을 읽지 못해 구절을 대조하지 못했어요({name})")
            continue
        quote = norm(item.get("quote") or "")
        dom = domain(where(source))
        if dom in good_domains or (quote and quote in good_domains.values()):
            continue
        good_domains[dom] = quote
        good_kinds.append(str(source.get("kind") or "other"))
    # 없는 주소: 근거가 전부 그렇면 빨강(지어낸 주소일 수 있다). 하나만 그렇면 그 출처만 빼고 나머지로 매기되,
    # 확인된 1차 자료가 없으면 노랑
    if cited and len(gone) == len(cited):
        red += gone
    elif gone and not any(k in PRIMARY_KINDS for k in good_kinds):
        yellow += gone
    if cited and all(weak_source(s) for _, s in cited):
        red.append("인정하는 출처가 없어요(나무위키·블로그·영상 등은 단서로만 써요)")
    article = basis_published(claim.get("basis") or "")
    values = [(str(e.get("value") or ""), str(s.get("published") or article)) for e, s in cited
              if str(e.get("value") or "").strip()]
    shown = ', '.join(dict.fromkeys(v for v, _ in values))
    dated = [(value, absolute_dates(value, published)) for value, published in values]
    for i, (a, abs_a) in enumerate(dated):
        for b, abs_b in dated[i + 1:]:
            if norm(a) == norm(b) and abs_a == abs_b:
                continue
            if abs_a is None or abs_b is None:
                yellow.append(f"'지난해' 같은 말은 기사 날짜를 몰라 견주지 못했어요({shown}). 직접 확인해 주세요")
            elif not values_agree(abs_a, abs_b):
                red.append(f"출처끼리 값이 달라요({shown})")
    if not red:
        if len(good_domains) < 2:
            yellow.append("서로 다른 곳의 확인된 출처가 2개가 안 돼요")
        elif not any(k in PRIMARY_KINDS for k in good_kinds):
            yellow.append("출처가 백과·언론 같은 2차 자료뿐이에요")
    if claim.get("kind") in ("principle", "definition"):
        yellow.append("원리·정의 설명은 숫자로 대조할 수 없어 사람이 확인해요")
    if strong_words(claim.get("text") or ""):
        yellow.append("'최초·최대' 같은 센 표현: 기준 시점·범위를 확인해요")
    verdict = verdict or {}
    judged = verdict.get("verdict")
    note = str(verdict.get("note") or "").strip()
    if judged == MISMATCH:
        red.append("다른 모델이 '불일치'로 봤어요" + (f": {note}" if note else ""))
    elif judged != MATCH:
        yellow.append("다른 모델이 확인하지 못했어요" + (f": {note}" if note else ""))
    yellow += extra_yellow
    if red:
        return RED, list(dict.fromkeys(red + yellow))
    if yellow:
        return YELLOW, list(dict.fromkeys(yellow))
    return GREEN, []


def apply(research: dict, scenes: list[dict], verdicts: dict | None = None, topic: str = "", title: str = "",
          keep_confirmed: bool = True, fixed: list[str] | None = None) -> tuple[dict, list[dict]]:
    """색을 매긴 research와(사실 번호를 이은) scenes를 새로 돌려준다.

    verdicts가 None이면 지난 검증의 다른 모델 판정(claims[].model)을 그대로 쓴다(사람이 문장을 고친 뒤 코드 대조만 다시).
    keep_confirmed: 색과 까닭이 그대로인 노랑은 [직접 확인함]을 남긴다."""
    research = dict(research or {})
    sources = {str(s.get("id")): s for s in (research.get("sources") or []) if isinstance(s, dict)}
    claims = [dict(c) for c in (research.get("claims") or []) if isinstance(c, dict)]
    scenes = [dict(s) for s in scenes or []]
    comparison = compare(scenes, claims, topic, title, fixed, own_script=bool(research.get("pasted")))
    for index, scene in enumerate(scenes, start=1):
        n = int(scene.get("n") or index)
        if comparison.links.get(n):
            scene["claim_ids"] = list(dict.fromkeys([*(scene.get("claim_ids") or []), *comparison.links[n]]))
    texts = {int(s.get("n") or i): str(s.get("text") or "") for i, s in enumerate(scenes, start=1)}
    model_by_id = {}
    if verdicts is not None:
        uses: dict[str, list[dict]] = {}  # 사실 → 다른 모델이 '이 사실에 기댄다'고 본 장면(그때 글과 함께)
        for item in verdicts.get("uses") or []:
            if isinstance(item, dict):
                n = int(item.get("n") or 0)
                for cid in item.get("claim_ids") or []:
                    if n in texts:
                        uses.setdefault(str(cid), []).append({"n": n, "text": texts[n]})
        for item in verdicts.get("claims") or []:
            if isinstance(item, dict) and item.get("id"):
                model_by_id[str(item["id"])] = {"verdict": str(item.get("verdict") or UNKNOWN),
                                                "note": str(item.get("note") or "")[:300]}
        for claim in claims:  # 판정(claims)에 없는 번호여도 사실 목록에 있으면 기대는 장면을 붙인다
            cid = str(claim.get("id"))
            model_by_id[cid] = {**model_by_id.get(cid, {"verdict": UNKNOWN, "note": ""}), "scenes": uses.get(cid, [])}
    for claim in claims:
        cid = str(claim.get("id"))
        model = model_by_id.get(cid) if verdicts is not None else claim.get("model")
        claim["model"] = model or {"verdict": UNKNOWN, "note": ""}
        old_color, old_reasons, old_confirmed = claim.get("color"), claim.get("reasons"), claim.get("confirmed")
        color, reasons = color_claim(claim, sources, claim["model"], comparison.claim_yellow.get(cid, []))
        claim["color"], claim["reasons"] = color, reasons
        # 쓰는 사실: 장면이 가리킨 번호(코드가 이은 것 포함) + 다른 모델이 기댄다고 본 장면.
        # 모델이 본 장면은 사람이 글을 고쳐도 계속 기대는 것으로 본다(보수적). 풀리는 건 다음 검증에서 모델이 뺄 때뿐
        claim["used"] = cid in comparison.used or bool(claim["model"].get("scenes"))
        claim["confirmed"] = bool(keep_confirmed and old_confirmed and color == YELLOW
                                  and old_color == YELLOW and old_reasons == reasons)
    old_issues = {i.get("key"): i for i in (research.get("script_issues") or []) if isinstance(i, dict)}
    issues = []
    model_scene_issues = []
    if verdicts is not None:
        for item in verdicts.get("scenes") or []:
            if isinstance(item, dict) and str(item.get("problem") or "").strip():
                model_scene_issues.append(Issue(int(item.get("n") or 0), "model", str(item["problem"])[:200], YELLOW,
                                                f"다른 모델: 장면 {item.get('n')} — {str(item['problem'])[:200]}"))
    else:
        texts = {int(s.get("n") or i): str(s.get("text") or "") for i, s in enumerate(scenes, start=1)}
        for old in old_issues.values():
            if old.get("kind") == "model" and old.get("scene_text") == texts.get(int(old.get("scene") or 0)):
                model_scene_issues.append(Issue(int(old["scene"]), "model", old["text"], YELLOW, old["message"]))
    # 뺀 사실(review.remove_claim)에 기댔던 문장은 고치기 전까지 빨강: 근거를 뺀 말이 그대로 나가지 않게
    removed_issues = {}
    for item in research.get("removed") or []:
        for n, text in texts.items():
            if isinstance(item, dict) and text == item.get("scene_text"):
                removed_issues[n] = Issue(n, "removed", str(item.get("text") or "")[:200], RED,
                                          f"장면 {n}은(는) 뺀 사실('{str(item.get('text') or '')[:80]}')에 기댄 문장이에요. 문장을 고쳐 주세요")
    for number, issue in enumerate(comparison.issues + model_scene_issues + list(removed_issues.values()), start=1):
        key = issue.key()
        old = old_issues.get(key) or {}
        issues.append({
            "id": f"p{number}", "key": key, "scene": issue.scene, "kind": issue.kind, "text": issue.text,
            "color": issue.color, "message": issue.message, "scene_text": texts.get(issue.scene, ""),
            "confirmed": bool(keep_confirmed and issue.color == YELLOW and old.get("confirmed")
                              and old.get("scene_text") == texts.get(issue.scene, "")),
        })
    research["claims"] = claims
    research["script_issues"] = issues
    research["checked_at"] = _now().isoformat()
    return research, scenes


def summary(research: dict) -> dict:
    """색 개수(화면 위 줄: 초록 6 · 노랑 2 · 빨강 1)."""
    counts = {GREEN: 0, YELLOW: 0, RED: 0}
    for item in [*(research or {}).get("claims", []), *(research or {}).get("script_issues", [])]:
        if isinstance(item, dict) and item.get("color") in counts:
            counts[item["color"]] += 1
    return counts
