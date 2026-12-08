"""올리기 단계 설명란 글(12-08 '추가 7', docs/tasks/clips.md '레퍼런스').

실제 쇼츠 22편은 영상 안에 위치·'블로그에' 안내를 넣지 않고 설명란에 적었다. 그래서 설명란은
한 줄 요약 → 📍가게 이름 / 📍위치(주소에서, 없으면 뺌) / 가격(설명글 둘째 줄부터, 있으면) → 블로그 안내 → (해시태그는 화면이 올릴 곳마다 붙임).
이모지는 설명란에만 쓰고 영상에는 그리지 않는다.
"""

import re

BLOG_LINE = "자세한 후기는 블로그에 있어요"
DESCRIPTION_MAX = 1800  # 인스타 릴스 설명 2200자(해시태그 포함) 안쪽으로 넉넉히. 유튜브 5000자, 네이버 클립은 더 짧지 않다
_BLOG_SENTENCE = re.compile(r"\s*[^.!?。\n]*블로그[^.!?。\n]*[.!?。]?")


def description(caption: str, name: str, area: str) -> str:
    """설명글(AI가 쓴 한 줄 요약, 둘째 줄부터는 가격 같은 덧붙임)과 가게 이름·동네로 설명란 글을 만든다.
    설명글 안의 '블로그에 적어 뒀어요' 같은 문장은 빼고 맨 아래 한 줄로 모은다."""
    lines = [_BLOG_SENTENCE.sub("", line).strip() for line in (caption or "").splitlines()]
    lines = [line for line in lines if line]
    summary, extras = (lines[0], lines[1:]) if lines else ("", [])
    name, area = (name or "").strip(), (area or "").strip()
    place = [f"📍{name}"] if name else []
    if area and area not in name:
        place.append(f"📍{area}")
    place += extras
    blocks = [block for block in (summary, "\n".join(place), BLOG_LINE) if block]
    return "\n\n".join(blocks)[:DESCRIPTION_MAX]
