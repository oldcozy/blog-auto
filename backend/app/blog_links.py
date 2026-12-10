"""네이버 블로그 글 주소 검사(클립 올리기 탭과 글 화면이 함께 쓴다)."""

from urllib.parse import urlsplit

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
