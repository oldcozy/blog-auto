"""자막 스타일 6가지(7단계, docs/tasks/clips.md '자막 품질').

12-04에 메인이 실제 가게 사진으로 그려 사용자에게 보인 모양(scratchpad looks/make_looks.py의 look_*)을 해설형과 쇼츠 자막형에 옮겼다.
기본형·정보형은 고르기가 없다(자막 모양이 정해져 있음).

- outline 굵은 테두리: 검은고딕 흰 글씨 + 검은 테두리(해설형 기본, 6단계 해설형 그대로)
- band 반투명 띠: 나눔스퀘어 B + 검정 반투명 둥근 띠(쇼츠 자막형 기본, 4단계 쇼츠 그대로)
- hand 손글씨: 개구 Bold + 부드러운 그림자(위 작은 줄은 나눔펜)
- box 박스: 도현 + 상자(자막 노란 상자·검은 글씨, 제목 흰 상자·검은 글씨, 작은 줄 검은 상자·흰 글씨)
- round 둥근 카페: 주아, 크림색 + 갈색 테두리(자막은 흰 글씨 + 진분홍 테두리)
- serif 감성 명조: 나눔명조 Bold + 부드러운 그림자(작은 줄은 나눔고딕)

저장: clips.effects JSON의 "caption"(없으면 스타일 기본). 예전 이름 "bold"는 outline으로 읽는다.
핵심어(==)는 모양마다 어울리는 강조 색 하나(크기·움직임 변화 없음).
"""

from dataclasses import dataclass

from app.clips.richtext import Ink

KEYS = ("outline", "band", "hand", "box", "round", "serif")
LABELS = {"outline": "굵은 테두리", "band": "반투명 띠", "hand": "손글씨", "box": "박스", "round": "둥근 카페",
          "serif": "감성 명조"}
DEFAULTS = {"story": "outline", "shorts": "band"}  # 고를 수 있는 스타일과 그 기본(고르지 않은 클립은 예전과 같은 영상)
ALIASES = {"bold": "outline"}

WHITE = (255, 255, 255, 255)
BLACK = (0, 0, 0, 255)
DARK = (17, 17, 17, 255)
YELLOW = (255, 214, 0, 255)  # 해설형 강조·배지(6단계 그대로)
BOX_YELLOW = (255, 225, 77, 255)
GRAY = (200, 200, 200, 255)
CREAM = (255, 244, 224, 255)
BROWN = (91, 58, 41, 255)
PINK = (194, 24, 91, 255)
SOFT_PINK = (255, 158, 196, 255)
GOLD = (255, 217, 102, 255)
RED = (214, 40, 40, 255)
BAND = (0, 0, 0, 150)


@dataclass(frozen=True)
class CaptionLook:
    """자막 스타일 한 벌. 크기는 1080×1920 기준."""

    key: str
    label: str
    # 해설형
    caption: Ink  # 본문 덩어리(화면 세로 47% 가운데, 크게)
    badge: Ink  # 인트로 '지역 + 업종'
    title: Ink  # 인트로 가게 이름(크기는 style_story가 정한다), 아우트로 가게 이름
    area: Ink  # 아우트로 지역
    info: Ink  # 아우트로 정보 값(이름표는 같은 글꼴, 회색, 작게)
    tag: Ink  # 아우트로 '자세한 건 블로그에'
    # 쇼츠 자막형
    sub: Ink  # 아래 자막(첫 장면은 hook 크기)
    hook_size: tuple[int, int]
    top_small: Ink  # 위 제목 작은 줄
    top_big: Ink  # 위 제목 큰 줄
    name: Ink  # 마지막 장면 가게 이름(지역은 area 모양을 크기만 바꿔)
    title_stroke_intro: int = -1  # 인트로 이름 테두리(-1이면 title 그대로)


def _outline() -> CaptionLook:
    display = Ink("display", 84, 52, WHITE, YELLOW, stroke=9, gap=0.1)
    return CaptionLook(
        "outline", LABELS["outline"],
        caption=display,
        badge=Ink("strong", 46, 32, BLACK, BLACK, box=YELLOW, pad=(30, 14), radius=40, box_lines=True),
        title=Ink("display", 96, 56, WHITE, WHITE, gap=0.08),
        area=Ink("strong", 46, 30, YELLOW, YELLOW),
        info=Ink("strong", 38, 30, WHITE, WHITE, gap=0.25),
        tag=Ink("strong", 44, 44, BLACK, BLACK, box=YELLOW, pad=(32, 18), radius=36, box_lines=True),
        sub=display, hook_size=(92, 56),
        top_small=Ink("display", 46, 32, (255, 225, 77, 255), stroke=6),
        top_big=Ink("display", 96, 60, WHITE, stroke=9, gap=0.06),
        name=Ink("display", 86, 56, WHITE, stroke=8, gap=0.1),
        title_stroke_intro=10,
    )


def _band() -> CaptionLook:
    shade = (217, 7, 3)  # 4단계 쇼츠 위 제목 그림자(검정 85%, 흐림 7, 아래 3)
    return CaptionLook(
        "band", LABELS["band"],
        caption=Ink("strong", 66, 44, WHITE, YELLOW, box=BAND, pad=(28, 16), radius=20, gap=0.22),
        badge=Ink("strong", 46, 32, WHITE, WHITE, box=BAND, pad=(28, 14), radius=20, box_lines=True),
        title=Ink("display", 96, 56, WHITE, WHITE, shadow=shade, gap=0.08),
        area=Ink("strong", 46, 30, YELLOW, YELLOW),
        info=Ink("strong", 38, 30, WHITE, WHITE, gap=0.25),
        tag=Ink("strong", 44, 44, WHITE, WHITE, box=BAND, pad=(32, 18), radius=20, box_lines=True),
        sub=Ink("strong", 54, 40, WHITE, WHITE, box=BAND, pad=(26, 14), radius=18, gap=0.22), hook_size=(62, 44),
        top_small=Ink("strong", 42, 30, WHITE, shadow=shade, gap=0.1),
        top_big=Ink("display", 86, 56, WHITE, shadow=shade, gap=0.08),
        name=Ink("strong", 80, 52, WHITE, shadow=(204, 6, 3), gap=0.12),
    )


def _hand() -> CaptionLook:
    soft = (200, 10, 4)
    edge = dict(stroke=2, stroke_fill=(0, 0, 0, 90))  # 밝은 사진에서도 읽히게 아주 얇은 반투명 테두리
    return CaptionLook(
        "hand", LABELS["hand"],
        caption=Ink("hand", 100, 64, WHITE, YELLOW, shadow=soft, gap=0.08, **edge),
        badge=Ink("pen", 80, 52, WHITE, WHITE, shadow=(170, 8, 3)),  # 나눔펜은 같은 크기에서 작아 보여 키운다
        title=Ink("hand", 104, 60, WHITE, WHITE, shadow=(190, 10, 4), gap=0.04, **edge),
        area=Ink("pen", 58, 40, YELLOW, YELLOW, shadow=(170, 8, 3)),
        info=Ink("hand", 42, 32, WHITE, WHITE, gap=0.2),
        tag=Ink("hand", 50, 40, YELLOW, YELLOW, shadow=(170, 8, 3)),
        sub=Ink("hand", 82, 56, WHITE, YELLOW, shadow=soft, gap=0.05, **edge), hook_size=(90, 60),
        top_small=Ink("pen", 64, 44, WHITE, shadow=(170, 8, 3)),
        top_big=Ink("hand", 104, 70, WHITE, shadow=(190, 10, 4), gap=0.0, **edge),
        name=Ink("hand", 92, 60, WHITE, shadow=soft, gap=0.05, **edge),
    )


def _box() -> CaptionLook:
    caption = Ink("dohyeon", 78, 52, DARK, RED, box=BOX_YELLOW, box_lines=True, pad=(22, 10), radius=8, gap=0.45)
    return CaptionLook(
        "box", LABELS["box"],
        caption=caption,
        badge=Ink("dohyeon", 46, 32, WHITE, WHITE, box=BLACK, box_lines=True, pad=(20, 10), radius=8),
        title=Ink("dohyeon", 96, 56, DARK, DARK, box=WHITE, box_lines=True, pad=(24, 10), radius=8, gap=0.4),
        area=Ink("dohyeon", 46, 30, BOX_YELLOW, BOX_YELLOW),
        info=Ink("dohyeon", 40, 30, WHITE, WHITE, gap=0.25),
        tag=Ink("dohyeon", 44, 44, DARK, DARK, box=BOX_YELLOW, box_lines=True, pad=(22, 12), radius=8),
        sub=caption.sized(70, 48), hook_size=(76, 52),
        top_small=Ink("dohyeon", 44, 32, WHITE, box=BLACK, box_lines=True, pad=(20, 10), radius=8),
        top_big=Ink("dohyeon", 84, 56, DARK, box=WHITE, box_lines=True, pad=(24, 10), radius=8, gap=0.4),
        name=Ink("dohyeon", 80, 52, DARK, box=WHITE, box_lines=True, pad=(24, 10), radius=8, gap=0.4),
    )


def _round() -> CaptionLook:
    shade = (140, 8, 6)
    caption = Ink("jua", 84, 52, WHITE, SOFT_PINK, stroke=9, stroke_fill=PINK, shadow=shade, gap=0.1)
    return CaptionLook(
        "round", LABELS["round"],
        caption=caption,
        badge=Ink("jua", 46, 32, CREAM, CREAM, stroke=6, stroke_fill=BROWN, shadow=(120, 6, 4)),
        title=Ink("jua", 100, 56, CREAM, CREAM, stroke=10, stroke_fill=BROWN, shadow=shade, gap=0.06),
        area=Ink("jua", 46, 30, CREAM, CREAM, stroke=5, stroke_fill=BROWN),
        info=Ink("jua", 40, 30, WHITE, WHITE, gap=0.25),
        tag=Ink("jua", 46, 40, WHITE, WHITE, stroke=6, stroke_fill=PINK, shadow=(120, 6, 4)),
        sub=caption.sized(80, 54), hook_size=(86, 56),
        top_small=Ink("jua", 46, 32, CREAM, stroke=6, stroke_fill=BROWN, shadow=(120, 6, 4)),
        top_big=Ink("jua", 98, 64, CREAM, stroke=10, stroke_fill=BROWN, shadow=shade, gap=0.04),
        name=Ink("jua", 86, 56, CREAM, stroke=9, stroke_fill=BROWN, shadow=shade, gap=0.06),
    )


def _serif() -> CaptionLook:
    soft = (210, 8, 3)
    caption = Ink("serif", 74, 48, WHITE, GOLD, shadow=soft, gap=0.16)
    return CaptionLook(
        "serif", LABELS["serif"],
        caption=caption,
        badge=Ink("gothic", 40, 30, WHITE, WHITE, shadow=(160, 6, 2)),
        title=Ink("serif", 92, 52, WHITE, WHITE, shadow=(170, 8, 3), gap=0.16),
        area=Ink("gothic", 42, 30, GOLD, GOLD, shadow=(160, 6, 2)),
        info=Ink("gothic", 38, 30, WHITE, WHITE, gap=0.25),
        tag=Ink("serif", 44, 40, GOLD, GOLD, shadow=(170, 8, 3)),
        sub=caption.sized(56, 42), hook_size=(62, 46),
        top_small=Ink("gothic", 36, 28, WHITE, shadow=(160, 6, 2)),
        top_big=Ink("serif", 86, 58, WHITE, shadow=(170, 8, 3), gap=0.16),
        name=Ink("serif", 80, 52, WHITE, shadow=soft, gap=0.16),
    )


LOOKS: dict[str, CaptionLook] = {look.key: look for look in (_outline(), _band(), _hand(), _box(), _round(), _serif())}


def default_key(style: str | None) -> str:
    """스타일의 기본 자막 스타일. 고르기가 없는 스타일(기본·정보형)은 빈 값."""
    return DEFAULTS.get(style or "", "")


def resolve_key(raw, style: str | None) -> str:
    """저장값(없거나 모르는 값이면 스타일 기본) → 자막 스타일 키. 고르기가 없는 스타일은 빈 값."""
    if style not in DEFAULTS:
        return ""
    raw = ALIASES.get(raw, raw) if isinstance(raw, str) else None
    return raw if raw in KEYS else DEFAULTS[style]


def look(key: str | None, style: str | None) -> CaptionLook:
    """그릴 때 쓰는 모양(모르는 키면 스타일 기본, 스타일 기본도 없으면 굵은 테두리)."""
    return LOOKS.get(resolve_key(key, style) or "outline", LOOKS["outline"])
