"""숏폼 그림의 공통 규칙 한곳(이슈 #140): 그림 느낌(사진·3D), 사람 규칙, 속이 드러나는 두 번째 그림(reveal).

대본 지시문·샷 계획 지시문(app/ai/shortform.py)과 그림 지시문(app/shortform/providers.py)이 모두 여기 문구를 쓴다.
서로 어긋나지 않게, 사람·느낌·속 그림에 관한 말은 다른 파일에 따로 적지 않는다.
"""

import re

# ---------- 그림 느낌(편마다 하나, 12-24 사용자 결정) ----------
# 비교해 보니 음식은 사진 느낌이 훨씬 낫고(3D는 면이 고무줄 같음), 기계·건물·도로·물건 속 원리는 3D 그림 느낌이 깔끔했다.

PHOTO, RENDER3D = "photo", "render3d"
DOLL = "doll"  # 움직이는 인형(이슈 #179): 그림을 그리지 않고 장면 설명(블록 장면)을 노트북 프로그램이 인형 영상으로 그린다
LOOKS = (PHOTO, RENDER3D, DOLL)
LOOK_LABELS = {PHOTO: "사진 느낌", RENDER3D: "3D 그림 느낌", DOLL: "움직이는 인형"}
LOOK_WHY_MAX = 80
RENDER3D_STYLE = ("Clean semi-realistic 3D render in the style of a high-end Korean educational architecture animation: "
                  "simple tidy shapes, smooth matte materials, soft global illumination, gentle ambient occlusion, clear "
                  "readable silhouettes, slightly simplified textures, calm natural colours. NOT a photograph, not a "
                  "cartoon, no outlines.")
LOOK_GUIDE = """- picture_look: 한 편 전체에 쓸 그림 느낌을 하나 추천합니다(한 편 안에서 섞지 않습니다).
  photo(사진 느낌): 음식·천·피부처럼 질감이 중요한 이야기. render3d(3D 그림 느낌): 기계·건물·도로·물건 속 원리, 제도·IT 설명.
  doll(움직이는 인형): 동물이나 사람이 몸을 움직이는 일(걷기·물어 오기·먹기·주고받기·놀라기)이 이야기의 중심일 때. 장난감 인형극처럼 만듭니다.
  사람이 잠깐 나오기만 하는 이야기는 doll이 아닙니다. 애매하면 속(단면·부품·흐름)을 보여 줄 장면이 많을 때 render3d, 아니면 photo.
  picture_look_why: 그렇게 고른 이유를 쉬운 한국어 한 줄로(40자 안쪽)."""

# render3d일 때 장면 글에서 빼는 사진 화풍 말. 뒤에 다른 낱말이 이어지는 것(a real photo booth, a macro photography lens)과
# 물건으로서의 사진(an old photograph on a desk)은 건드리지 않는다
_STYLE_ENDS = r"(?=\s*(?:[,.;:()]|$|of\b|look\b|style\b|quality\b))"
_PHOTO_WORDS = re.compile(
    r"\b(?:in the style of |like |as )?(?:not )?(?:an? )?(?:"
    r"(?:real(?:istic)?|product|food|documentary|macro|cinematic|professional|studio)(?:[ /,]+(?:real(?:istic)?|product|food|"
    r"documentary|macro|cinematic))* photography" + _STYLE_ENDS +
    r"|(?:unedited )?real photo(?:graph)?s?" + _STYLE_ENDS +
    r"|photographic (?:tone|look|style)|film look|DSLR(?: shot| photo)?|photo-?real(?:istic(?:ally)?|ism)|hyper-?realistic"
    r"|(?<!semi-)realistic(?: detail)?"
    r"|(?:subtle )?film grain|cinematic colou?r grading|documentary look)\b", re.IGNORECASE)


def clean_look(value) -> str:
    value = str(value or "").strip().lower()
    return value if value in LOOKS else ""


def without_photo_words(text: str) -> str:
    """3D 그림 느낌 지시문에 사진 화풍 말이 섞이지 않게 뺀다."""
    text = _PHOTO_WORDS.sub("", str(text or ""))
    text = re.sub(r"(^|[.,;:]\s*)(?:an? )?(?:photo|photograph) of (?=\w)", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\(\s*[,;]*\s*\)", "", text)
    text = re.sub(r"\s+([,.;)])", r"\1", " ".join(text.split()))
    text = re.sub(r"(?:,\s*)+([,.;])", r"\1", text.replace(":,", ":"))
    return re.sub(r"^[\s,.;]+|[\s,;]+$", "", re.sub(r"([.;])(?:\s*[,.;])+", r"\1", text))


# ---------- 사람 규칙(두 느낌 모두) ----------
# 레퍼런스(신비한 건축사전)는 사람을 온몸으로 보여 주지 않는다. 손·팔뚝만 가장자리에서 들어오거나 멀리 작게·뒷모습으로만.

PEOPLE_GUIDE = """- 사람: 얼굴이나 온몸으로 연기하는 사람을 그리지 않습니다. 사람 이야기는 되도록 물건·자리로 보여 줍니다(예: 기다리는 손님 대신
  빈 의자와 번호표 기계). 꼭 필요하면 손·팔뚝만 화면 가장자리에서 들어오거나, 멀리 작게, 또는 뒷모습으로만 적습니다."""
PEOPLE_RULE = ("People: never show a face or a full-body person acting in the scene; tell it with objects and places instead. "
               "Only if a person is truly needed, show just hands and forearms entering from the edge of the frame, or a "
               "small distant figure, or a back view. This overrides any person described in the scene.")
PEOPLE_COPY = "사람은 얼굴·온몸으로 보여 주지 않고, 꼭 필요하면 손·팔뚝만 가장자리에서 들어오거나 멀리 작게·뒷모습으로만."

# ---------- 주인공 물건(hero, 이슈 #142) ----------
# 같은 노즐이 장면마다 다른 노즐로 나왔다. 모습을 한 번 정해 나오는 장면마다 같은 글을 넣고, 처음 그린 그림을 뒤 장면의 참고 그림으로 붙인다.

HERO_MAX = 400
HERO_GUIDE = """- hero: 이 편의 주인공 물건(두 장면 넘게 나오는 물건·시설 하나)의 모습을 한 번만 정해 영어 한 줄로 적습니다: 모양·색·재질, 그리고 속
  구조(어느 부품이 어디에 있는지). 예: "a black fuel nozzle with a curved silver metal spout, a small round hole near the spout tip,
  a thin air tube running inside the spout to a round rubber diaphragm behind the red lever". 속 구조는 확인된 사실이 말하는 것만 적습니다.
  그 물건이 나오는 장면마다 visual.hero를 true로 합니다(그 장면의 action에는 모습을 다시 적지 않고, 무엇이 일어나는지만 적습니다).
  reveal의 속 구조도 hero에 적은 것과 같게 합니다. 그런 물건이 없는 이야기면 hero는 빈 글자로 둡니다.
- 비유나 압력·공기 흐름처럼 눈에 안 보이는 것도 따로 노는 도형·소품(빨대 두 개, 유리병)으로 그리지 않고 **그 물건 안에서** 보여 줍니다
  (예: the same nozzle cut open, with pale blue air streaming through its inner tube)."""
HERO_RULE = "Main object, exactly the same design in every picture of this video: {hero}. Show its inside only if this scene calls for it."


def hero_text(value) -> str:
    return " ".join(value.split())[:HERO_MAX].rstrip(" .") if isinstance(value, str) else ""


def hero_line(hero: str) -> str:
    hero = hero_text(hero)
    return HERO_RULE.format(hero=hero) if hero else ""


# ---------- 속이 드러나는 장면(visual.reveal) ----------
# 겉이 걷히며 속이 드러나는 장면을 만들 재료: 앞 그림(닫힌 겉모습)과, 같은 구도에서 앞쪽 껍데기만 자른 뒤 그림.
# 움직임(겉이 걷히는 것·흐르는 것)은 app/shortform/motion.py 쪽이 맡고, 뒤 그림은 assets.after_picture로 받는다.

REVEAL_MAX = 3  # 한 편에 최대(0개 가능)
REVEAL_TEXT_MAX = 400
REVEAL_SHOT = "front"  # 자르기 쉬운 구도(정면·옆면)
REVEAL_GUIDE = f"""- visual.reveal(선택): 물건·시설의 속 원리를 설명하는 장면에서, 겉이 걷히며 속이 드러나는 두 번째 그림을 만들 때만 답니다.
  그 그림에서 무엇이 보여야 하는지 영어 한두 문장으로 적습니다(잘린 껍데기, 안쪽 부품, 흐르는 액체의 색과 길).
  예: "The front metal panel is cleanly cut away; inside, a pump, a round meter and one pipe are visible, with amber fuel rising
  through the pipe." 한 편에 최대 {REVEAL_MAX}개이고 억지로 만들지 않습니다(0개도 됩니다).
  확인된 사실이 말하는 구조만 적고, 모르는 부품이나 구조를 지어내지 않습니다. 기대는 사실이 없는 장면에는 달지 않습니다.
  reveal을 단 장면은 shot을 {REVEAL_SHOT}로 하고, setting과 action에는 닫힌 겉모습만 적습니다(속은 reveal에만 적습니다).
  이웃한 두 장면, card 장면에는 달지 않습니다.
  첫 장면에도 달 수 있습니다(영상이 시작하자마자 겉이 열려 눈길을 끕니다). 첫마디가 바로 그 물건의 속·겉 이야기라 이야기에 맞을 때만 고르고,
  그때 reveal에는 궁금해지는 데까지만 적고 답(열쇠가 되는 부품이나 이유)은 다 보여 주지 않습니다. 넓은 장면으로 시작하는 편은 그대로 둡니다."""
# 앞 그림: 아직 속을 보이지 않아야 뒤 그림과 바뀌는 것이 보인다
# 보통 장면의 정지 그림(이슈 #159): 다 끝난 모습이 아니라 바뀌는 순간이라야 그림만 봐도 뜻이 통하고, 움직임이 이어 받을 수 있다
MOMENT_RULE = ("If the scene describes something changing, show the single moment just before or in the middle of that change, with both the "
               "old state and the new state readable at a glance. Do not split the image into panels and do not draw arrows for it.")
FRONT_RULE = ("This is the BEFORE picture of a two-picture reveal: the main object is closed and intact, its outer shell complete. "
              "Do NOT show its inside, no cutaway and no open covers. Show it straight from the front or the side, whole, "
              "large and centered, with a plain outer surface that could later be cut open. This overrides any cutaway, open part or "
              "inside view described in the scene.")


def reveal_text(value) -> str:
    return " ".join(value.split())[:REVEAL_TEXT_MAX] if isinstance(value, str) else ""


def build_after_prompt(reveal: str, look: str = PHOTO) -> str:
    """앞 그림을 넣고(-i) 뒤 그림을 만들게 하는 지시문: 구도·배경·손·조명은 그대로, 앞쪽 껍데기만 잘라 속을 보인다."""
    inside = reveal_text(reveal)
    if look == RENDER3D:
        inside = without_photo_words(inside)
    return "\n".join([
        "Use your built-in image generation tool to EDIT the attached image and create exactly ONE new image.",
        "Keep the camera, framing, perspective, crop, object position and size, background, hands, lighting, shadows, colors and "
        "rendering style pixel-for-pixel identical to the attached image. Do not zoom, shift, rotate or re-compose anything.",
        "Change only this: cleanly cut away the front outer shell of the main object so its inside becomes visible, like a museum "
        "cutaway model. The cut edge is flat and tidy, and the rest of the shell stays exactly where it is.",
        f"Inside, show: {inside}",
        "Show only what is described; do not invent extra parts. Inner parts fit inside the original outline of the object.",
        "The new parts use the same materials, texture level and look as the attached image.",
        "Format: vertical 9:16 portrait with the same framing as the attached image, full-bleed, no borders.",
        PEOPLE_RULE + " Hands already in the attached image stay exactly as they are.",
        "Rules: absolutely no text, letters, numbers, arrows, labels, signs, logos or watermarks inside the image.",
        "Do not run any commands.",
        "Do not browse the web. When the image is generated, reply with one word: done",
    ])
