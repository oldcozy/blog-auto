"""[그림을 보고 고친 것]을 화면에 보이는 모양으로(이슈 #191): 짧은 한 줄과, 펼치면 보일 지적들.

고칠 방법(fix)은 AI끼리 쓰는 지시라 보이지 않는다. 저장한 값은 바꾸지 않고 여기서 줄인다. 예전 편에는 "까닭 → 방법 / 까닭 → 방법. 끝"을 이은
글 한 줄(asset_meta["looked"])만 있어 그것을 다시 나눈다. 다른 모듈을 부르지 않는다(assets와 doll이 함께 쓴다)."""

import re

ENDS = {"kept": "고친 것보다 처음 것이 나아 그대로 뒀어요", "unfixed": "고쳐 쓰지 못해 처음 것을 그대로 뒀어요", "left": "고쳤지만 아직 아쉬운 데가 남았어요",
        "unseen": "고친 뒤 다시 보지 못했어요"}
HEAD = "그림을 보고 고친 것: "  # 저장하는 한 줄의 머리
SHORT_MAX = 60
# 장면 설명의 형식에서 쓰는 말. 이것이나 JSON이 든 문장은 지적이 아니라 고치는 법이다. 따옴표로 묶은 물건 이름('bowl')은 해당하지 않는다
_FORMAT = re.compile(r"[{}\[\]`]|(?<![A-Za-z'])(?:moves|sway|show|flood|camera|look|size|knee|lift|grow|turn|parts|build|acts?|cast|things|stream|grab|drop|reach|"
                     r"walk|start|end|side|pour|add|stack|knock)(?![A-Za-z'])")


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


def _findings(rounds: list[list[str]]) -> list[list[list[str]]]:
    """차례마다 지적들, 지적마다 문장들. 형식의 말이 든 문장은 뺀다."""
    kept = [[[one for one in _sentences(why) if not _FORMAT.search(one)] for why in whys] for whys in rounds]
    return [[found for found in whys if found] for whys in kept]


def view(text: str, fixes: list[dict] | None = None, end: str = "") -> tuple[str, list[str]]:
    """(짧은 한 줄, 펼치면 보일 것들). text는 저장한 한 줄, fixes·end는 나눠 적어 둔 것(새 편). 펼칠 것이 한 줄에 다 있으면 목록은 빈다."""
    if fixes:
        rounds = [[why for why in fix.get("why") or [] if not str(fix.get("how") or "").startswith(str(why))] for fix in fixes]  # 까닭이 없으면 방법을 까닭 자리에 적는다(doll_look.look)
    else:
        rounds, end = _parse(text)
    if not rounds:
        return "", []
    found, seen, items = _findings(rounds), set(), []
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
