"""사실 목록 파일로 숏폼 대본만 뽑아 본다(이슈 #142). DB·워커를 쓰지 않고 Claude만 부른다(대본 1~2번에 검토, 걸리면 다시 쓰기까지.
--check면 1~2번 더). --review는 대본을 쓰지 않고 이미 있는 대본에 검토만 돌린다(1~2번, #291).

    python -m app.shortform.try_script facts.json --topic "주유기는 어떻게 알아서 멈출까"
    python -m app.shortform.try_script facts.txt --topic "..." --hook "직접 정한 첫마디" --check
    python -m app.shortform.try_script facts.json --topic "..." --review script.txt
    python -m app.shortform.try_script saved.json --review          # 대본까지 든 파일(편 하나의 API 응답이나 --json으로 뽑은 것)

사실 파일:
- .json: 앱의 research 그대로({"claims": [{id, text, kind, value, unit, basis}]}, topic·title·angle이 있으면 같이 읽음), 또는 문장 목록.
- 그 밖: 한 줄에 사실 하나. 줄 앞에 *를 붙이면 '써먹을 사실'(보는 사람에게 달라지는 것). "c1: …"처럼 번호를 적어도 되고, 없으면 차례대로 붙인다. 빈 줄과 #으로 시작하는 줄은 건너뛴다.
대본 파일(--review): 한 줄에 장면 하나(줄 앞의 번호는 떼고 읽음), 또는 scenes가 든 .json. 파일을 안 적으면 사실 파일의 scenes를 본다.
"-"를 주면 표준 입력에서 읽는다(컨테이너에 파일을 넣지 않아도 되게).
"""

import argparse
import json
import re
import sys
from pathlib import Path

from app.ai import shortform as writer
from app.ai import story as stories
from app.ai import story_review as reviews
from app.ai.base import AIError
from app.clips.scenes import plain_text
from app.shortform import limits

_NUMBERED = re.compile(r"^(c\d+)\s*[:.)\]]?\s+(.+)$")


def read_facts(raw: str) -> dict:
    """파일 글 → {"claims": [...], topic?, title?, angle?}. 사실이 없으면 ValueError."""
    try:
        data = json.loads(raw)
    except ValueError:
        data = [line.strip() for line in raw.splitlines() if line.strip() and not line.strip().startswith("#")]
    if isinstance(data, dict):
        data = {**(data["research"] if isinstance(data.get("research"), dict) else {}), **data}
    else:
        data = {"claims": data}
    claims = []
    for n, item in enumerate(data.get("claims") if isinstance(data.get("claims"), list) else [], start=1):
        if isinstance(item, str):
            useful, item = item.startswith("*"), item.lstrip("* ")
            found = _NUMBERED.match(item)
            item = {"id": found.group(1), "text": found.group(2)} if found else {"text": item}
            item["useful"] = useful
        if isinstance(item, dict) and str(item.get("text") or "").strip():
            claims.append({**item, "id": str(item.get("id") or f"c{n}")})
    if not claims:
        raise ValueError("사실이 하나도 없어요")
    if len({claim["id"] for claim in claims}) != len(claims):
        raise ValueError("사실 번호가 겹쳐요")
    return {**data, "claims": claims}


_LINE_NUMBER = re.compile(r"^\d{1,2}(?:[.)]\s*|\s+)(?=\S)")


def read_scenes(raw: str) -> list[dict]:
    """대본 파일 글 → 장면들. 장면이 없으면 ValueError."""
    try:
        data = json.loads(raw)
    except ValueError:
        data = [_LINE_NUMBER.sub("", line.strip()) for line in raw.splitlines() if line.strip() and not line.strip().startswith("#")]
    if isinstance(data, dict):
        data = data.get("scenes")
    rows = [{"text": item} if isinstance(item, str) else item for item in data if isinstance(item, (str, dict))] if isinstance(data, list) else []
    scenes = [{**row, "seconds": row.get("seconds") or writer.scene_seconds(str(row["text"]))} for row in rows if str(row.get("text") or "").strip()]
    if not scenes:
        raise ValueError("대본에 장면이 하나도 없어요")
    return scenes


def review(topic: str, title: str, facts: dict, scenes: list[dict], wish: str, ask) -> str | None:
    """대본에 검토만 돌린 결과(줄마다 적어 낸 것과 지적). 검토하지 못했으면 None."""
    given: list[str] = []

    def heard(prompt: str) -> str:
        given.append(ask(prompt))
        return given[-1]

    items = writer.review_story(topic, title, facts, scenes, wish, heard)
    if items is None:
        return None
    try:
        data = writer.parse_json(given[-1])
    except writer.ShapeError:  # 다시 물은 답을 못 읽어 첫 답의 지적을 썼다
        data = {}
    rows, about = reviews.read_lines(data, len(scenes)), reviews.read_about(data, len(scenes))
    lines = [f"[주인공] {stories.line(data.get('lead')) or '-'}", "[줄마다: 무엇 이야기인가 ← 앞 줄에서 받은 것]"]
    for n, scene in enumerate(scenes, start=1):
        lines.append(f"{n:>2} {plain_text(str(scene['text']))}")
        lines += [f"     {about.get(n) or '-'} ← {rows[n] or '없음'}"] if n in rows else []
    lines += ["", f"[지적] 무게 {reviews.weight(items)}{' · 뼈대부터 다시 쓸 대본' if items and reviews.plan(items, [])[1] is None else ''}"]
    return "\n".join([*lines, *([f"- {item['text']}" for item in items] or ["- 없음"])])


def report(scenes: list[dict], story: dict, claims: list[dict]) -> str:
    texts = {claim["id"]: claim["text"] for claim in claims}
    lines = ["[첫마디 후보]", *(f"{'*' if stories.same(hook, story['hook']) else ' '} [{stories.form_of(story, hook) or '-'}] {hook}" for hook in story["hooks"] or [story["hook"]])]
    lines += [f"[고른 꼴] {stories.form_of(story, story['hook']) or ('사용자가 정함' if story['chosen'] else '-')}", ""]
    lines += [f"{name}: {story[key] or '-'}" for name, key in (("제목의 질문", "title_question"), ("주인공", "lead"), ("답", "answer"), ("빗나간 짐작", "expect"), ("맺음", "ending"))]
    lines += [f"줄기 {n}: {step}" for n, step in enumerate(story["steps"], start=1)]
    lines += ["", "[대본]"]
    for scene in scenes:
        ids = ",".join(scene["claim_ids"])
        lines.append(f"{scene['n']:>2} [{scene.get('part') or '?'}] {plain_text(scene['text'])}" + (f"  ({ids})" if ids else "")
                     + ("  [속 그림]" if writer.reveal_of(scene) else ""))
        lines.append(f"     화면: {scene['visual'].get('change') or '-'}")
    chars = sum(len("".join(plain_text(scene["text"]).split())) for scene in scenes)
    lines += ["", f"장면 {len(scenes)}개 · 공백 빼고 {chars}자 · 약 {sum(scene['seconds'] for scene in scenes):.0f}초", "", "[버린 사실]"]
    lines += [f"- {item['id']} {texts.get(item['id'], '')} — {item['why']}" for item in story["drop"]] or ["- 없음"]
    lines += ["", f"[좁힌 제목 제안] {story['new_title']}"] if story.get("new_title") else []
    lines += ["", "[경고]", *([f"- {warning}" for warning in story["warnings"]] or ["- 없음"])]
    return "\n".join(lines)


def main(argv: list[str] | None = None, ask=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.shortform.try_script", description="사실 목록으로 숏폼 대본만 뽑아 봅니다.")
    parser.add_argument("facts", help="사실 목록 파일(.json 또는 한 줄에 하나). -는 표준 입력")
    parser.add_argument("--topic", default="", help="주제(파일에 topic이 있으면 생략)")
    parser.add_argument("--title", default="")
    parser.add_argument("--angle", default="", choices=["", *writer.ANGLES])
    parser.add_argument("--hook", default="", help="이 첫마디로 쓰기(화면에서 첫마디를 고른 것과 같다)")
    parser.add_argument("--wish", default="", help="꼭 넣을 이야기(화면의 칸과 같다)")
    parser.add_argument("--check", action="store_true", help="사실 확인(check)도 부른다")
    parser.add_argument("--review", nargs="?", const="", default=None, metavar="대본", help="대본은 쓰지 않고 이 대본에 검토만 돌린다")
    parser.add_argument("--prompt", action="store_true", help="지시문만 찍고 Claude는 부르지 않는다")
    parser.add_argument("--json", action="store_true", help="장면·이야기를 JSON으로")
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.read() if args.facts == "-" else Path(args.facts).read_text(encoding="utf-8-sig")
        facts = read_facts(raw)
    except (OSError, ValueError) as exc:
        print(f"사실 파일을 읽지 못했어요: {exc}", file=sys.stderr)
        return 2
    try:
        written = None if args.review is None else read_scenes(Path(args.review).read_text(encoding="utf-8-sig") if args.review else raw)
    except (OSError, ValueError) as exc:
        print(f"대본 파일을 읽지 못했어요: {exc}", file=sys.stderr)
        return 2
    topic = args.topic or str(facts.get("topic") or "")
    if not topic:
        print("주제가 없어요. --topic으로 적어 주세요", file=sys.stderr)
        return 2
    if len(stories.clean_hook(args.hook)) > stories.HOOK_MAX:
        print(f"첫마디는 {stories.HOOK_MAX}자까지예요", file=sys.stderr)
        return 2
    title, angle = args.title or str(facts.get("title") or "") or topic, args.angle or str(facts.get("angle") or "")
    options = {key: value for key, value in ((stories.HOOK_KEY, args.hook), (stories.WISH_KEY, args.wish)) if value}
    if written is not None and args.prompt:
        print(reviews.build_prompt(topic, title, writer.fact_lines(facts), written, args.wish))
        return 0
    if args.prompt:
        print(writer.build_script_prompt(topic, title, angle, facts, limits.SCENES_TARGET, limits.SCENES_MAX, options, True,
                                         target_seconds=limits.TARGET_SECONDS))
        return 0
    ask = ask or writer._claude  # AI_PROVIDER=fake여도 실제로 부른다(그러려고 만든 명령이다)
    if written is not None:
        found = review(topic, title, facts, written, args.wish, ask)
        print(found or "검토를 받지 못했어요", file=sys.stdout if found else sys.stderr)
        return 0 if found else 1
    try:
        scenes, story = writer.write_story(topic, title, facts, limits.SCENES_TARGET, limits.SCENES_MAX, options=options,
                                           image_on=True, angle=angle, target_seconds=limits.TARGET_SECONDS, ask=ask)
        verdict = writer.check(facts, scenes, ask=ask) if args.check else None
    except AIError as exc:
        print(f"대본을 받지 못했어요: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"story": story, "scenes": scenes, "check": verdict}, ensure_ascii=False, indent=1))
        return 0
    print(report(scenes, story, facts["claims"]))
    if verdict is not None:
        print("\n[사실 확인이 짚은 장면]")
        print("\n".join(f"- 장면 {item['n']}: {item['problem']}" for item in verdict["scenes"]) or "- 없음")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
