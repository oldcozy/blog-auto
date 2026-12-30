"""[그림을 보고 고친 것]을 화면에 보이는 모양으로(이슈 #191): 짧은 한 줄과, 펼치면 보일 지적들.

고칠 방법(fix)은 AI끼리 쓰는 지시라 보이지 않는다. 저장한 값은 바꾸지 않고 여기서 줄인다. 예전 편에는 "까닭 → 방법 / 까닭 → 방법. 끝"을 이은
글 한 줄(asset_meta["looked"])만 있어 그것을 다시 나눈다. shortform의 다른 모듈을 부르지 않는다(assets와 doll이 함께 쓴다)."""

import json
import re

from app.clips import block_scene as blocks

ENDS = {"kept": "고친 것보다 처음 것이 나아 그대로 뒀어요", "unfixed": "고쳐 쓰지 못해 처음 것을 그대로 뒀어요", "left": "고쳤지만 아직 아쉬운 데가 남았어요",
        "unseen": "고친 뒤 다시 보지 못했어요"}
HEAD = "그림을 보고 고친 것: "  # 저장하는 한 줄의 머리
SHORT_MAX = 60
_REFUSED = {"places": "곳이", "cast": "인물의 생김새가", "things": "물건의 모양이", "scenes": "장면마다의 줄거리가"}
_WORDS = {"feel": "표정", "fill": "담긴 것", "topping": "고명"}  # 지적에 자주 섞이는 형식의 말
# 이름을 우리말로 바꾼 뒤에도 영어 소문자 낱말(moves·knee·angry)이나 JSON이 남은 문장은 형식 이야기이고, "…세요"는 고치는 법이다
_FORMAT = re.compile(r"[{}\[\]`]|(?<![A-Za-z0-9])(?!(?:cm|mm|km|kg)(?![A-Za-z]))[a-z][a-z0-9_]+|세요$")
_JOSA = {"이": "이가", "가": "이가", "은": "은는", "는": "은는", "을": "을를", "를": "을를", "과": "과와", "와": "과와"}


def names_for(sheet: dict, prompt: str) -> dict[str, str]:
    """그림 줄에 적힌 장면 설명(JSON 글)까지 본 이름표."""
    try:
        scene = json.loads(prompt or "{}")
    except ValueError:
        scene = {}
    return names(sheet, scene if isinstance(scene, dict) else {})


def names(sheet: dict, scene: dict | None = None) -> dict[str, str]:
    """영어 이름 → 화면에 보일 이름: 등장인물표의 이름 → 그 인물·물건의 종류 → 종류의 영어 이름 자체와 형식의 말."""
    kinds = {kind: label.split("(")[0].split("·")[0].split(".")[0].strip() for kind, label in ((k, v if isinstance(v, str) else v[0]) for k, v in (*blocks.THINGS.items(), *blocks.CAST.items()))} | {"build": "물건"}
    rows = {**(sheet.get("cast") or {}), **(sheet.get("things") or {}), **{str(row.get("id")): row for group in ("cast", "things") for row in (scene or {}).get(group) or []}}
    known = {key: kinds[row["kind"]] for key, row in rows.items() if isinstance(row, dict) and row.get("kind") in kinds}
    return {**kinds, **_WORDS, **known, **{str(key): str(name) for key, name in (sheet.get("names") or {}).items()}}


def _korean(text: str, known: dict[str, str]) -> str:
    """영어 이름을 우리말로, 뒤에 붙은 토씨도 맞춘다: 'gran'이(가) → 할머니가."""
    def swap(found):
        name, josa = known.get(found["id"], "물건" if found["q"] else None), found["josa"] or ""  # 따옴표로 묶은 것은 프로그램의 알림이 부르는 이름이다
        if name is None:
            return found[0]
        code = ord(name[-1]) - 0xAC00
        if josa and 0 <= code < 11172:
            closed, first = code % 28 != 0, josa[0]
            if josa in ("으로", "로"):
                josa = "으로" if closed and code % 28 != 8 else "로"
            else:
                josa = _JOSA[first][0 if closed else 1]
        return name + josa
    return re.sub(r"(?P<q>')?(?<![A-Za-z0-9_])(?P<id>[a-z][a-z0-9_]*)(?![A-Za-z0-9_])(?(q)')"
                  r"(?P<josa>이\(가\)|가\(이\)|은\(는\)|는\(은\)|을\(를\)|를\(을\)|과\(와\)|와\(과\)|(?:으로|이|가|은|는|을|를|과|와|로)(?=[\s,.!?]|$))?", swap, text)


def refused(problems: str) -> str:
    """등장인물표가 거절된 까닭(한 줄에 하나, "things ladder: things[0]: …")을 화면에 보일 짧은 한마디로. 형식 이야기뿐이면 무엇이 맞지 않았는지만 말한다(#214)."""
    lines = [one for one in str(problems or "").splitlines() if one.strip()]
    for one in lines:
        for said in _sentences(re.sub(r"\([^)]*\)", "", one.rsplit(": ", 1)[-1])):
            if len(said) <= SHORT_MAX and not _FORMAT.search(said):
                return said
    return next((f"{what} 맞지 않았어요" for one in lines for group, what in _REFUSED.items() if one.startswith(group)), "")


def line(fixes: list[dict], end: str = "") -> str:
    """저장하는 한 줄: 고친 차례마다 '까닭 → 방법'. 걸린 것이 없었으면 빈 값."""
    told = [f"{', '.join(fix['why'][:2])}{' → ' + fix['how'] if fix.get('how') else ''}".rstrip(".") for fix in fixes]
    return ". ".join([HEAD + " / ".join(told), *([ENDS[end]] if end in ENDS else [])]) if told else ""


def _parse(text: str) -> tuple[list[list[str]], str]:
    """예전 한 줄 → (차례마다의 까닭들, 끝말)."""
    text = str(text or "").strip().removeprefix(HEAD.strip()).strip()
    end = next((key for key, said in ENDS.items() if text.endswith(said)), "")
    if end:
        text = text.removesuffix(ENDS[end]).rstrip(" .")
    rounds = []
    for part in text.split(" / ") if text else []:
        why, arrow, _ = part.partition(" → ")
        if arrow or not rounds or re.search(r"(?<!세)요\.?$", why):  # 화살표 없는 토막은 방법에 든 " / "의 뒤쪽일 수 있다. 까닭은 "…요"로 끝난다
            rounds.append(re.split(r"(?<=[요다.]),\s+", why))
    return rounds, end


def _sentences(text: str) -> list[str]:
    return [one for part in re.split(r"(?<=[.!?])\s+", " ".join(str(text or "").split())) if (one := part.strip().rstrip("."))]


def _findings(rounds: list[list[str]], known: dict[str, str]) -> list[list[list[str]]]:
    """차례마다 지적들, 지적마다 문장들. 영어 이름은 우리말로 바꾸고, 그래도 형식의 말이 든 문장은 뺀다."""
    kept = [[[one for one in _sentences(_korean(str(why), known)) if not _FORMAT.search(one)] for why in whys] for whys in rounds]
    return [[found for found in whys if found] for whys in kept]


def view(text: str, fixes: list[dict] | None = None, end: str = "", known: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """(짧은 한 줄, 펼치면 보일 것들). text는 저장한 한 줄, fixes·end는 나눠 적어 둔 것(새 편). 펼칠 것이 한 줄에 다 있으면 목록은 빈다.
    known은 names()가 준 이름표."""
    if fixes:
        rounds = [[why for why in fix.get("why") or [] if not str(fix.get("how") or "").startswith(str(why))] for fix in fixes]  # 까닭이 없으면 방법을 까닭 자리에 적는다(doll_look.look)
    else:
        rounds, end = _parse(text)
    if not rounds:
        return "", []
    found, seen, items = _findings(rounds, names({}) if known is None else known), set(), []
    for sentences in (one for whys in found for one in whys):
        fresh = [one for one in sentences if one not in seen]
        seen.update(fresh)
        if fresh:
            items.append(". ".join(fresh))
    short = f"그림을 보고 {len(rounds)}번 고쳐 봤어요"
    last = next((whys[0][0] for whys in reversed(found) if whys), "")
    cut = last if len(last) <= SHORT_MAX else last[:SHORT_MAX - 1].rstrip() + "…"
    more = [*items, *([ENDS[end]] if end in ENDS else [])]
    if last:
        short += f": {cut}" + (f" 외 {len(items) - 1}가지" if len(items) > 1 else "")
    return short, [] if more == [cut] else more
