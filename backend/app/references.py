"""참고 블로그: 공개된 네이버 블로그 글에서 '구성 뼈대'만 뽑는다.

문장과 내용은 저장하지 않는다(저작권, 검색 유사 문서 위험). 남기는 것은 블록 종류, 정렬, 강조(굵게, 색, 크기),
줄 수와 줄 길이, 사진, 구분선, 스티커, 지도 위치뿐이다. 이 뼈대를 지시문에 넣어 비슷한 리듬으로 꾸미게 한다.
네이버 로그인이나 브라우저 자동화 없이 일반 HTTP 요청으로 공개 글만 읽는다.
"""

import html
import http.client
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

FETCH_TIMEOUT_SECONDS = 15
MAX_HTML_BYTES = 3 * 1024 * 1024
RETRY_LATER = "글을 불러오지 못했어요. 잠시 뒤 다시 등록해 주세요"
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
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 403, 404, 410):
            raise ReferenceError_("글을 찾지 못했어요. 주소와 공개 글인지 확인하고 다시 등록해 주세요") from exc
        raise ReferenceError_(RETRY_LATER) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ReferenceError_(RETRY_LATER) from exc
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


# ---- 지시문에 넣기 전에 뼈대를 이번 글에 맞게 줄이기 (저장된 뼈대는 그대로 둔다) ----

_TEXT_LINE = re.compile(r"^\[(?P<style>[^\]]+)\] (?P<n>\d+)줄 \(줄당 약 (?P<avg>\d+)자\)$")
# 이 글자만으로 된 꾸밈은 '그냥 글 문단'으로 본다(사진마다 반복되는 틀의 재료)
_PLAIN_WORDS = {"기본", "가운데", "왼쪽", "오른쪽"}


@dataclass
class _Line:
    kind: str  # "photo" | "text" | "mark"
    label: str  # text면 꾸밈(예: "가운데 굵게"), mark면 표시 전체(예: "[구분선]")
    lines: int = 0
    chars: int = 0  # 줄 길이 합

    @property
    def plain(self) -> bool:
        return self.kind == "text" and set(self.label.split()) <= _PLAIN_WORDS

    def render(self) -> str:
        if self.kind == "photo":
            return "[사진]"
        if self.kind == "text":
            return f"[{self.label}] {self.lines}줄 (줄당 약 {round(self.chars / self.lines)}자)"
        return self.label


def _parse(skeleton: str) -> list[_Line]:
    """뼈대 줄을 읽는다. 첫 사진(대표 이미지)과 스티커는 따라 하지 않으므로 빼고, 같은 꾸밈의 연속 줄은 합친다."""
    items: list[_Line] = []
    for raw in skeleton.splitlines():
        line = raw.strip()
        if not line or line.startswith("[스티커]") or "← 첫 사진" in line:
            continue
        if line.startswith("[사진"):
            items.append(_Line("photo", "[사진]"))
            continue
        match = _TEXT_LINE.match(line)
        if match:
            style, n, avg = match["style"], int(match["n"]), int(match["avg"])
            if items and items[-1].kind == "text" and items[-1].label == style:
                items[-1].lines += n
                items[-1].chars += n * avg
            else:
                items.append(_Line("text", style, n, n * avg))
            continue
        if items and items[-1].kind == "mark" and items[-1].label == line:
            continue
        items.append(_Line("mark", line))
    return items


def _units(items: list[_Line]) -> tuple[list[_Line], list[list[_Line]]]:
    """(첫 사진 앞 부분, 사진 묶음 단위들). 단위 = 연달은 사진 + 다음 사진 전까지의 줄."""
    head: list[_Line] = []
    units: list[list[_Line]] = []
    for item in items:
        if item.kind == "photo" and (not units or any(i.kind != "photo" for i in units[-1])):
            units.append([item])
        elif units:
            units[-1].append(item)
        else:
            head.append(item)
    return head, units


def _is_repeat(unit: list[_Line]) -> bool:
    """사진 + 그냥 글 문단(+구분선)으로만 된 단위. 사진마다 반복되는 틀이다."""
    rest = [i for i in unit if i.kind != "photo"]
    return bool(rest) and all(i.plain or i.label == "[구분선]" for i in rest)


def _pattern(unit: list[_Line]) -> tuple[str, ...]:
    """단위의 모양(줄 수는 빼고 블록 순서만)."""
    shape: list[str] = []
    for item in unit:
        key = "[사진]" if item.kind == "photo" else (f"[{item.label}]" if item.kind == "text" else item.label)
        if not shape or shape[-1] != key:
            shape.append(key)
    return tuple(shape)


def _describe(units: list[list[_Line]]) -> str:
    """같은 모양의 단위들을 '[사진] → [기본] 1~3줄(줄당 약 40자) → [구분선]'처럼 한 줄로."""
    parts: list[str] = []
    for key in _pattern(units[0]):
        if key == "[사진]":
            counts = [sum(1 for i in u if i.kind == "photo") for u in units]
            parts.append("[사진]" if max(counts) == 1 else f"[사진] {min(counts)}~{max(counts)}장")
            continue
        texts = [i for u in units for i in u if i.kind == "text" and f"[{i.label}]" == key]
        if not texts:
            parts.append(key)
            continue
        per_unit = sorted(sum(i.lines for i in u if i.kind == "text" and f"[{i.label}]" == key) for u in units)
        # 튀는 값 하나 때문에 범위가 넓어지지 않게 가운데 절반만 보여 준다
        lo, hi = per_unit[len(per_unit) // 4], per_unit[(len(per_unit) * 3) // 4]
        avg = round(sum(i.chars for i in texts) / sum(i.lines for i in texts))
        parts.append(f"{key} {lo if lo == hi else f'{lo}~{hi}'}줄(줄당 약 {avg}자)")
    return " → ".join(parts)


def fit_skeleton(skeleton: str, photo_count: int) -> str:
    """저장된 뼈대를 이번 글(사진 photo_count장)에 맞게 줄인다.

    참고 글은 사진이 10장 넘게 이어지는 경우가 많아 그대로 주면 AI가 블록을 다 채우려고 같은 말을 되풀이한다.
    도입부, 사진마다 반복되는 틀(대표 1~2개), 마무리부로 정리하고 사진 수 차이를 알려 준다.
    본문에 해시태그 줄은 넣지 않으므로(태그는 따로 복사) 뼈대의 [해시태그 줄]은 버린다.
    """
    skeleton = "\n".join(line for line in skeleton.splitlines() if not line.strip().startswith("[해시태그"))
    items = _parse(skeleton)
    head, units = _units(items)
    # 알려 주는 장수에는 따라 하지 않는 첫 사진도 센다(참고 글 실제 장수)
    ref_photos = sum(1 for line in skeleton.splitlines() if line.strip().startswith("[사진"))
    if not units or not any(_is_repeat(u) for u in units):
        # 반복 틀을 찾지 못하면 합치기만 한 뼈대를 그대로 쓴다
        body = "\n".join(i.render() for i in items)
        return f"(참고 글은 사진 {ref_photos}장, 이번 글은 사진 {photo_count}장)\n{body}"

    start = next(n for n, u in enumerate(units) if _is_repeat(u))
    end = max(n for n, u in enumerate(units) if _is_repeat(u)) + 1
    intro = head + [i for u in units[:start] for i in u]
    middle = units[start:end]
    outro = [i for u in units[end:] for i in u]
    intro_photos = sum(1 for i in intro if i.kind == "photo")
    outro_photos = sum(1 for i in outro if i.kind == "photo")
    middle_photos = max(photo_count - intro_photos - outro_photos, 0)

    groups: dict[tuple[str, ...], list[list[_Line]]] = {}
    for unit in middle:
        groups.setdefault(_pattern(unit), []).append(unit)
    ranked = sorted(groups.values(), key=len, reverse=True)
    shown = [g for g in ranked[:2] if g is ranked[0] or len(g) >= 2]
    shown_units = {id(u) for g in shown for u in g}
    # 대표 틀에 안 든 단위에서 나온 특별한 블록(인용구, 색 줄 등)은 횟수만 이번 글 비율로 알려 준다
    extras: dict[str, int] = {}
    for unit in middle:
        if id(unit) in shown_units:
            continue
        for item in unit:
            if item.kind != "photo" and not item.plain and item.label != "[구분선]":
                key = item.label if item.kind == "mark" else f"[{item.label}] 줄"
                extras[key] = extras.get(key, 0) + 1
    scale = middle_photos / max(sum(1 for u in middle for i in u if i.kind == "photo"), 1)
    extras = {key: round(count * scale) for key, count in extras.items() if round(count * scale) > 0}

    if middle_photos:
        repeat_note = f"이번 글에서는 사진 {middle_photos}장에 맞춰 반복"
    else:
        repeat_note = "이번 글은 사진이 적어 이 틀은 빼고, 남는 [사진] 자리도 빼"
    lines = [
        f"(참고 글은 사진 {ref_photos}장, 이번 글은 사진 {photo_count}장. 참고 글을 이번 글 분량에 맞게 줄인 구성이야)",
        "<도입부>",
        *(i.render() for i in intro),
        f"<사진마다 반복되는 틀> 참고 글에서 {len(middle)}번 반복. {repeat_note}",
        *(f"- {_describe(g)}" for g in shown),
    ]
    if extras:
        notes = ", ".join(f"{key} {count}번" for key, count in extras.items())
        lines.append(f"- 틀 사이사이(이번 글 기준 최대): {notes}")
    lines += ["<마무리부>", *(i.render() for i in outro)] if outro else []
    return "\n".join(lines)
