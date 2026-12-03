"""장면 표 상한과 맞추기. 대본(AI 답)은 서버가 고쳐서 맞추고, 화면에서 고친 것은 상한을 넘으면 거절한다(api.py).

장면 하나: {"photo": 사진 번호(글의 [사진N], 1부터), "text": 자막, "seconds": 길이(초)}.
첫 장면은 멈추게 하는 한 문장(크게), 마지막 장면은 가게 이름·지역(+ 영상이 '자세한 후기는 블로그에서'를 붙인다).
"""

from app.ai.base import clip as clip_text

# AI 대본
AI_SCENES_MIN = 4
AI_SCENES_MAX = 8
AI_TOTAL_MIN = 20.0
AI_TOTAL_MAX = 40.0
# 화면에서 고칠 때(그리고 영상 만들기 직전)
SCENES_MAX = 10
SECONDS_MIN = 1.5
SECONDS_MAX = 8.0
TOTAL_MAX = 60.0
# 자막: 한 줄 16자 안팎, 최대 2줄. 줄은 영상이 글자 폭에 맞춰 나눈다(직접 줄을 바꾸면 그대로)
TEXT_LINE = 16
TEXT_MAX = 34
CAPTION_MAX = 1000
HASHTAGS_MAX = 10
HASHTAG_LEN = 30
OUTRO_TAGLINE = "자세한 후기는 블로그에서"


def clean_scene_text(text: str, limit: int = TEXT_MAX) -> str:
    """줄 바꿈은 최대 2줄까지 살리고 줄마다 띄어쓰기를 모은 뒤 limit자 안으로 자른다."""
    lines = [" ".join(line.split()) for line in str(text or "").replace("\r", "").split("\n")]
    lines = [line for line in lines if line][:2]
    if len(lines) == 2 and len(lines[0]) + len(lines[1]) + 1 <= limit:
        return lines[0] + "\n" + lines[1]
    return clip_text(" ".join(lines), limit)


def total_seconds(scenes: list[dict]) -> float:
    return round(sum(float(scene.get("seconds") or 0) for scene in scenes), 2)


def _round(value: float) -> float:
    return round(value * 10) / 10


def fit_durations(seconds: list[float], low: float = AI_TOTAL_MIN, high: float = AI_TOTAL_MAX) -> list[float]:
    """장면마다 SECONDS_MIN~SECONDS_MAX로 자른 뒤 전체가 low~high 밖이면 같은 비율로 늘이거나 줄인다."""
    values = [min(max(float(s), SECONDS_MIN), SECONDS_MAX) for s in seconds]
    for _ in range(4):  # 비율을 맞춘 뒤 다시 자르면 조금 어긋나므로 몇 번 되풀이한다
        total = sum(values)
        target = min(max(total, low), high)
        if abs(total - target) < 0.05:
            break
        ratio = target / total
        values = [min(max(v * ratio, SECONDS_MIN), SECONDS_MAX) for v in values]
    return [_round(v) for v in values]


def normalize_ai_scenes(raw: list, photo_count: int, store_label: str = "") -> list[dict]:
    """AI 장면 표를 계약에 맞춘다. 모양 검사(script.parse_answer)는 끝난 상태로 받는다.

    - 사진 번호는 글에 있는 사진만(없는 번호는 아직 안 쓴 사진으로 바꾼다)
    - 장면은 최대 AI_SCENES_MAX개(넘으면 앞쪽과 마지막 장면을 남긴다)
    - 자막 길이, 장면 길이, 전체 20~40초
    - 마지막 장면에 가게 이름이 없으면 가게 이름·지역으로 바꾼다
    """
    scenes = [dict(scene) for scene in raw]
    if len(scenes) > AI_SCENES_MAX:
        scenes = scenes[: AI_SCENES_MAX - 1] + [scenes[-1]]
    used: list[int] = []
    for scene in scenes:
        photo = scene.get("photo")
        if not isinstance(photo, int) or not 1 <= photo <= photo_count:
            unused = [n for n in range(1, photo_count + 1) if n not in used]
            photo = unused[0] if unused else (len(used) % photo_count) + 1
        used.append(photo)
        scene["photo"] = photo
    for index, scene in enumerate(scenes):
        scene["text"] = clean_scene_text(scene.get("text") or "", TEXT_MAX if index else TEXT_MAX - 6)
    if store_label and len(scenes) > 1:
        name = store_label.split(" · ")[0]
        if name.replace(" ", "") not in scenes[-1]["text"].replace(" ", ""):
            scenes[-1]["text"] = clean_scene_text(store_label)
    durations = fit_durations([float(scene.get("seconds") or 3) for scene in scenes])
    return [
        {"photo": scene["photo"], "text": scene["text"], "seconds": seconds}
        for scene, seconds in zip(scenes, durations)
    ]


def clean_hashtags(tags) -> list[str]:
    result: list[str] = []
    for tag in tags or []:
        tag = "".join(str(tag).split()).lstrip("#").strip(".,")
        if tag and tag[:HASHTAG_LEN] not in result:
            result.append(tag[:HASHTAG_LEN])
    return result[:HASHTAGS_MAX]


def check_scenes(scenes: list[dict], photo_count: int) -> str:
    """화면에서 고친 장면 표 검사. 문제가 없으면 빈 문자열, 있으면 쉬운 문구."""
    if not scenes:
        return "장면이 하나도 없어요. 장면을 하나 이상 넣어 주세요."
    if len(scenes) > SCENES_MAX:
        return f"장면은 {SCENES_MAX}개까지 넣을 수 있어요."
    for index, scene in enumerate(scenes, start=1):
        if not 1 <= scene["photo"] <= photo_count:
            return f"{index}번째 장면의 사진 번호가 글에 없어요(사진은 1~{photo_count}번)."
        if not SECONDS_MIN <= scene["seconds"] <= SECONDS_MAX:
            return f"{index}번째 장면 길이는 {SECONDS_MIN:g}~{SECONDS_MAX:g}초로 맞춰 주세요."
    if total_seconds(scenes) > TOTAL_MAX:
        return f"전체 길이가 {TOTAL_MAX:g}초를 넘어요. 장면을 줄이거나 짧게 해 주세요."
    return ""
