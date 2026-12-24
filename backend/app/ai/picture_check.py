"""그림 검수·완성본 검수의 Claude 지시문과 답 읽기(이슈 #147). 언제 무엇을 볼지·다시 그릴지는 app/shortform/picture_review.py·final_review.py.

- look: 그린 그림 한 장을 본다(그 장면의 일이 보이는지, 주인공 물건이 앞 그림과 같은지, 손·물건이 이상한지, 글자, 자막 자리).
- choose: 고쳐 그린 뒤 둘 가운데 나은 것.
- weakest: 편 전체를 작은 그림 한 장으로 보고 가장 약한 장면(최대 2).
- opening: 완성본의 첫 3초에 넘기지 않을 까닭이 있는지.
- mismatches: 완성본의 1초 간격 그림과 자막 시간표를 보고 글과 화면이 어긋난 장면(최대 3).
"""

from dataclasses import dataclass, field

from app.ai import shortform as writer

SYSTEM_PROMPT = "당신은 세로 짧은 해설 영상의 그림 감독입니다. 보이는 것만 근거로 판단하고, 요청한 JSON 하나만 답합니다."
TIMEOUT = 150
WEAK_MAX = 2
MISMATCH_MAX = 3
FIX_MAX = 500


@dataclass
class Picture:
    """검수할 그림 한 장."""

    n: int
    text: str
    image: bytes
    before: list = field(default_factory=list)  # [(장면 번호, JPEG)]: 앞서 그린 그림(물건 모양 견주기)
    hero: str = ""
    closed: str = ""  # 속이 드러나는 장면의 앞 그림이면 나중에 드러날 것(앞 그림에서는 닫혀 있어야 맞다)
    card: bool = False  # 글자 카드의 배경
    craft: str = ""


def _ask(parts: list) -> str:
    return writer.claude_parts(parts, SYSTEM_PROMPT, TIMEOUT)


def _problems(raw) -> list[str]:
    return [text for text in (writer._text(item, 120) for item in (raw if isinstance(raw, list) else [raw])) if text][:4]


def _about(item: Picture) -> str:
    lines = [f"[장면 {item.n}의 글] {writer._data(item.text, 200)}"]
    if item.hero:
        lines.append(f"[주인공 물건] {writer._data(item.hero, 300)}")
    if item.closed:
        lines.append(f"[알아 둘 것] 이 그림은 겉이 닫힌 앞 그림입니다. 속({writer._data(item.closed, 160)})은 다음 그림에서 드러나니 지금 안 보이는 것이 맞습니다.")
    if item.card:
        lines.append("[알아 둘 것] 글자 카드 뒤에 어둡게 깔리는 배경입니다. 장면과 어울리면 되고 한가운데가 비어 있어도 됩니다.")
    return "\n".join(lines)


LOOK_RULES = """[보는 것]
1. 글의 일: 이 장면 글이 말하는 일(대상·동작·상태)이 그림에서 바로 보이는가. 글과 반대이거나 다른 물건이면 탈락.
2. 같은 물건: 앞서 그린 그림이 있으면 주인공 물건의 모양·색·재질이 같은가. 구도와 거리가 다른 것은 괜찮습니다.
3. 이상한 곳: 손가락 수, 손이 물건을 뚫는 것, 부품이 끊기거나 둘로 겹친 것, 떠 있는 물건.
4. 글자: 그림 안에 글자·숫자·로고·글자처럼 보이는 무늬가 있는가. 있으면 탈락.
5. 자막 자리: 자막은 화면 위에서 55~60% 높이에 놓입니다. 꼭 보여야 할 것이 그 띠에만 있어 가려지는가.
취향 차이나 조금 아쉬운 정도는 통과입니다. 보는 사람이 바로 이상하다고 느끼거나 글을 못 알아들을 때만 탈락입니다."""


def look(item: Picture, ask=None) -> dict:
    """{ok, problems, fix}. fix는 그림 모델에 줄 고칠 점(영어)."""
    parts: list = []
    for n, image in item.before:
        parts += [f"[앞서 그린 장면 {n}] 견줄 그림입니다.", image]
    parts += ["[볼 그림]", item.image, f"""{_about(item)}

{LOOK_RULES}
{item.craft}

[답 형식] JSON 하나만. ok가 false일 때만 fix를 씁니다(그림 모델에게 줄 영어 지시, 무엇을 어떻게 바꿀지 구체적으로, 잘된 것은 그대로 두라고):
{{"ok": true, "problems": ["무엇이 어디에서 이상한지 한 줄"], "fix": "..."}}"""]
    data = writer.parse_json((ask or _ask)(parts))
    if not isinstance(data.get("ok"), bool):
        raise writer.ShapeError("ok가 없음")
    fix = " ".join(str(data.get("fix") or "").split())[:FIX_MAX]
    if not data["ok"] and not fix:
        raise writer.ShapeError("탈락인데 고칠 점이 없음")
    return {"ok": data["ok"], "problems": [] if data["ok"] else _problems(data.get("problems")), "fix": "" if data["ok"] else fix}


def choose(item: Picture, second: bytes, wrong: list[str], ask=None) -> dict:
    """{better: 1|2, problems}: 처음 그림(1)과 고쳐 그린 그림(2) 가운데 나은 것. problems는 고른 그림에 남은 문제."""
    parts: list = []
    for n, image in item.before[:1]:
        parts += [f"[앞서 그린 장면 {n}] 견줄 그림입니다.", image]
    parts += ["[그림 1: 처음 그림]", item.image, "[그림 2: 고쳐 그린 그림]", second, f"""{_about(item)}
[그림 1에서 걸린 점] {' / '.join(wrong) or '(없음)'}

{LOOK_RULES}

두 그림 가운데 이 장면에 쓸 하나를 고르세요. 걸린 점이 나아졌는지 먼저 보고, 새로 생긴 더 큰 문제가 있으면 그림 1을 고릅니다.
[답 형식] JSON 하나만. problems에는 고른 그림에 아직 남은 문제만(없으면 빈 목록): {{"better": 2, "problems": []}}"""]
    data = writer.parse_json((ask or _ask)(parts))
    if data.get("better") not in (1, 2):
        raise writer.ShapeError("better가 1이나 2가 아님")
    return {"better": data["better"], "problems": _problems(data.get("problems"))}


def weakest(sheet: bytes, texts: dict[int, str], ask=None) -> list[dict]:
    """한 편을 한 장으로 본 뒤 가장 약한 장면 [{n, why, fix}], 최대 WEAK_MAX. 모두 괜찮으면 빈 목록."""
    lines = "\n".join(f"{n}. {writer._data(text, 120)}" for n, text in texts.items())
    parts = [sheet, f"""한 편의 장면 그림을 차례대로 작게 붙인 것입니다(칸 왼쪽 위 숫자가 장면 번호).

[장면 글]
{lines}

한 편으로 이어 볼 때 가장 약한 장면을 {WEAK_MAX}개까지 고르세요. 약하다는 것은: 물건 모양·색·느낌이 혼자 다름, 바로 옆 장면과 구도가 똑같아 되풀이로 보임,
글이 말하는 일이 작은 화면에서 안 보임, 첫 장면인데 눈길을 못 끎. 고칠 까닭이 분명하지 않으면 고르지 않습니다(빈 목록도 좋은 답).
[답 형식] JSON 하나만. fix는 그림 모델에게 줄 영어 지시: {{"weak": [{{"n": 4, "why": "한 줄", "fix": "..."}}]}}"""]
    data = writer.parse_json((ask or _ask)(parts))
    if not isinstance(data.get("weak"), list):
        raise writer.ShapeError("weak가 목록이 아님")
    found: dict[int, dict] = {}
    for item in data["weak"]:
        if not isinstance(item, dict):
            continue
        n, fix = item.get("n"), " ".join(str(item.get("fix") or "").split())[:FIX_MAX]
        if isinstance(n, int) and n in texts and n not in found and fix:
            found[n] = {"n": n, "why": writer._text(item.get("why"), 120), "fix": fix}
    return list(found.values())[:WEAK_MAX]


def mismatches(sheets: list[bytes], table: list[tuple[float, float, int, str]], numbers: list[int], ask=None) -> list[dict]:
    """완성본에서 글과 화면이 어긋난 장면 [{n, at, why}], 최대 MISMATCH_MAX. 없으면 빈 목록."""
    rows = "\n".join(f"{start:.1f}~{end:.1f}초 장면 {n}: {writer._data(text, 80)}" for start, end, n, text in table)
    parts: list = [*sheets, f"""완성한 세로 영상을 1초마다 한 칸씩 붙인 것입니다(칸 왼쪽 위: 초와 장면 번호. 왼쪽 위부터 차례대로).

[자막 시간표]
{rows}

말하는 내용과 그때 화면이 **어긋난 장면**을 {MISMATCH_MAX}개까지 찾으세요. 어긋남이란: 말하는 일이 화면에서 반대로 되거나 아직·이미 끝나 있음,
말하는 물건이 화면에 없음, 자막이 꼭 봐야 할 곳을 가림. 예쁘지 않은 것, 다른 연출이 가능한 것은 적지 않습니다. 없으면 빈 목록이 맞는 답입니다.
[답 형식] JSON 하나만: {{"mismatches": [{{"n": 5, "at": 17, "why": "말은 막힌다고 하는데 화면은 아직 열려 있음"}}]}}"""]
    data = writer.parse_json((ask or _ask)(parts))
    if not isinstance(data.get("mismatches"), list):
        raise writer.ShapeError("mismatches가 목록이 아님")
    found: dict[int, dict] = {}
    for item in data["mismatches"]:
        if not isinstance(item, dict) or item.get("n") not in numbers or item["n"] in found:
            continue
        why = writer._text(item.get("why"), 140)
        try:
            at = max(0.0, float(item.get("at") or 0))
        except (TypeError, ValueError):
            at = 0.0
        if why:
            found[item["n"]] = {"n": item["n"], "at": round(at, 1), "why": why}
    return list(found.values())[:MISMATCH_MAX]


def opening(sheet: bytes, line: str, ask=None) -> dict:
    """{stay, why}: 첫 3초 화면(0·0.5·1·2·3초)을 처음 보는 사람이 넘기지 않을 까닭이 있는가. why는 까닭 또는 모자란 점 한 줄."""
    data = writer.parse_json((ask or _ask)([sheet, f"""세로 짧은 영상의 첫 3초입니다(왼쪽부터 0·0.5·1·2·3초). 목록을 넘기다 이 영상이 떴다고 생각하세요.

[이때 들리는 말] {writer._data(line, 200)}

이 영상을 **넘기지 않을 까닭**이 있는가? 보는 것: 첫 화면만 봐도 무슨 일인지 궁금한가, 1초 안에 눈에 띄는 일이 일어나는가,
첫 화면에 자막이 있고 읽히는가, 말과 화면이 같은 것을 가리키는가. 첫마디를 질문으로 바꾸라는 말은 하지 않습니다(정한 방향입니다).
[답 형식] JSON 하나만. why는 있으면 그 까닭, 없으면 무엇이 모자란지 한 줄: {{"stay": true, "why": "..."}}"""]))
    if not isinstance(data.get("stay"), bool):
        raise writer.ShapeError("stay가 없음")
    return {"stay": data["stay"], "why": writer._text(data.get("why"), 140)}
