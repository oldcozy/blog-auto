"""참고 블로그: 공개된 네이버 블로그 글에서 '구성 뼈대'만 뽑는다.

문장과 내용은 저장하지 않는다(저작권, 검색 유사 문서 위험). 남기는 것은 블록 종류, 정렬, 강조(굵게, 색, 크기),
줄 수와 줄 길이, 사진, 구분선, 스티커, 지도 위치뿐이다. 이 뼈대를 지시문에 넣어 비슷한 리듬으로 꾸미게 한다.
네이버 로그인이나 브라우저 자동화 없이 일반 HTTP 요청으로 공개 글만 읽는다.
"""

import html
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass

FETCH_TIMEOUT_SECONDS = 15
MAX_HTML_BYTES = 3 * 1024 * 1024
USER_AGENT = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Mobile Safari/537.36"

# 참고 글에서 자주 쓰는 강조 색을 지시문의 색 이름으로 바꾼다. 나머지 색은 '색'으로만 남긴다.
COLOR_NAMES = {"#0076c8": "파랑", "#f02c8c": "분홍", "#93338f": "보라", "#b7b7b7": "회색", "#999999": "회색", "#888888": "회색"}


class ReferenceError_(ValueError):
    """참고 글을 읽지 못함. 메시지는 사용자 화면에 그대로 보인다."""


@dataclass
class Reference:
    url: str  # 정규화한 모바일 글 주소
    title: str
    skeleton: str


def normalize_url(raw: str) -> tuple[str, str]:
    """네이버 블로그 글 주소에서 (blogId, logNo)를 뽑는다. 네이버 블로그가 아니면 거절한다."""
    url = urllib.parse.urlparse(raw.strip())
    host = (url.hostname or "").lower()
    if url.scheme not in ("http", "https") or host not in ("blog.naver.com", "m.blog.naver.com"):
        raise ReferenceError_("네이버 블로그 글 주소만 등록할 수 있습니다 (blog.naver.com 또는 m.blog.naver.com)")
    query = urllib.parse.parse_qs(url.query)
    if "blogId" in query and "logNo" in query:
        blog_id, log_no = query["blogId"][0], query["logNo"][0]
    else:
        parts = [p for p in url.path.split("/") if p]
        if len(parts) < 2:
            raise ReferenceError_("글 하나의 주소를 넣어 주세요 (예: https://m.blog.naver.com/아이디/글번호)")
        blog_id, log_no = parts[0], parts[1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", blog_id) or not re.fullmatch(r"\d{5,20}", log_no):
        raise ReferenceError_("글 주소에서 블로그 아이디와 글 번호를 찾지 못했습니다")
    return blog_id, log_no


def fetch(raw_url: str) -> Reference:
    blog_id, log_no = normalize_url(raw_url)
    url = f"https://m.blog.naver.com/PostView.naver?blogId={blog_id}&logNo={log_no}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            page = response.read(MAX_HTML_BYTES).decode("utf-8", errors="replace")
    except OSError as exc:
        raise ReferenceError_(f"글을 불러오지 못했습니다: {exc}") from exc
    skeleton = extract_skeleton(page)
    if not skeleton:
        raise ReferenceError_("글 본문을 찾지 못했습니다. 공개 글인지, 스마트에디터로 쓴 글인지 확인해 주세요")
    return Reference(url=f"https://m.blog.naver.com/{blog_id}/{log_no}", title=extract_title(page) or f"{blog_id}/{log_no}", skeleton=skeleton)


def extract_title(page: str) -> str:
    match = re.search(r'<meta property="og:title" content="([^"]*)"', page)
    return html.unescape(match.group(1)).strip()[:200] if match else ""


def _text(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).replace("​", "").strip()


def _line_style(classes: str, inner: str) -> str:
    """문단 한 줄의 꾸밈을 '가운데 굵게 파랑 24' 같은 말로."""
    parts = []
    if "align-center" in classes:
        parts.append("가운데")
    elif "align-right" in classes:
        parts.append("오른쪽")
    if re.search(r"font-weight:\s*bold|<b>|<strong|se-weight-bold", inner):
        parts.append("굵게")
    colors = {c.lower() for c in re.findall(r"color:\s*(#[0-9a-fA-F]{6})", inner)}
    names = sorted({COLOR_NAMES.get(c, "색") for c in colors})
    parts += names
    if "background-color" in inner:
        parts.append("형광펜")
    size = re.search(r"se-fs-?fs(\d+)|se-fs(\d+)", inner)
    if size:
        value = size.group(1) or size.group(2)
        if value not in ("15", "16"):
            parts.append(f"크기{value}")
    return " ".join(parts) or "기본"


def _text_component(segment: str) -> list[str]:
    """텍스트 컴포넌트를 '같은 꾸밈의 연속 줄' 묶음으로 요약한다. 내용 대신 줄 수와 평균 길이만 남긴다."""
    out: list[str] = []
    group_style, group_lengths = None, []

    def flush() -> None:
        if group_lengths:
            avg = round(sum(group_lengths) / len(group_lengths))
            out.append(f"[{group_style}] {len(group_lengths)}줄 (줄당 약 {avg}자)")

    for classes, inner in re.findall(r'<p class="se-text-paragraph([^"]*)"[^>]*>(.*?)</p>', segment, re.S):
        text = _text(inner)
        if not text:
            flush()
            group_style, group_lengths = None, []
            continue
        if "⭐" in text or "★" in text:
            style = "별점 줄"
        elif text.startswith("#") and text.count("#") >= 3:
            style = "해시태그 줄"
        else:
            style = _line_style(classes, inner)
        if style != group_style:
            flush()
            group_style, group_lengths = style, []
        group_lengths.append(len(text))
    flush()
    return out


def extract_skeleton(page: str) -> str:
    start = page.find("se-main-container")
    if start < 0:
        return ""
    lines: list[str] = []
    photos = 0
    for part in re.split(r'<div class="se-component se-', page[start:])[1:]:
        kind = re.match(r"[a-zA-Z]+", part)
        kind = kind.group(0) if kind else ""
        segment = part[:20000]
        if kind == "text":
            lines += _text_component(segment)
        elif kind in ("image", "imageGroup", "imageStrip"):
            photos += 1
            lines.append("[사진]" if kind == "image" else "[사진 여러 장 묶음]")
        elif kind == "horizontalLine":
            lines.append("[구분선]")
        elif kind == "sticker":
            lines.append("[스티커] (네이버 스티커: 사용자가 직접 넣음)")
        elif kind in ("placesMap", "places", "map"):
            lines.append("[지도]")
        elif kind == "quotation":
            lines.append("[인용구]")
        elif kind:
            lines.append(f"[{kind}]")
    if photos and lines and lines[0].startswith("[사진"):
        lines[0] += " ← 첫 사진(대표 이미지일 수 있음)"
    # 같은 표시가 연달아 나오면 하나로 줄인다(사진은 셈)
    merged: list[str] = []
    for line in lines:
        if merged and line == merged[-1] and not line.startswith("[사진"):
            continue
        merged.append(line)
    return "\n".join(merged)[:6000]
