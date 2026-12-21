"""숏폼 글 작업 자리(주제 후보·조사·대본·검증, docs/tasks/shortform-design.md 6절). 지시문과 실제 호출은 이슈 #2.

1단계 글 작업은 회사 구독(Codex·Claude Code)으로 한다(12-21 사용자 결정). 지금은 AI_PROVIDER=fake만 답을 만들고,
다른 제공자는 AIError("아직 준비 중")를 낸다(워커가 바로 앞 사람 단계로 돌려 까닭을 보여 준다).

함수 꼴(이슈 #2가 채운다. 이름·인자를 바꾸면 app/shortform/jobs.py도 같이):
- suggest_topics(seed, avoid) → 후보 [{title, angle, summary, facts}] (limits.CANDIDATES개)
- research(topic, title, angle) → {"sources": [{id, url, title, org, kind, read_at, opened}],
  "claims": [{id, text, kind(CLAIM_KINDS), value, unit, source_ids, quotes, color, confirmed}]}
- write_script(topic, title, research, scenes_target, scenes_max) → 장면 [{n, text, claim_ids, visual: {kind, prompt}, seconds}]
  visual.kind는 upload_video(사용자가 올릴 영상 조각, 1단계 중심) | upload | card | gen_image.
  visual.prompt는 사용자가 Flow·Gemini 앱에 붙여 넣을 장면 지시문이다. 그림 제공자가 꺼져 있으면 gen_image를 쓰지 않는다.
- check(research, scenes) → research(claims[].color = green | yellow | red, 설계 6-2)
"""

from app.ai.base import AIError
from app.config import get_settings

NOT_READY = "숏폼 {what}은(는) 아직 준비 중이에요(이슈 #2). 지금은 AI_PROVIDER=fake에서만 시험할 수 있어요."
# 주제는 분야를 정하지 않는다(12-21 사용자 결정). 제목 유형·사실 종류는 분야와 상관없는 일반 값이고, 특정 분야 전용 규칙
# (예: 설계 6-3의 건축 규칙)은 넣지 않는다. 채널의 일관성은 형식(말투·첫마디·맺음말·자막·목소리)에서 낸다(이슈 #2·#5)
ANGLES = ("myth", "fact", "why", "how")  # 오해 뒤집기 · 뜻밖의 사실 · ~한 이유 · 방법(설계 3-3)
CLAIM_KINDS = ("number", "year", "name", "definition", "principle", "other")  # 숫자·연도·이름·정의·원리·그 밖


def _need_fake(what: str) -> None:
    if get_settings().ai_provider != "fake":
        raise AIError(NOT_READY.format(what=what))


def suggest_topics(seed: str, avoid: list[str] | None = None, count: int = 5) -> list[dict]:
    _need_fake("주제 후보")
    base = seed.strip() or "떠오른 주제"
    return [
        {"title": f"{base}의 비밀 {i}", "angle": ANGLES[i % len(ANGLES)], "summary": f"{base}에 대한 가짜 줄거리 {i}",
         "facts": [f"확인할 사실 {i}"]}
        for i in range(1, count + 1)
    ]


def research(topic: str, title: str, angle: str) -> dict:
    _need_fake("조사")
    return {
        "sources": [
            {"id": "s1", "url": "https://example.org/a", "title": "가짜 출처 A", "org": "공공", "kind": "public",
             "read_at": "", "opened": True},
            {"id": "s2", "url": "https://example.com/b", "title": "가짜 출처 B", "org": "백과", "kind": "encyclopedia",
             "read_at": "", "opened": True},
        ],
        "claims": [
            {"id": "c1", "text": f"{topic}은(는) 1973년에 처음 나왔다", "kind": "year", "value": "1973", "unit": "년",
             "source_ids": ["s1", "s2"], "quotes": ["1973년"], "color": "", "confirmed": False},
        ],
    }


def write_script(topic: str, title: str, research_data: dict, scenes_target: int, scenes_max: int) -> list[dict]:
    _need_fake("대본")
    count = min(max(6, scenes_target // 2), scenes_max)
    return [
        {"n": n, "text": f"{title} 장면 {n}", "claim_ids": ["c1"] if n == 2 else [],
         "visual": {"kind": "card", "prompt": f"{topic} 설명 그림 {n}, 글자 없음"}, "seconds": 4.0}
        for n in range(1, count + 1)
    ]


def check(research_data: dict, scenes: list[dict]) -> dict:
    _need_fake("검증")
    claims = [{**claim, "color": "green"} for claim in research_data.get("claims", [])]
    return {**research_data, "claims": claims}
