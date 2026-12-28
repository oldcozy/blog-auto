"""본보기 꾸러미(이슈 #147): 사용자가 좋다고 한 편을 기록해 두고, 새 편의 지시문에 짧게 보여 준다.

- 처음부터 든 것: 이 폴더의 <이름>/example.json(주유기 편). [본보기로 기록]한 것: 업로드 폴더 shortform_examples/<이름>/example.json
  (Docker 볼륨이라 새로 배포해도 남는다). 모양은 같다: title·topic·kind·words(글감 맞추기)·own(옮겨 가면 안 되는 낱말)·look·hero·
  flow·craft·scenes(n·seconds·text·picture)·motions(n·note·recipe)·lessons(wrong·fix)·sounds(bed·sounds).
- 끼우는 자리는 단계마다 작은 함수 하나다: 대본 for_script, 그림 picture_block, 움직임 motion_block, 소리 sound_block.
- 기록한 것은 기록한 사람의 편에만 쓴다(owner, #145): 다른 사람 것은 목록에도 지시문에도 나오지 않는다. owner를 안 주면 처음부터 든 것만.
- 흐름과 솜씨만 배우게 하고 물건·문장은 베끼지 않게 한다. 대본은 본보기의 물건 낱말(own)이 섞여 나오면 한 번 다시 묻는다.
- 끄는 스위치: SHORTFORM_EXAMPLES=off(모두), 또는 켤 단계만 script,picture,motion,sound. 끄면 지시문이 이 기능 전과 똑같다.
"""

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from app.ai import story as stories
from app.config import get_settings

logger = logging.getLogger("worker")

HERE = Path(__file__).parent
FOLDER = "shortform_examples"
FILE = "example.json"
KINDS = ("script", "picture", "motion", "sound")
RULE = "**흐름과 솜씨만 따르고 물건·문장은 베끼지 않습니다.** 본보기에 나오는 물건·낱말·숫자는 이번 주제와 상관없습니다."
_WORD = re.compile(r"[가-힣A-Za-z0-9]{2,}")


@dataclass(frozen=True)
class Example:
    key: str
    data: dict
    built_in: bool = False

    @property
    def title(self) -> str:
        return str(self.data.get("title") or self.data.get("topic") or self.key)


def on(kind: str) -> bool:
    chosen = {part.strip().lower() for part in get_settings().shortform_examples.split(",")}
    return "on" in chosen or kind in chosen


def user_root() -> Path:
    return Path(get_settings().upload_dir) / FOLDER


def _read(folder: Path, built_in: bool) -> Example | None:
    try:
        data = json.loads((folder / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning(f"shortform example not readable: {folder.name}", extra={"job_id": folder.name, "stage": "shortform_example"})
        return None
    return Example(folder.name, data, built_in) if isinstance(data, dict) else None


def _folders(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if (p / FILE).is_file()) if root.is_dir() else []


def built_in() -> list[Example]:
    return [one for one in (_read(folder, True) for folder in _folders(HERE)) if one]


def recorded(owner: int | None) -> list[Example]:
    """owner가 기록한 것."""
    found = [one for one in (_read(folder, False) for folder in _folders(user_root())) if one]
    return [one for one in found if owner is not None and one.data.get("owner_id") == owner]


def _stems(text: str) -> set[str]:
    """낱말 앞 두 글자(조사·어미가 달라도 맞게)."""
    return {word[:2].lower() if re.match(r"[가-힣]", word) else word.lower() for word in _WORD.findall(str(text or ""))}


def pick(topic: str, limit: int = 1, owner: int | None = None) -> list[Example]:
    """글감과 낱말이 많이 겹치는 차례로. 겹치는 것이 없으면 처음부터 든 것 하나(흐름·솜씨는 어느 글감에나 쓸모가 있다)."""
    wanted = _stems(topic)
    ranked = []
    for order, one in enumerate([*recorded(owner)[::-1], *built_in()]):
        mine = _stems(" ".join([one.title, str(one.data.get("topic") or ""), *map(str, one.data.get("words") or [])]))
        ranked.append((-len(wanted & mine), order, one))
    ranked.sort(key=lambda item: item[:2])
    near = [one for score, _, one in ranked if score < 0][:limit]
    return near or [one for _, _, one in ranked if one.built_in][:1]


def _line(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


# ---------- 대본 ----------

def script_block(topic: str, owner: int | None = None) -> str:
    if not on("script"):
        return ""
    parts = []
    # 짜임의 본보기는 대본 지시문에 이미 있다(app/ai/story.EXAMPLES). 처음부터 든 주유기 편은 #159 전 짜임(비밀을 먼저 다 말함)이라 대본에는
    # 보이지 않고, 기록한 편은 예전 짜임이면 말투만 배우게 한다(옛 구조가 되살아나지 않게)
    for one in [one for one in pick(topic, 2, owner) if not one.built_in]:
        scenes = one.data.get("scenes") or []
        flow = one.data.get("flow") or []
        old = not set(flow) <= set(stories.PARTS) or not flow
        flow = [] if old else flow
        lines = [f"[본보기] 사용자가 좋다고 한 편 \"{_line(one.title, 60)}\"의 {'말투와 그림' if old else '짜임'}. {RULE}"
                 + (" **차례와 짜임은 이것이 아니라 위 [2단계: 차례]를 따릅니다.**" if old else "")]
        for index, scene in enumerate(scenes[:16]):
            job = f"{_line(flow[index], 40)}: " if index < len(flow) else ""
            lines.append(f"{index + 1}. ({float(scene.get('seconds') or 0):g}초) {job}\"{_line(scene.get('text'), 90)}\"")
        lines += [f"- 그림 솜씨: {_line(tip, 120)}" for tip in (one.data.get("craft") or [])[:4]]
        parts.append("\n".join(lines))
    return "\n\n".join(parts[:2])


def leaked(topic: str, text: str, *known: str, owner: int | None = None) -> list[str]:
    """이번 주제·조사에는 없는데 결과에 섞여 나온 본보기의 물건 낱말."""
    allowed, text = " ".join([topic, *known]).lower(), text.lower()
    own = set()
    for one in {item.key: item for item in [*pick(topic, 2, owner), *built_in()]}.values():
        words = {str(word).lower() for word in one.data.get("own") or [] if len(str(word)) >= 2}
        if not any(word in topic.lower() for word in words):  # 본보기와 같은 물건 이야기면 옮겨 온 것이 아니다
            own |= words
    own |= {word.lower() for word in stories.example_for(" ".join([topic, *known[:1]])).own}  # 대본 지시문의 본보기(story.EXAMPLES)
    return sorted(word for word in own if word in text and word not in allowed)


LEAKED = "본보기의 물건이 옮겨 왔어요: {words}. 이번 주제의 물건으로만 쓰세요"


def for_script(prompt: str, finish, fallback, topic: str, title: str, research: dict | None, owner: int | None = None):
    """대본 지시문에 본보기를 붙이고, 본보기의 물건이 옮겨 온 첫 답은 한 번 다시 묻게 한다. (지시문, finish, fallback).
    다시 물은 답도 쓸 수 없으면 옮겨 온 첫 답이라도 쓴다(본보기 때문에 대본이 실패하지 않게)."""
    if not on("script"):
        return prompt, finish, fallback
    block = script_block(topic, owner)
    known = (title, json.dumps(research or {}, ensure_ascii=False))
    tries, first = [], []

    def checked(data):
        """첫 답만 본다. 다른 까닭으로 다시 묻게 됐으면 그 까닭 뒤에 이 말도 붙인다(다시 묻기는 한 번뿐이다)."""
        from app.ai.shortform import SceneFitError, ShapeError

        tries.append(1)
        if len(tries) > 1:
            return finish(data)
        try:
            made = finish(data)
        except (ShapeError, SceneFitError) as exc:
            words = leaked(topic, json.dumps(data, ensure_ascii=False), *known, owner=owner)
            if words:
                raise type(exc)(f"{exc}; {LEAKED.format(words=', '.join(words))}") from exc
            raise
        words = leaked(topic, _texts(made), *known, owner=owner)
        if words:
            first.append(made)
            raise ShapeError(LEAKED.format(words=", ".join(words)))
        return made

    def either():
        found = fallback() if fallback is not None else None
        return found if found is not None else (first[0] if first else None)

    return f"{prompt}\n\n{block}\n\n답은 위 [답 형식]의 JSON 하나만 합니다." if block else prompt, checked, either


def _texts(made) -> str:
    """finish가 돌려준 것에서 장면 글과 그림 지시문. (장면, 이야기)처럼 묶어 돌려줘도 읽는다."""
    scenes = made[0] if isinstance(made, tuple) and made and isinstance(made[0], list) else made
    return " ".join(f"{s.get('text') or ''} {(s.get('visual') or {}).get('prompt') or ''} {(s.get('visual') or {}).get('text') or ''}"
                    for s in scenes or [] if isinstance(s, dict))


# ---------- 그림 ----------

def picture_block(topic: str, owner: int | None = None) -> str:
    """그림 검수가 다시 그릴 때 참고할 솜씨(물건 이름 없이). 그림 모델에는 본보기의 물건이 옮겨 가기 쉬워 지시문째 보이지 않는다."""
    if not on("picture"):
        return ""
    tips = [_line(tip, 120) for one in pick(topic, 1, owner) for tip in (one.data.get("craft") or [])[:4]]
    return "\n".join(["[좋았던 편의 그림 솜씨]", *(f"- {tip}" for tip in tips)]) if tips else ""


# ---------- 움직임 ----------

def _outline(recipe: dict) -> str:
    """레시피의 구성만(좌표·코드 없이): 카메라가 얼마나 가는지, 어떤 효과를 언제 얼마나."""
    camera = recipe.get("camera") or {}
    moves = f"확대 {camera.get('zoom')}, 이동 {camera.get('pan')}, 다가감 {camera.get('push')}"
    effects = []
    for item in recipe.get("effects") or []:
        when = item.get("at") or item.get("fill_at") or [item.get("start", 0), item.get("end", 1)]
        effects.append(f"{item.get('type')}(세기 {item.get('strength')}, 때 {when[0]:g}~{when[1]:g})")
    if (recipe.get("custom") or {}).get("glsl"):
        effects.append("custom(이 그림만의 사건)")
    return f"카메라 {moves} / 효과 {', '.join(effects) or '없음'}"


def motion_block(text: str, skip=(), owner: int | None = None) -> str:
    """통과한 움직임의 구성 두 개와 '잘못 → 고친 것'. 좌표·코드는 그 그림에서만 맞아 보이지 않는다."""
    if not on("motion"):
        return ""
    lines = []
    for one in pick(text, 1, owner):
        wanted = _stems(text)
        usable = [m for m in one.data.get("motions") or []
                  if not any(e.get("type") in skip for e in (m.get("recipe") or {}).get("effects") or [])]
        near = sorted(usable, key=lambda m: -len(wanted & _stems(m.get("note"))))[:2]
        lines += [f"- {_line(m.get('note'), 140)} → {_outline(m['recipe'])}" for m in near]
        lines += [f"- 잘못: {_line(l.get('wrong'), 90)} → 고침: {_line(l.get('fix'), 90)}" for l in (one.data.get("lessons") or [])[:9]]
    return "\n".join([f"[본보기: 통과한 구성과 채점에서 고친 것] {RULE}", *lines]) if lines else ""


# ---------- 소리 ----------

def sound_block(topic: str, owner: int | None = None) -> str:
    if not on("sound"):
        return ""
    for one in pick(topic, 1, owner):
        plan = one.data.get("sounds") or {}
        rows = [f"- 장면 {s.get('scene')} {float(s.get('at') or 0):g}초 {s.get('name')}({s.get('level', 'normal')}): {_line(s.get('why'), 50)}"
                for s in (plan.get("sounds") or [])[:18]]
        if rows:
            return "\n".join([f"\n[본보기] 좋았던 편(장면 {len(one.data.get('scenes') or [])}개)의 소리 자리, 배경음 {plan.get('bed')}. {RULE}", *rows])
    return ""


# ---------- 기록·지우기([본보기로 기록]) ----------

RECORD_MAX = 8
_PARTICLE = re.compile(r"(에서|은|는|이|가|을|를|의)$")  # 이것이 붙은 낱말만 이름으로 본다('떨어질까' 같은 말은 아니다)


def key_of(shortform_id: int) -> str:
    return f"sf-{int(shortform_id)}"


def own_words(topic: str, title: str) -> list[str]:
    """주제·제목의 이름 낱말(조사를 뗀 세 글자 넘는 것): 다른 편으로 옮겨 가면 안 되는 물건 이름."""
    found = []
    for word in _WORD.findall(f"{topic} {title}"):
        word, cut = _PARTICLE.subn("", word)
        if cut and len(word) >= 3 and word not in found:  # 두 글자는 흔한 말('이유' 등)이 많아 뺀다
            found.append(word)
    return found[:6]


def save(shortform_id: int, data: dict) -> str:
    """기록 하나를 쓴다(같은 편이면 덮어쓴다). 그 사람 것이 RECORD_MAX개 차 있으면 ValueError(쉬운 말)."""
    key = key_of(shortform_id)
    if len([one for one in recorded(data.get("owner_id")) if one.key != key]) >= RECORD_MAX:
        raise ValueError(f"본보기는 {RECORD_MAX}개까지예요. 하나를 지운 뒤 다시 눌러 주세요")
    folder = user_root() / key
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f"{FILE}.part"
    part.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    part.replace(folder / FILE)
    return key


def remove(key: str) -> bool:
    """기록한 본보기 하나를 지운다(처음부터 든 것은 지우지 않는다)."""
    if not re.fullmatch(r"sf-\d+", key):
        return False
    folder = user_root() / key
    if not (folder / FILE).is_file():
        return False
    (folder / FILE).unlink()
    (folder / f"{FILE}.part").unlink(missing_ok=True)
    try:
        folder.rmdir()
    except OSError:
        pass  # 다른 파일이 남아 있으면 폴더는 둔다
    return True
