"""숏폼 글자·숫자 카드(visual.kind = card, 이슈 #75). 1080×1920 세로 그림 한 장.

- 그림 속 글자는 AI가 만들지 않는다(설계 6-5). 연도·수치·이름·짧은 문구는 써봄이 이 카드로 그린다.
- 큰 글자(숫자·연도·짧은 문구)는 아주 굵은 제목 글꼴(검은고딕), 작은 글자는 클립 자막과 같은 굵은 본문 글꼴(나눔스퀘어 B).
  검은고딕에 없는 글자가 있으면 큰 글자도 굵은 본문 글꼴로 그린다. 그 전에 비슷한 글자로 바꾸고(℃ → 도 등, 이슈 #94:
  ℃ 하나 때문에 큰 숫자가 가는 글꼴로 바뀌었다) 그래도 글꼴에 없는 글자는 뺀다(app/shortform/glyphs.py).
- 자막이 화면 가운데 55~60% 높이에 얹히므로(레퍼런스 실측, 이슈 #67 [메인]) 카드 글자는 그보다 위(25~48%)에 둔다.
- 카드 문구: 사람이 적은 것(asset.prompt, 첫 줄 = 큰 글자, 둘째 줄 = 작은 글자)이 먼저. 없으면 장면에 이어진 사실 중
  숫자·연도(값 + 단위), 그것도 없으면 장면 글의 ==강조== 낱말, 그것도 없으면 장면 글.
- 그림 카드(이슈 #114, 12-23 사용자 결정): 카드 장면도 Codex 그림을 그리면, 그 그림을 배경으로(꽉 채워 자르고 살짝 어둡게)
  위에 큰 글자를 흰 글씨 + 검은 테두리(drawing.stroked_text)로, 그 아래 짧은 설명 한 줄. 검은 바탕 카드보다 조금 위
  (PHOTO_MAIN_TOP~PHOTO_SUB_BOTTOM)에 두어 자막 띠(55~60% 높이)와 멀다. 영상에서는 배경(backdrop)만 확대·이동하고 글자 층
  (text_layer)은 제자리에 얹는다(app/shortform/render.py). 그림이 없거나 열리지 않으면 검은 바탕 카드 그대로.
"""

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageOps

from app import drawing
from app.clips import richtext
from app.clips.scenes import strip_marks
from app.shortform import accent as accents
from app.shortform import glyphs

WIDTH, HEIGHT = 1080, 1920
BG_TOP = (24, 26, 33)
BG_BOTTOM = (8, 9, 12)
INK = (255, 255, 255)
SUB_INK = (205, 208, 216)
MAIN_MAX = 26  # 큰 글자 글자 수 상한(넘으면 줄임)
SUB_MAX = 60
MAIN_TOP, MAIN_BOTTOM = 0.25, 0.44  # 큰 글자를 둘 높이(화면 비율)
SUB_TOP = 0.45
SIDE = 90  # 좌우 여백(px)
NUMBER_KINDS = ("number", "year")
# 그림 카드(이슈 #114)
DIM = 0.62  # 배경 그림 밝기(1 = 그대로). 살짝 어둡게 해 흰 글자가 읽히게
PHOTO_MAIN_TOP, PHOTO_MAIN_BOTTOM = 0.20, 0.38  # 큰 글자를 둘 높이(화면 비율)
SUB_GAP = 30  # 큰 글자와 설명 사이(px)
PHOTO_SUB_BOTTOM = 0.46  # 작은 글자 한 줄이 넘지 않을 높이(자막 띠 55~60%보다 넉넉히 위)
MAIN_STROKE, SUB_STROKE = 14, 6  # 검은 테두리 굵기(px)
STROKE = (0, 0, 0, 255)
PHOTO_LIMIT = 2560  # 배경 그림을 열 때 긴 변 상한


@dataclass(frozen=True)
class CardText:
    main: str
    sub: str = ""
    accent: str = ""  # 장면 강조 색 이름(accent.py). 막대 색. 비면 key. 문구(asset.prompt)에는 들어가지 않는다

    def as_prompt(self) -> str:
        """asset.prompt에 넣는 꼴(첫 줄 큰 글자, 둘째 줄 작은 글자). 큰 글자가 비면 첫 줄이 빈다."""
        return self.main + ("\n" + self.sub if self.sub else "")


def _plain(text: str) -> str:
    return " ".join(strip_marks(str(text or "")).replace(" / ", " ").replace("/", " ").split())


SHORT_SUB = 34  # 설명을 적지 않은 카드의 기본 설명 길이(글자 수). 한두 줄에 들어가게 짧게(이슈 #116)


def short_sub(text: str) -> str:
    """장면 글 → 카드 설명으로 쓸 짧은 말: 첫 문장, 길면 SHORT_SUB자 안쪽 띄어쓰기에서 끊는다.
    문장 끝 부호(. ? ! 。)는 뒤가 띄어쓰기이거나 글 끝일 때만 끝으로 본다("0.3mm"·"3.14"의 점에서 끊지 않는다).
    길이로 자를 때도 숫자 바로 뒤의 띄어쓰기(숫자·단위 사이)에서는 끊지 않고, 끊을 곳이 없으면 자르지 않는다(두 줄 맞춤에 맡김)."""
    plain = _plain(text)
    for index, ch in enumerate(plain):
        if ch in ".?!。" and (index + 1 == len(plain) or plain[index + 1] == " "):
            plain = plain[:index + 1] if ch != "." else plain[:index]
            break
    if len(plain) <= SHORT_SUB:
        return plain
    best = 0
    for index, ch in enumerate(plain[:SHORT_SUB + 1]):
        if ch == " " and index >= SHORT_SUB // 2 and not plain[index - 1].isdigit():
            best = index
    return plain[:best].rstrip(" ,") if best else plain


def to_prompt(main: str, sub: str) -> str:
    """사람이 적은 문구 → asset.prompt(첫 줄 큰 글자, 둘째 줄 작은 글자). 둘 다 비면 빈 값(장면에서 고른다)."""
    main, sub = " ".join(str(main or "").split()), " ".join(str(sub or "").split())
    return CardText(main, sub).as_prompt() if main or sub else ""


def from_prompt(prompt: str) -> tuple[str, str]:
    """asset.prompt → (큰 글자, 작은 글자). 첫 줄이 비어 있으면 큰 글자는 장면에서 고른다."""
    lines = str(prompt or "").split("\n")
    return lines[0].strip()[:MAIN_MAX], " ".join(line.strip() for line in lines[1:] if line.strip())[:SUB_MAX]


def default_text(scene: dict, research: dict | None) -> CardText:
    """사람이 적은 문구가 없을 때 장면에서 고른 카드 문구."""
    text = str(scene.get("text") or "")
    accent = accents.of_scene(scene)
    claim_ids = set(scene.get("claim_ids") or [])
    for claim in (research or {}).get("claims") or []:
        if not isinstance(claim, dict) or claim.get("id") not in claim_ids or claim.get("kind") not in NUMBER_KINDS:
            continue
        value = str(claim.get("value") or "").strip()
        if value:
            unit = str(claim.get("unit") or "").strip()
            return CardText((value + unit)[:MAIN_MAX], short_sub(text), accent)
    if "==" in text:
        parts = text.split("==")
        marked = [part.strip() for index, part in enumerate(parts) if index % 2 == 1 and part.strip()]
        if marked and len(parts) % 2 == 1:
            return CardText(_plain(marked[0])[:MAIN_MAX], short_sub(text), accent)
    return CardText(_plain(text)[:MAIN_MAX] or "…", accent=accent)


def card_text(scene: dict, research: dict | None, prompt: str = "") -> CardText:
    main, sub = from_prompt(prompt)
    picked = default_text(scene, research)
    if main:
        return CardText(main, sub, picked.accent)
    return CardText(picked.main, sub or picked.sub, picked.accent)


def _main_font(text: str) -> str:
    display = richtext.display_font()
    if all(richtext.has_glyph(display, ch) for ch in text):
        return display
    return richtext.strong_font()


def _background() -> Image.Image:
    top = Image.new("RGB", (1, 2))
    top.putpixel((0, 0), BG_TOP)
    top.putpixel((0, 1), BG_BOTTOM)
    return top.resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR)


def _draw_lines(draw: ImageDraw.ImageDraw, lines: list[str], font, top: float, fill, gap: float = 0.12) -> float:
    """가운데 맞춤으로 줄을 쓰고 마지막 줄 아래 y를 돌려준다."""
    y = top
    for line in lines:
        left, upper, right, lower = draw.textbbox((0, 0), line, font=font)
        draw.text(((WIDTH - (right - left)) / 2 - left, y - upper), line, font=font, fill=fill)
        y += (lower - upper) + font.size * gap
    return y


def render(text: CardText) -> Image.Image:
    """카드 한 장(1080×1920 RGB)."""
    image = _background()
    draw = ImageDraw.Draw(image)
    main = glyphs.substitute(drawing.clean_text(text.main)) or "..."
    main_font_path = _main_font(main)
    main = glyphs.safe(main, (main_font_path,)) or "..."
    max_w = WIDTH - SIDE * 2
    lines, font = drawing.fit_text(main, main_font_path, max_w, 230, 90, max_lines=2)
    block_w, block_h = drawing.block_size(lines, font)
    room = (MAIN_BOTTOM - MAIN_TOP) * HEIGHT
    top = MAIN_TOP * HEIGHT + max(0.0, (room - block_h) / 2)
    bottom = _draw_lines(draw, lines, font, top, INK)
    bar_w = min(block_w, 360)
    bar_y = bottom + 18
    draw.rounded_rectangle(((WIDTH - bar_w) / 2, bar_y, (WIDTH + bar_w) / 2, bar_y + 12), radius=6, fill=accents.rgb(text.accent))
    sub = glyphs.safe(drawing.clean_text(text.sub), (richtext.strong_font(),))
    if sub:
        sub_lines, sub_font = drawing.fit_text(sub, richtext.strong_font(), max_w, 64, 40, max_lines=2)
        _draw_lines(draw, sub_lines, sub_font, max(SUB_TOP * HEIGHT, bar_y + 60), SUB_INK, gap=0.25)
    return image


# ---------- 그림 카드(이슈 #114) ----------

def backdrop(path: Path) -> Image.Image:
    """그림 카드 배경(1080×1920 RGB): 그림을 세로 화면에 꽉 차게 가운데 기준으로 자르고 DIM만큼 어둡게.
    열 수 없으면 drawing.PHOTO_ERRORS 중 하나."""
    image = drawing.open_photo(path, PHOTO_LIMIT)
    image = ImageOps.fit(image, (WIDTH, HEIGHT), Image.Resampling.BICUBIC)
    return ImageEnhance.Brightness(image).enhance(DIM)


def _stroked_lines(draw: ImageDraw.ImageDraw, lines: list[str], font, top: float, stroke: int, gap: float = 0.12) -> float:
    """가운데 맞춤 흰 글씨 + 검은 테두리로 줄을 쓰고 마지막 줄 아래 y를 돌려준다."""
    y = top
    for line in lines:
        left, upper, right, lower = draw.textbbox((0, 0), line, font=font)
        drawing.stroked_text(draw, ((WIDTH - (right - left)) / 2 - left, y - upper), line, font,
                             fill=INK + (255,), stroke_width=stroke, stroke_fill=STROKE)
        y += (lower - upper) + font.size * gap
    return y


def text_layer(text: CardText) -> Image.Image:
    """그림 카드의 글자 층(1080×1920 RGBA, 글자 밖은 투명): 큰 글자(검은고딕, 흰 글씨 + 검은 테두리), 그 아래 짧은 설명 한 줄."""
    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    main = glyphs.substitute(drawing.clean_text(text.main)) or "..."
    main_font_path = _main_font(main)
    main = glyphs.safe(main, (main_font_path,)) or "..."
    max_w = WIDTH - SIDE * 2 - MAIN_STROKE * 2
    sub = glyphs.safe(drawing.clean_text(text.sub), (richtext.strong_font(),))
    sub_lines, sub_font, sub_h = [], None, 0
    if sub:  # 설명은 두 줄까지(이슈 #116). 항상 나오게 큰 글자를 줄여 맞춘다
        sub_lines, sub_font = drawing.fit_text(sub, richtext.strong_font(), WIDTH - SIDE * 2 - SUB_STROKE * 2, 60, 36, max_lines=2)
        _, sub_h = drawing.block_size(sub_lines, sub_font, 0.25)
    start = PHOTO_MAIN_TOP * HEIGHT
    limit = PHOTO_SUB_BOTTOM * HEIGHT
    need = (SUB_GAP + sub_h) if sub_lines else 0
    lines, font = drawing.fit_text(main, main_font_path, max_w, 230, 90, max_lines=2)
    _, block_h = drawing.block_size(lines, font)
    for size in range(230, 88, -10):  # 두 줄 큰 글자 + 설명이 한계(자막 띠 위)에 닿으면 큰 글자를 한 칸씩 줄인다
        lines, font = drawing.fit_text(main, main_font_path, max_w, size, 90, max_lines=2)
        _, block_h = drawing.block_size(lines, font)
        if start + block_h + need <= limit:
            break
    room = (PHOTO_MAIN_BOTTOM - PHOTO_MAIN_TOP) * HEIGHT
    top = start + max(0.0, min((room - block_h) / 2, limit - need - start - block_h))
    bottom = _stroked_lines(draw, lines, font, top, MAIN_STROKE)
    if sub_lines:
        _stroked_lines(draw, sub_lines, sub_font, bottom - font.size * 0.12 + SUB_GAP, SUB_STROKE, gap=0.25)
    return layer


def render_on(text: CardText, background: Path) -> Image.Image:
    """그림 카드 한 장(1080×1920 RGB): 어둡게 한 배경 + 글자 층. 미리보기·영상 만들기가 글자 층을 따로 못 쓸 때 쓴다."""
    image = backdrop(background).convert("RGBA")
    image.alpha_composite(text_layer(text))
    return image.convert("RGB")


def save(text: CardText, path: Path, background: Path | None = None) -> Path:
    """카드 PNG를 path에. background(그림 카드 배경)가 있으면 그 위에, 없거나 열 수 없으면 검은 바탕 카드."""
    path.parent.mkdir(parents=True, exist_ok=True)
    image = None
    if background is not None:
        try:
            image = render_on(text, background)
        except drawing.PHOTO_ERRORS:
            image = None
    (image or render(text)).save(path, "PNG", optimize=True)
    return path
