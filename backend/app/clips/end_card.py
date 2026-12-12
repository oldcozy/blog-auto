"""끝 카드(정보형·해설형 공통): 사진을 어둡게 깔고 가게 이름·지역·구분선·주소/영업시간/전화·노란 상자 '자세한 후기는 블로그에서'.

정보형 card_png를 그대로 꺼낸 것이다(정보형 그림은 그대로, 해설형은 화면 전체를 어둡게 깔고 안전 영역 가운데에 놓는다).
`plan`이 자리와 글꼴을 정하고(뮤즈 spec도 같은 값을 읽는다), `paint`가 그 계획대로 그린다.
업로드 때 적은 값만 쓴다(없으면 이름·지역 + 노란 상자만). 넘치면 RenderError.
"""

from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from app.clips import richtext
from app.clips import scenes as limits
from app.clips.render import HEIGHT, SAFE_BOTTOM, SAFE_LEFT, TEXT_WIDTH, WIDTH, Look, RenderError

BG = (14, 14, 14)
SHADE_ALPHA = 185
WHITE = (255, 255, 255, 255)
MUTED = (200, 200, 200, 255)
INK = (17, 17, 17, 255)
ACCENT = (255, 214, 0, 255)
RULE = (255, 255, 255, 120)
NAME_SIZE, NAME_MIN, NAME_GAP = 92, 56, 0.08
AREA_SIZE, LABEL_SIZE, VALUE_SIZE, VALUE_MIN, TAG_SIZE = 46, 34, 38, 30, 42
VALUE_INDENT, VALUE_GAP = 170, 0.25
MARGIN_TOP = 40
OVERFLOW = "가게 정보가 너무 길어 마지막 장면에 다 들어가지 않아요. 글의 가게 정보를 줄여 주세요."


@dataclass
class Item:
    """그릴 것 하나. kind: name | area | rule | label | value | tag."""

    kind: str
    x: float
    y: float
    text: str = ""
    lines: list[str] = field(default_factory=list)
    face: richtext.Face | None = None
    font: str = ""  # 글꼴 이름(captions.font_info의 key: display | strong)
    color: tuple = WHITE
    gap: float = 0.0
    width: float = 0.0
    box: tuple | None = None  # (x0, y0, x1, y1, 반지름, 색): 노란 상자


@dataclass
class CardPlan:
    shade: tuple  # (x0, y0, x1, y1) 사진을 어둡게 까는 칸
    items: list[Item]
    bottom: float  # 마지막 줄 기준 아래(넘침 검사에 쓰는 값)


def plan(look: Look, text: str, info: tuple[tuple[str, str], ...], *, shade: tuple, region_top: float,
         region_bottom: float) -> CardPlan:
    """카드를 region_top~region_bottom 칸 가운데에 놓는 계획. 넘치면 RenderError."""
    display, strong = richtext.display_font(), richtext.strong_font()
    plain = limits.strip_marks(text)
    name = look.store_name or plain.split(" · ")[0]
    area = look.area or (plain.split(" · ", 1)[1] if " · " in plain else "")
    left, width = SAFE_LEFT, TEXT_WIDTH
    name_lines, name_face = richtext.fit(name, display, width, NAME_SIZE, NAME_MIN, 2, strong) if name.strip() else ([], None)
    rows = []
    for label, value in info[:3]:
        value_lines, value_face = richtext.fit(" ".join(value.split()), strong, width - VALUE_INDENT, VALUE_SIZE,
                                               VALUE_MIN, 2)
        rows.append((label, value_lines, value_face))
    label_face = richtext.Face(strong, LABEL_SIZE)
    area_face = richtext.Face(strong, AREA_SIZE)
    tag_face = richtext.Face(strong, TAG_SIZE)
    heights = [richtext.block_height(name_lines, name_face, NAME_GAP)] if name_lines else []
    if area:
        heights.append(18 + 46)
    heights.append(40 + 3)  # 구분선
    heights += [28 + richtext.block_height(lines, face, VALUE_GAP) for _, lines, face in rows]
    heights.append(60 + 42 + 40)  # 꼬리 문구 상자
    top = max(region_top + MARGIN_TOP, region_top + (region_bottom - region_top - sum(heights)) / 2)
    items: list[Item] = []
    y = top
    if name_lines:  # 가게 이름이 없으면(해설형 예전 글) 이름 줄은 건너뛴다
        items.append(Item("name", left, top, name, name_lines, name_face, "display", WHITE, NAME_GAP, width))
        y += richtext.block_height(name_lines, name_face, NAME_GAP)
    if area:
        items.append(Item("area", left, y + 18, area, [area], area_face, "strong", ACCENT, 0.0, width))
        y += 18 + 46
    y += 40
    items.append(Item("rule", left, y, width=width, color=RULE))
    y += 3
    for label, lines, face in rows:
        y += 28
        items.append(Item("label", left, y + 2, label, [label], label_face, "strong", MUTED, 0.0, 170))
        items.append(Item("value", left + VALUE_INDENT, y, " ".join(lines), lines, face, "strong", WHITE, VALUE_GAP,
                          width - VALUE_INDENT))
        y += richtext.block_height(lines, face, VALUE_GAP)
    y += 60
    tag_w = tag_face.width(limits.OUTRO_TAGLINE)
    items.append(Item("tag", left + 32, y, limits.OUTRO_TAGLINE, [limits.OUTRO_TAGLINE], tag_face, "strong", INK, 0.0,
                      tag_w, box=(left, y - 18, left + tag_w + 64, y + 42 + 22, 36, ACCENT)))
    if y + 64 > HEIGHT - SAFE_BOTTOM:
        raise RenderError(OVERFLOW)
    return CardPlan(shade, items, y)


def paint(layer: Image.Image, card: CardPlan) -> None:
    """계획대로 그린다(어둡게 깔기 → 이름 → 지역 → 구분선 → 정보 줄 → 노란 상자)."""
    draw = ImageDraw.Draw(layer)
    layer.paste((*BG, SHADE_ALPHA), card.shade)
    for item in card.items:
        if item.kind == "rule":
            draw.rectangle((item.x, item.y, item.x + item.width, item.y + 2), fill=item.color)
        elif item.kind in ("name", "value"):
            richtext.draw_block(draw, item.lines, item.face, item.x, item.y, fill=item.color,
                                accent=ACCENT if item.kind == "name" else WHITE, gap=item.gap, align="left")
        else:  # area, label, tag
            if item.box:
                x0, y0, x1, y1, radius, color = item.box
                draw.rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=color)
            richtext.draw_line(draw, item.x, item.y, item.text, item.face, fill=item.color,
                               accent=item.color if item.kind != "area" else ACCENT, align="left")


def drop_rows(look: Look, text: str, info: tuple[tuple[str, str], ...], **where) -> CardPlan:
    """정보가 길어 넘치면 정보 줄을 뒤에서부터 하나씩 빼고 다시 계획한다(마지막엔 이름·지역만. 그래도 넘치면 RenderError)."""
    info = info[:3]
    for keep in range(len(info), -1, -1):
        try:
            return plan(look, text, info[:keep], **where)
        except RenderError:
            if keep == 0:
                raise
    raise RenderError(OVERFLOW)  # 도달하지 않음
