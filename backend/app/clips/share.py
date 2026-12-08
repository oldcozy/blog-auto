"""올리기 단계 설명란 글(12-08 '추가 7', docs/tasks/clips.md '레퍼런스').

실제 쇼츠 22편은 영상 안에 위치·'블로그에' 안내를 넣지 않고 설명란에 적었다. 그래서 설명란은
한 줄 요약 → 📍가게 이름 / 📍위치(주소에서, 없으면 뺌) / 가격(설명글 둘째 줄부터, 있으면) → 블로그 안내 → (해시태그는 화면이 올릴 곳마다 붙임).
이모지는 설명란에만 쓰고 영상에는 그리지 않는다.

8단계(12-08, 블로그 조회수): 글에 네이버 블로그 글 주소(posts.blog_url)가 있으면 올릴 곳마다 블로그 줄을 다르게 쓴다.
- 네이버 클립: '자세한 후기는 블로그에 있어요' + 다음 줄에 주소
- 유튜브 쇼츠·인스타 릴스: 설명란 링크를 누를 수 없어(쇼츠는 2023-08-31부터, 릴스는 원래) 주소 대신 '프로필 링크' 안내
주소가 없으면 모두 예전 그대로. 길면 요약·📍줄 쪽을 줄이고 블로그 줄·주소는 자르지 않는다.
"""

import re
from urllib.parse import urlsplit

BLOG_LINE = "자세한 후기는 블로그에 있어요"
PROFILE_LINE = "자세한 후기는 프로필 링크의 블로그에 있어요"
PLACES = ("naver", "youtube", "instagram")  # 올리기 탭의 올릴 곳(화면 PLACES와 같은 키)
DESCRIPTION_MAX = 1800  # 인스타 릴스 설명 2200자(해시태그 포함) 안쪽으로 넉넉히. 유튜브 5000자, 네이버 클립은 더 짧지 않다
_BLOG_SENTENCE = re.compile(r"\s*[^.!?。\n]*블로그[^.!?。\n]*[.!?。]?")


BLOG_URL_MAX = 500  # posts.blog_url 길이
BLOG_HOSTS = ("blog.naver.com", "m.blog.naver.com", "naver.me")
BLOG_URL_ERROR = "네이버 블로그 글 주소를 붙여 주세요(blog.naver.com 또는 naver.me 주소)."


def clean_blog_url(raw: str) -> str:
    """글 주소 칸 값: 앞뒤 공백을 빼고, 빈 값(지우기)이나 네이버 블로그 주소만. 틀리면 ValueError(BLOG_URL_ERROR)."""
    value = (raw or "").strip()
    if not value:
        return ""
    parts = urlsplit(value)
    if (len(value) > BLOG_URL_MAX or parts.scheme.lower() not in ("http", "https")
            or (parts.hostname or "").lower() not in BLOG_HOSTS or any(ch.isspace() for ch in value)):
        raise ValueError(BLOG_URL_ERROR)
    return value


def blog_block(place: str, blog_url: str) -> str:
    """설명란 맨 아래 블로그 줄(올릴 곳·주소에 따라)."""
    blog_url = (blog_url or "").strip()
    if not blog_url:
        return BLOG_LINE
    if place == "naver":
        return f"{BLOG_LINE}\n{blog_url}"
    return PROFILE_LINE


def description(caption: str, name: str, area: str, blog_url: str = "", place_key: str = "") -> str:
    """설명글(AI가 쓴 한 줄 요약, 둘째 줄부터는 가격 같은 덧붙임)과 가게 이름·동네로 설명란 글을 만든다.
    설명글 안의 '블로그에 적어 뒀어요' 같은 문장은 빼고 맨 아래 블로그 줄(blog_block)로 모은다.
    place_key가 비면(올릴 곳을 모름) 주소와 상관없이 예전 블로그 줄."""
    lines = [_BLOG_SENTENCE.sub("", line).strip() for line in (caption or "").splitlines()]
    lines = [line for line in lines if line]
    summary, extras = (lines[0], lines[1:]) if lines else ("", [])
    name, area = (name or "").strip(), (area or "").strip()
    place = [f"📍{name}"] if name else []
    if area and area not in name:
        place.append(f"📍{area}")
    place += extras
    tail = blog_block(place_key, blog_url) if place_key else BLOG_LINE
    head = "\n\n".join(block for block in (summary, "\n".join(place)) if block)
    head = head[:max(DESCRIPTION_MAX - len(tail) - 2, 0)].rstrip()  # 길면 앞쪽을 줄이고 블로그 줄·주소는 그대로
    return "\n\n".join(block for block in (head, tail) if block)


def descriptions(caption: str, name: str, area: str, blog_url: str) -> dict[str, str]:
    """올릴 곳마다 설명란 글."""
    return {key: description(caption, name, area, blog_url, key) for key in PLACES}
