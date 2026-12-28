"""말로 할 때 쓰지 않는 글말(#175). 낱말 목록은 여기 한곳에 둔다: 대본 지시문의 말투 규칙과 코드 검사(app/ai/story, 주제 후보)가 같이 쓴다.

보통 말이 걸리지 않게 좁게 본다: "연유"는 우유로 만든 연유가 있어 "그 연유"처럼 가리키는 말이 붙은 것만, "에 있어서"는 "냉장고에 있어서"가
있어 "~에 있어서는"처럼 글말이 분명한 꼴만 건다. 따옴표 안의 말(남의 말·제품 이름)과 고유명사(names)는 보지 않는다."""

import re

# (이름, 찾는 꼴, 대신 쓸 말)
WORDS = (
    ("까닭", re.compile(r"까닭"), "\"이유\"·\"때문\""),
    ("허나", re.compile(r"(?<![가-힣])허나(?![가-힣])"), "\"하지만\""),
    ("하여", re.compile(r"(?<![가-힣])하여(?=[\s,])"), "\"그래서\""),
    ("연유", re.compile(r"(?<![가-힣])(?:그|이|이런|그런|어떤|무슨)\s?연유(?!우)"), "\"이유\""),
    ("이로 인해", re.compile(r"(?<![가-힣])이로 ?인(?:해|한|하여)"), "\"그래서\"·\"이것 때문에\""),
    ("~하는 바", re.compile(r"하는 바(?:입니다|이다|이며|인데|[를가]?(?![가-힣]))"), "\"~하는 것\""),
    ("~에 있어서", re.compile(r"에 있어서(?:는|도|의)|에 있어서? (?:가장 )?(?:중요|핵심|필수|결정적)"), "\"~에서\"·\"~할 때\""),
)

_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|'[^']*'|‘[^’]*’|「[^」]*」|『[^』]*』|《[^》]*》|〈[^〉]*〉")

# 대본 지시문의 말투 규칙(app/ai/story.rules)
RULE = ("- 친구에게 말로 할 때 쓰는 낱말만 씁니다. 글에서만 쓰는 낱말(" + ", ".join(name for name, _, _ in WORDS) + " 등)은 쓰지 않습니다.\n"
        "  \"까닭이 그릇에 있던 사례가 있는데\"처럼 명사로 뭉친 문장도 \"그릇 소리가 싫어서 피한 개도 있었죠\"처럼 누가 무엇을 했는지로 풉니다.")


def found(text: str, names=()) -> list[str]:
    """글에 든 글말 이름(WORDS 차례)."""
    body = _QUOTED.sub(" ", str(text or ""))
    for name in names or ():
        if str(name).strip():
            body = body.replace(str(name), " ")
    return [word for word, pattern, _ in WORDS if pattern.search(body)]


def instead(word: str) -> str:
    return next(better for name, _, better in WORDS if name == word)
