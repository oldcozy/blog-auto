"""숏폼 소리 자리 정하기(이슈 #147): 대본·장면 시각·움직임을 보고 어느 장면 몇 초에 어떤 효과음을 넣을지 Claude가 고른다.

소리는 app/shortform/sound.py의 표에 있는 이름만 쓴다. 여기서는 "언제 무엇을 얼마나"만 정하고, 화면·말의 순간에 맞추는 일과
크기 맞추기는 코드가 한다. 실패하면 오류를 올리고, 부르는 쪽(render.sound_plan)이 배경음 + 장면 넘어감 소리로 간다."""

import hashlib
import json

from app.ai import claude_code
from app.ai import shortform as writer
from app.shortform import sound

VERSION = "1"  # 지시문·답 규칙이 바뀌면 올린다(저장한 예전 계획을 다시 정한다)
PER_SCENE = 3
TIMEOUT = 150
SYSTEM_PROMPT = "당신은 세로 짧은 영상의 소리 연출가입니다. 요청한 JSON 하나만 답합니다."


def plan_key(scenes: list[sound.SceneTime], examples: str = "") -> str:
    """같은 대본·시각·움직임이면 저장한 계획을 다시 쓴다(소리 설정만 바꿀 때 Claude를 부르지 않는다)."""
    seed = [VERSION, examples, [[s.n, round(s.start, 1), round(s.seconds, 1), s.text, [[m.at, m.text] for m in s.moments]] for s in scenes]]
    return hashlib.sha256(json.dumps(seed, ensure_ascii=False).encode()).hexdigest()[:20]


def _scene_lines(scene: sound.SceneTime) -> str:
    def inside(at: float) -> str:
        return f"{max(0.0, at - scene.start):.1f}"

    lines = [f"[장면 {scene.n}] 길이 {scene.seconds:.1f}초", f"- 말: {scene.text}"]
    if scene.words:
        lines.append("- 말의 때: " + " / ".join(f"{inside(at)} {word}" for word, at in scene.words[:40]))
    if scene.visual:
        lines.append(f"- 그림: {scene.visual[:300]}")
    if scene.moments:
        lines.append("- 화면의 순간: " + " / ".join(f"{inside(m.at)}~{inside(m.end)} {m.text}" for m in scene.moments))
    return "\n".join(lines)


def build_prompt(topic: str, scenes: list[sound.SceneTime], examples: str = "") -> str:
    table = "\n".join(f"- {name}: {rule.text}. {f'{rule.seconds:g}초(최대 {rule.longest:g}초로 늘일 수 있음)' if rule.longest > rule.seconds else '짧은 소리 하나'}"
                      for name, rule in sound.EFFECTS.items())
    beds = ", ".join(f"{name}({rule.text})" for name, rule in sound.BEDS.items())
    body = "\n\n".join(_scene_lines(scene) for scene in scenes)
    return f"""주제가 "{topic}"인 세로 해설 영상에 넣을 효과음 자리와 배경음을 정해 주세요. 목소리가 주인공이고 소리는 화면을 믿게 만드는 양념입니다.

[쓸 수 있는 효과음] 이 이름만 씁니다.
{table}

[배경음] {beds} 가운데 하나. 이야기의 분위기에 맞는 것.

[규칙]
- 화면에서 실제로 보이는 일에만 소리를 붙입니다. 그 소리가 날 까닭이 없는 장면은 비워 둡니다. 모든 장면에 넣지 않습니다(절반쯤이면 충분).
- 때는 "화면의 순간"과 "말의 때"에 맞춥니다. 걸리거나 닫히는 소리는 그 낱말이 나오는 바로 그때, 흐르는 소리는 흐르는 동안.
- 가장 중요한 한 순간(정답·반전)에만 strong을 씁니다. 이어지는 소리(흐름·바람·웅)는 soft나 normal.
- 장면이 넘어가는 휙(whoosh, at 0)은 이야기의 큰 마디가 바뀌는 곳에만 2~4번.
- 한 장면에 {PER_SCENE}개까지. 같은 소리를 줄줄이 되풀이하지 않습니다.
- at은 그 장면이 시작하고부터의 초, seconds는 늘일 수 있는 소리에만 씁니다.
{examples}
[장면]
{body}

[답 형식] JSON 하나만:
{{"bed": "calm", "sounds": [{{"scene": 2, "at": 1.4, "name": "click", "seconds": null, "level": "soft|normal|strong", "why": "걸쇠가 걸리는 순간"}}]}}"""


def finish(answer: dict, scenes: list[sound.SceneTime]) -> dict:
    """답을 표와 장면 길이 안으로 맞춘다. 쓸 수 있는 것이 없으면 ShapeError(소리를 일부러 비운 답은 받아들인다)."""
    raw = answer.get("sounds")
    if not isinstance(raw, list):
        raise writer.ShapeError("sounds가 목록이 아님")
    by_no = {scene.n: scene for scene in scenes}
    kept, wrong, count = [], [], {}
    for item in raw:
        if not isinstance(item, dict):
            wrong.append("모양이 다른 항목")
            continue
        try:
            n, at, seconds = int(item.get("scene")), float(item.get("at") or 0), float(item.get("seconds") or 0)
        except (TypeError, ValueError):
            wrong.append("숫자가 아닌 scene·at·seconds")
            continue
        name = str(item.get("name") or "").strip()
        scene = by_no.get(n)
        if name not in sound.EFFECTS or scene is None or not -0.05 <= at < scene.seconds or seconds != seconds:
            wrong.append(f"장면 {n} {at:g}초 {name}")
            continue
        if count.get(n, 0) >= PER_SCENE:
            continue
        count[n] = count.get(n, 0) + 1
        level = item.get("level")
        kept.append({"scene": n, "at": round(max(0.0, at), 2), "name": name, "level": level if level in sound.LEVELS else "normal",
                     **({"seconds": round(seconds, 1)} if seconds > 0 else {}), "why": writer._text(item.get("why"), 60)})
    if raw and not kept:
        raise writer.ShapeError("쓸 수 있는 소리가 하나도 없음: " + ", ".join(wrong[:4]))
    bed = answer.get("bed")
    return {"bed": bed if bed in sound.BEDS else "calm", "sounds": kept}


def plan_sounds(topic: str, scenes: list[sound.SceneTime], examples: str = "", ask=None) -> dict:
    """{bed, sounds:[{scene, at, name, level, seconds?, why}]}. 실패는 AIError·ShapeError 계열로 올린다."""
    ask = ask or (lambda prompt: claude_code.run_text(prompt, system_prompt=SYSTEM_PROMPT, timeout=TIMEOUT))
    return writer._ask_twice(build_prompt(topic, scenes, examples), lambda answer: finish(answer, scenes), ask, "소리 계획")
