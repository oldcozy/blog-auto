"""검색할 만한 해시태그 말 고르기(#259). AI를 부르지 않는 규칙이고, 형태소 분석 부품은 쓰지 않는다.

이름말로 보는 근거는 두 가지다. 하나는 같은 말이 서로 다른 조사와 함께(또는 조사 없이도) 나오는 것, 다른 하나는 주제 말 목록(BROAD)에
있는 것이다. 근거가 모자라면 넣지 않는다(적게 나와도 된다). 끝 글자가 조사처럼 보여도("도로"의 로) 그 말이 다른 자리에 그대로
나오면 통째로 이름말이 되고, 한 글자만 남는 꼴은 자르지 않는다.

대본 답에 함께 받은 해시태그(research["story"]["tags"])는 clean으로 걸러 쓴다.
"""

import re
from collections import Counter, defaultdict

WORD_MAX = 20
MODEL_MAX = 15  # 대본 답의 해시태그 하나 글자 수(문장은 버린다)
MODEL_KEEP = 6
TITLE_NOUNS = 3  # 규칙으로 뽑는 이름말 수
BODY_NOUNS = 2  # 그중 제목에 없는 말

_WORD = re.compile(r"[0-9A-Za-z가-힣]+")
_KEYWORD = re.compile(r"==(.+?)==")

# 앞의 것부터(긴 것 먼저) 맞춰 본다
JOSA = sorted(("에서는", "에서도", "에게서", "으로는", "이라는", "입니다", "이에요", "에서", "에게", "에는", "에도", "으로", "이랑",
               "처럼", "부터", "까지", "보다", "마다", "조차", "만큼", "이나", "라는", "이라", "이란", "예요", "인데", "은", "는", "이",
               "가", "을", "를", "에", "의", "와", "과", "도", "만", "로", "랑", "란", "나"), key=len, reverse=True)
# 풀이말 줄기에는 붙지 않는 조사(이름말이라는 센 근거)
STRONG = {"를", "에서", "에서는", "에서도", "에게", "에게서", "에는", "에", "의", "으로", "으로는", "과", "처럼", "입니다", "이에요",
          "예요", "이라는", "이란"}
# "가·와"는 풀이말에도 붙는다(올라가, 올라와): 아래 조사가 같이 보일 때만 센 근거
PAIRED = {"가", "와"}
PARTNERS = {"는", "은", "이", "을", "를", "에", "의", "에서", "에게", "에는", "에서는", "으로"}

STOP = frozenset("""
가지 가장 가게 거기 것도 경우 계속 그것 그곳 그대 그냥 그동안 그때 그런 그럼 그렇게 그리고 기준 까닭 나중 누구 다른 다시 다음 당시
대신 대부분 대한 덕분 덕에 동안 따로 때문 때문에 마지막 마찬가지 만큼 모두 모습 무엇 문제 바로 반대 방법 방식 부분 비밀 사람 사실
생각 서로 시작 실제 아래 아무 앞서 어느 어디 언제 얼마 여기 여러 여전 오늘 올해 왜 요즘 우리 원래 이것 이곳 이때 이런 이렇게
이번 이상 이야기 이유 이제 이후 자기 자리 자체 저것 저기 저절로 정도 정말 제대 지금 진짜 처음 최근 통해 특히 하나 하지만 한번
함께 항상 혼자 결과 내용 관련 주제 영상 장면 해당 만약 일단 마음대 마음 속으 앞으 뒤로 위로 아래로 옆으 쪽으 하기 보기 먹기 만들기
머무 서두 있는 하는 시대 시간 시각 하루 내일 어제
""".split())
# "A의 B"의 A가 이름말이 아닌 꼴
_LOOSE_OWNER = frozenset("우리 최고 최초 최대 대부분 하나 각자 서로 나만 그들 만약 뜻밖 절반".split())
_OF = re.compile(r"(?<![가-힣])([가-힣]{2,})의\s+([가-힣]+)")
NAME_MIN = 3  # 한 번만 나와도 이름으로 보는 글자 수
_VERB_END = ("하", "되", "했", "었", "았", "겠", "였", "없", "있", "같", "싶", "스러", "스럽", "에", "에서", "에게", "으로", "부터", "까지")
_SENTENCE_END = re.compile(r"(까요|나요|니다|는지|할까|을까|세요|어요|아요|해요|네요|거든요)$")

# 주제 말 → 함께 달 넓은 말. 여기 적힌 말은 그것만으로 이름말이다(제목에 한 번 나와도 단다)
BROAD = {
    "강아지": ("반려견",), "고양이": ("반려묘",), "주유기": ("주유소",), "주유소": ("자동차",), "자동차": ("자동차상식",),
    "인스타": ("SNS",), "유튜브": ("SNS",), "댓글": ("SNS",), "아이스크림": ("디저트",), "라면": ("음식",), "과자": ("음식",),
    "커피": ("음식",), "소주": ("술",), "소주병": ("술",), "맥주": ("술",), "포트홀": ("도로",), "도로": ("교통",),
    "지하철": ("교통",), "비행기": ("여행",), "윗집": ("층간소음",), "아랫집": ("층간소음",), "층간소음": ("아파트",),
    "아파트": (), "편의점": (), "스마트폰": (), "냉장고": (), "에어컨": (), "세탁기": (), "신호등": ("교통",),
}


def clean(raw) -> list[str]:
    """대본 답의 해시태그: 낱말 속 띄어쓰기·기호를 없애고, 문장·숫자·겹치는 말은 버린다. 꼴이 틀리면 빈 목록."""
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        word = "".join(_WORD.findall(item))
        if (2 <= len(word) <= MODEL_MAX and not word.isdigit() and word not in STOP and not _SENTENCE_END.search(word)
                and word.casefold() not in {w.casefold() for w in out}):
            out.append(word)
    return out[:MODEL_KEEP]


def _splits(token: str):
    """(줄기, 붙은 조사). 조사 없는 꼴("")도 함께. 한 글자가 남는 자름은 하지 않는다."""
    yield token, ""
    for josa in JOSA:
        if token.endswith(josa) and len(token) - len(josa) >= 2:
            yield token[: -len(josa)], josa


def _usable(stem: str) -> bool:
    return (2 <= len(stem) <= WORD_MAX and not stem[0].isdigit() and stem not in STOP
            and not (stem[-1] >= "가" and stem.endswith(_VERB_END)))


def _is_noun(forms: set[str]) -> bool:
    if len(forms) < 2:
        return False
    return bool(forms & STRONG) or bool(forms & PAIRED and forms & PARTNERS)


def nouns(head: list[str], body: list[str]) -> list[str]:
    """head(제목·주제)와 body(대본·확인한 사실)에서 이름말. head에 나온 것이 앞(나온 차례), 그다음 body에 많이 나온 것."""
    head_tokens = [t for text in head for t in _WORD.findall(text)]
    body_tokens = [t for text in body for t in _WORD.findall(_KEYWORD.sub(r"\1", text))]
    marked = [t for text in body for found in _KEYWORD.findall(text) for t in _WORD.findall(found)]
    forms: dict[str, set[str]] = defaultdict(set)
    count: Counter = Counter()
    for token in [*head_tokens, *body_tokens]:
        for stem, josa in _splits(token):
            forms[stem].add(josa)
            count[stem] += 1

    def confirmed(stem: str) -> bool:
        if not _usable(stem):
            return False
        if stem.isascii():  # 영어 말(SNS, AI)은 조사와 섞일 일이 없다: 두 번 넘게 나오면 된다
            return count[stem] >= 2
        return stem in BROAD or _is_noun(forms[stem])

    def best(token: str) -> str:
        found = [stem for stem, _ in _splits(token) if confirmed(stem)]
        if token.isascii() and _usable(token):
            return token
        return max(found, key=lambda s: (s in BROAD, count[s], len(s)), default="")

    out: list[str] = []
    for token in head_tokens:
        if (stem := best(token)) and stem not in out:
            out.append(stem)
    out = out[:TITLE_NOUNS]
    emphasized = {stem for token in marked for stem, _ in _splits(token)}
    rest: list[str] = []
    for token in body_tokens:
        stem = best(token)
        if stem and stem not in out and stem not in rest and count[stem] >= 3:
            rest.append(stem)
    rest.sort(key=lambda s: (s not in emphasized, -count[s]))
    return out + rest[: min(BODY_NOUNS, TITLE_NOUNS - len(out))]


def of_phrase(head: list[str], body: list[str]) -> list[str]:
    """제목의 "A의 B"(#294): 붙여 쓴 한 낱말("제야의종소리")과, 글에서 B 앞에 붙어 B를 꾸미는 이름("보신각 종").

    이름은 조사 없이 세 글자 넘는 말만 본다. 자신 없으면 빈 목록이다."""
    found = next((m for text in head for m in _OF.finditer(text)), None)
    if not found:
        return []
    owner, thing = found[1], found[2]
    thing = min((stem for stem, josa in _splits(thing) if josa), key=len, default=thing)
    if owner in STOP or owner in _LOOSE_OWNER or thing in STOP or len(compound := f"{owner}의{thing}") > MODEL_MAX:
        return []
    names: Counter = Counter()
    for text in body:
        tokens = _WORD.findall(_KEYWORD.sub(r"\1", text))
        for name, after in zip(tokens, tokens[1:]):
            stems = {after, *(after[: -len(j)] for j in JOSA if after.endswith(j))}
            bare = [josa for _, josa in _splits(name)] == [""]
            if (bare and len(name) >= NAME_MIN and _usable(name) and name[-1] not in "는은을를던운한할인"
                    and any(x and thing.startswith(x) for x in stems)):
                names[name] += 1
    return [compound, *(name for name, _ in names.most_common(1))]


def broader(words: list[str]) -> list[str]:
    """고른 말에 맞는 넓은 말(겹치지 않게)."""
    out: list[str] = []
    for word in words:
        for wide in BROAD.get(word, ()):
            if wide not in words and wide not in out:
                out.append(wide)
    return out
