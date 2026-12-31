"""붙여 넣은 대본(paste.py, 이슈 #211)에 글 말고 필요한 것을 Claude에게 받아 붙인다: 말하는 이, 화면 속 장난, 그림 지시, 구도, 강조 낱말, 등장인물.

문장은 사람이 쓴 그대로다. 장면의 글은 언제나 붙여 넣은 줄(lines)에서 가져오고, 답에 글이 있어도 읽지 않는다. 강조 표시(==)를 넣어 글자가
달라지면 그 강조를 버린다(mark). 이야기 심판(absurd.judge)은 병맛에서만 따로 한 번 부르고 지적은 화면에 참고로만 보인다.
"""

from dataclasses import dataclass, field

from app.ai import absurd
from app.ai import shortform as writer
from app.ai import shortform_picture as picture
from app.ai import story as stories
from app.clips.scenes import MARK, has_breaks, has_marks, plain_text
from app.shortform import accent, factcheck, mood

GAGS_MAX = 4  # 화면 속 장난은 서너 장면에만
KEYWORD_MAX = 16  # 강조 낱말 하나의 글자 수(자막 한 줄 안)
NAMES_MAX = 6
PEOPLE_MAX = 5


@dataclass
class FillJob:
    mood: str
    topic: str
    title: str
    lines: list[str]
    options: dict = field(default_factory=dict)
    image_on: bool = False
    before: dict | None = None  # [이어서 만들기]로 만든 편의 앞 편
    id: str = ""  # 이 일의 이름표(그만두고 다시 시작한 뒤에 온 예전 답을 가른다, paste.py)


# ---------- 지시문 ----------

def build_prompt(job: FillJob) -> str:
    made_up = job.mood == mood.ABSURD
    shots = ", ".join(f"{name}({label})" for name, label in writer.SHOT_GUIDE.items() if name != "diagram")
    kinds = "upload_video(기본)" + (", gen_image(AI 그림 한 장)" if job.image_on else "")
    style = writer._text(job.options.get("visual_style"), 300)
    style_rule = (f"visual_style은 \"{style}\"로 고정합니다." if style else
                  "visual_style: 한 편 전체에 쓸 색감·빛·질감을 영어 한두 문장으로(구도·장소·글자·상표 없음).")
    kind = ("말도 안 되는 일이 진지한 말투로 이어지는 지어낸 이야기입니다. 사실인지 따지지 않습니다." if made_up else
            "무엇을 설명하거나 들려주는 영상입니다. 대본에 없는 사실(숫자·연도·이름)을 그림 지시에 보태지 않습니다.")
    people = ("  표정이 아니라 **행동과 물건**으로 알아보게 합니다(뒷모습·손·서 있는 자리만 보여도 뜻이 통하게)." if made_up else picture.PEOPLE_GUIDE)
    names_rule = "" if made_up else ("\n- names: 그 줄에 나온 실제 고유 이름(사람·회사·상표·기관·장소·작품)을 줄에 적힌 글자 그대로. 하나도 빼지 않습니다. "
                                     "없으면 빈 목록입니다. 보통 낱말은 적지 않습니다.")
    look_rule = "" if made_up else f"\n{picture.LOOK_GUIDE}"
    look_answer = "" if made_up else '"picture_look": "photo", "picture_look_why": "...", '
    names_answer = "" if made_up else '"names": [], '
    lines = "\n".join(f"{n}. {writer._data(line, 400)}" for n, line in enumerate(job.lines, start=1))
    return f"""사람이 직접 쓴 세로 짧은 영상의 대본입니다. **문장은 한 글자도 바꾸지 않습니다.** 문장은 다시 적지 말고, 줄마다 화면에 필요한 것만 채워 주세요.
{kind}

[제목] {writer._text(job.title, 100)}

[대본] (번호. 읽는 글. 한 줄이 장면 하나입니다)
{lines}

[줄마다 채울 것]
- n: 줄 번호. 1번부터 {len(job.lines)}번까지 하나도 빼거나 합치거나 나누지 않습니다.
- speaker: 큰따옴표로 묶은 말이 있는 줄에만 그 말을 한 사람. characters의 name과 같게 적습니다. 앞뒤 줄을 보고 누가 말했는지 정합니다.
  따옴표가 없는 줄(읽어 주는 사람의 말)은 빈 글자입니다.
- gag: 글로 말하지 않는 작은 장난이 화면에 있으면 한국어 한 줄. 서너 줄에만, 이야기를 가리지 않는 작은 것으로. action에도 영어로 같이 적습니다. 나머지는 빈 글자.
- keyword: 자막에서 색을 넣어 강조할 낱말 하나를 줄에 적힌 글자 그대로. 영상 전체에서 2~{writer.KEYWORDS_MAX}줄에만, 나머지는 빈 글자.{names_rule}
- accent: 그 줄의 강조 색 하나.
{writer.ACCENT_RULE}

[화면] 줄마다 visual을 정합니다. 화면 속 글자는 깨지므로 글자·숫자·간판·상표는 넣지 않습니다.
- visual.kind: {kinds}.
- visual.setting: 어디에서 벌어지는지 영어 한 문장. visual.action: 무엇이 보이고 어떻게 움직이는지 영어 1~2문장. 등장인물은 name이 아니라 look으로 적습니다.
{people}
- visual.change: 눈앞의 무엇이 어떻게 바뀌는지 한국어 한 줄 "A → B". 카메라가 움직이는 것만 적으면 안 됩니다.
- visual.shot: {shots}. 이웃한 두 줄은 다른 것을 고르고, 첫 줄은 {'·'.join(writer.SHOT_OPENERS)} 가운데 하나입니다.
{writer.WIDE_RULE}

[한 편에 하나씩]
- characters: 주인공과 두 줄 넘게 나오거나 말을 하는 사람(동물·물건도 됩니다) {{name: 대본에서 부르는 말, look: 생김새와 옷을 영어 한 줄로}}. {PEOPLE_MAX}명까지, 없으면 빈 목록.
- hero: 중심 물건 하나의 모습을 영어 한 줄로(모양·색·재질). 나오는 줄마다 visual.hero를 true로 합니다. 없으면 빈 글자.
- visual_context: 모든 그림에 붙일 영어 1~3문장. 주인공이나 주제의 대상이 어떻게 생겼는지와 배경(한국의 어떤 곳인지)만.
- {style_rule}{look_rule}

[답 형식] JSON 하나만:
{{"characters": [{{"name": "나", "look": "..."}}], "hero": "...", "visual_context": "...", "visual_style": "...", {look_answer}
 "scenes": [{{"n": 1, "speaker": "", "gag": "", "keyword": "", {names_answer}"accent": "key",
 "visual": {{"kind": "upload_video", "shot": "wide", "setting": "...", "change": "A → B", "action": "..."}}}}]}}
"""


# ---------- 답 읽기 ----------

def mark(line: str, keyword, left: int) -> str:
    """line의 keyword 하나에 강조 표시를 넣은 글. 넣을 수 없거나 표시를 빼고 나서 한 글자라도 달라지면 line 그대로."""
    word = str(keyword or "").replace(MARK, "").strip() if isinstance(keyword, str) else ""
    if left <= 0 or MARK in line or not word or len(word) > KEYWORD_MAX or has_breaks(word) or word not in line:
        return line
    marked = line.replace(word, f"{MARK}{word}{MARK}", 1)
    return marked if marked.replace(MARK, "") == line and plain_text(marked) == plain_text(line) and has_marks(marked) else line


def _by_line(raw, count: int) -> list[dict]:
    """줄마다의 답. 빠진 줄이 있거나 그림 지시가 비면 ShapeError(한 번 다시 묻는다)."""
    if not isinstance(raw, list):
        raise writer.ShapeError("scenes가 목록이 아님")
    found: dict[int, dict] = {}
    for item in raw:
        n = absurd._numbers(item.get("n"), count) if isinstance(item, dict) else []
        if n:
            found.setdefault(n[0], item)
    missing = [n for n in range(1, count + 1) if n not in found]
    if missing:
        raise writer.ShapeError(f"scenes에 빠진 줄: {missing}")
    blank = [n for n, item in found.items() if not isinstance(item.get("visual"), dict) or not writer._text(item["visual"].get("action"), 400)]
    if blank:
        raise writer.ShapeError(f"visual.action이 빈 줄: {sorted(blank)}")
    return [found[n] for n in range(1, count + 1)]


def finish(data: dict, job: FillJob) -> "writer.Script":
    """답 → 장면 목록. 글은 job.lines에서만 온다."""
    items = _by_line(data.get("scenes"), len(job.lines))
    allowed = {"upload_video", *(("gen_image",) if job.image_on else ())}  # 글자 카드·속 그림은 확인한 사실의 숫자와 원리를 보이는 것이다
    hero = picture.hero_text(data.get("hero"))
    visuals = [writer.read_visual({**item["visual"], "label": "", "reveal": ""}, allowed, hero) for item in items]
    writer.plan_shots(visuals)
    style = writer._text(job.options.get("visual_style"), 300) or writer._text(data.get("visual_style"), 300) or writer.DEFAULT_VISUAL_STYLE
    writer.write_prompts(visuals, style, writer._text(data.get("visual_context"), writer.CONTEXT_MAX))
    left = writer.KEYWORDS_MAX - sum(has_marks(line) for line in job.lines)
    gags, scenes = 0, []
    for n, (line, item, visual) in enumerate(zip(job.lines, items, visuals), start=1):
        text = mark(line, item.get("keyword"), left)
        left -= text != line
        scene = {"n": n, "text": text, "claim_ids": [], "names": _names(item.get("names"), line) if job.mood != mood.ABSURD else [],
                 "visual": visual, "seconds": writer.scene_seconds(text), "accent": accent.resolve(item.get("accent"), text)}
        speaker, gag = writer._text(item.get("speaker"), 120), writer._text(item.get("gag"), 120)
        if speaker and absurd._QUOTE.search(line):
            scene["speaker"] = speaker
        if gag and gags < GAGS_MAX:
            scene["gag"] = gag
            gags += 1
        scenes.append(scene)
    return writer.Script(scenes, mood.recommend_look() if job.mood == mood.ABSURD else writer.pick_look(data, scenes))


def _names(raw, line: str) -> list[str]:
    """그 줄에 정말 있는 이름만."""
    found = [writer._text(name, 60) for name in raw] if isinstance(raw, list) else []
    said = factcheck.norm(plain_text(line))
    return list(dict.fromkeys(name for name in found if factcheck.norm(name) and factcheck.norm(name) in said))[:NAMES_MAX]


# ---------- 부르기 ----------

def run(job: FillJob, ask=None) -> dict:
    """{scenes, look, story}. 부르지 못하면 AIError(장면은 붙여 넣은 그대로 남는다, paste.py)."""
    fake = writer._fake() and ask is None
    ask = ask or (absurd._claude if job.mood == mood.ABSURD else writer._claude)
    data, scenes = _made(fake_answer(job), job) if fake else writer._ask_twice(
        build_prompt(job), lambda found: _made(found, job), ask, what="장면 설명")
    return {"scenes": list(scenes), "look": scenes.look, "story": _absurd_story(data, scenes, job, ask, fake) if job.mood == mood.ABSURD else _plain_story(data, scenes)}


def _made(data: dict, job: FillJob) -> tuple[dict, "writer.Script"]:
    return data, finish(data, job)


def _absurd_story(data: dict, scenes: list[dict], job: FillJob, ask, fake: bool) -> dict:
    """심판의 지적은 참고로만: 문장을 고쳐 쓰게 하지 않는다. 사람이 쓴 글이라 본보기와 닮았다는 지적은 뺀다."""
    own = "\n".join(job.lines)
    if fake:
        found = ([{"key": key, "label": label, "ok": True, "text": f"가짜 판정이에요({label})", "scenes": []} for key, label in absurd.VERDICTS.items()], [])
    else:
        found = absurd.judge(job.topic, job.title, scenes, job.before, ask, own)
    if found:
        found = found[0], [item for item in found[1] if item["kind"] != "copy"]
    code = absurd.problems(scenes, job.topic, job.title, job.before, wish=own)
    return absurd._story({"characters": data.get("characters")}, scenes, job.topic, job.title, found, code, 0)


def _plain_story(data: dict, scenes: list[dict]) -> dict:
    """담백하게: 글만 보고 아는 것만 짚는다(찾아 둔 사실이 없어 이야기 검토는 부르지 않는다)."""
    people = [{"name": writer._text(who.get("name"), 40), "look": writer._text(who.get("look"), 200)}
              for who in absurd._dicts(data.get("characters"))[:PEOPLE_MAX] if writer._text(who.get("name"), 40)]
    return {"hooks": [], "hook": plain_text(scenes[0]["text"]), "new_title": "", "drop": [], "chosen": "", "characters": people,
            "warnings": stories.style_problems(scenes) + stories.size_problems(scenes, count=stories.PASTED_SCENES)}


def fake_answer(job: FillJob) -> dict:
    """AI_PROVIDER=fake: 따옴표가 있는 줄마다 말하는 이를 넣은 정해진 답."""
    shots = ("wide", "macro", "front", "process", "aerial", "scale")
    return {"characters": [{"name": "나", "look": "a person in gray pajamas"}], "hero": "a round yellow alarm clock",
            "visual_context": "A small Korean alley.", "visual_style": "Soft toy-like look.",
            "scenes": [{"n": n, "speaker": "나" if absurd._QUOTE.search(line) else "", "gag": "창가에 고양이가 앉아 있다" if n == 2 else "", "keyword": "",
                        "names": [], "accent": "key",
                        "visual": {"kind": "upload_video", "shot": shots[n % len(shots)], "setting": f"Setting {n}", "change": f"빈 골목 {n} → 불이 켜짐",
                                   "action": f"Scene {n}", "hero": n % 2 == 0}}
                       for n, line in enumerate(job.lines, start=1)]}
