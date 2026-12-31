"""숏폼 장면별 샷 계획(이슈 #105): 장면마다 shot·setting을 정해 장소·크기·시점을 바꾸고, 통일감은 색감으로만 지킨다.

대본 단계(app/ai/shortform.py)의 계획 검사·고치기·지시문과, 그림 지시문(app/shortform/providers.build_image_prompt)을 본다.
실제 Claude·Codex는 부르지 않는다(워커가 shot을 넘기는 흐름은 test_shortform_codex_image.py).
"""

import json
import random

import pytest

from app.ai import shortform as writer
from app.shortform import providers


REVIEW_PASS = json.dumps({"answers_title": True, "answer_scenes": [2], "problems": [],
                          "lines": [{"n": n, "link": "앞 줄의 말", "need": True} for n in range(2, 17)]})  # 대본 검토(#159)에 걸리지 않음


def _visuals(*plan):
    return [{"shot": shot, "setting": setting} for shot, setting in plan]


GOOD = _visuals(("macro", "inside one wavy noodle strand"), ("process", "a noodle factory line"),
                ("aerial", "a large food factory complex"), ("archive", "a 1960s street food stall"),
                ("scale", "a noodle block next to a smartphone"))


# ---------- 계획 검사 ----------

def test_good_plan_has_no_problems():
    assert writer.shot_problems(GOOD) == []


def test_neighbors_with_same_shot_or_setting_are_problems():
    same_shot = _visuals(("macro", "a"), ("wide", "b"), ("wide", "c"), ("aerial", "d"), ("scale", "e"))
    assert any("같은 shot(wide)" in p for p in writer.shot_problems(same_shot))
    same_place = _visuals(("macro", "A home kitchen"), ("wide", "a  home KITCHEN"), ("aerial", "c"), ("scale", "d"))
    assert any("같은 setting" in p for p in writer.shot_problems(same_place))  # 대소문자·띄어쓰기는 같은 곳으로 본다


def test_too_few_kinds_bad_opener_and_missing_fields():
    few = _visuals(("macro", "a"), ("wide", "b"), ("macro", "c"), ("wide", "d"), ("macro", "e"))
    assert any("2가지(최소 4가지)" in p for p in writer.shot_problems(few))
    opener = _visuals(("process", "a"), ("macro", "b"), ("aerial", "c"), ("cutaway", "d"))
    assert any("첫 그림 장면" in p for p in writer.shot_problems(opener))
    missing = _visuals(("aerial", "a"), ("closeup", "b"), ("", ""), ("scale", "d"))
    problems = writer.shot_problems(missing)
    assert "장면 2의 shot이 없거나 모르는 값" in problems and "장면 3의 setting이 비었음" in problems
    # 장면이 4개보다 적으면 장면 수만큼만 요구한다
    assert writer.shot_problems(_visuals(("aerial", "a"), ("macro", "b"), ("wide", "c"))) == []


def test_wide_scenes_and_close_runs():
    """이슈 #142: 넓은 장면 두 개 이상, 넓은 것끼리 이웃하지 않고, 가까운 장면은 네 번까지."""
    def problems(*shots):
        return [p for p in writer.shot_problems(_visuals(*((s, f"s{i}") for i, s in enumerate(shots)))) if "넓은" in p or "가까운" in p]
    assert problems("aerial", "macro", "cutaway", "process", "macro", "wide", "front", "macro", "cutaway", "aerial") == []
    close = problems("macro", "cutaway", "macro", "front", "macro", "process", "archive", "macro")
    assert any("넓은 장면(aerial·wide·scale)이 0개(2개 이상)" in p for p in close) and any("장면 1~5에 가까운 장면이 5번" in p for p in close)
    assert any("장면 1과 2이 둘 다 넓은" in p for p in problems("aerial", "wide", "macro", "cutaway"))
    assert "넓은 장면 바로 다음은 가까운 장면" in writer.build_script_prompt("a", "b", "why", {}, 13, 16)
    assert "넓은 장면 바로 다음은 가까운 장면" in writer.build_shot_plan_prompt("a", "b", [])


# ---------- 계획 고치기 ----------

def test_long_close_run_is_broken_without_an_aerial_in_the_middle():
    """넓은 장면을 권한 자리(처음·정리·끝)에 둔 대본: 원리 한가운데는 하늘 그림이 아니라 process로 끊는다."""
    visuals = _visuals(*((s, f"s{i}") for i, s in enumerate(("aerial", "macro", "cutaway", "macro", "diagram", "macro", "cutaway", "wide",
                                                           "macro", "cutaway", "macro", "aerial"))))
    assert any("장면 2~7에" in p for p in writer.shot_problems(visuals))
    writer.plan_shots(visuals)
    changed = [v["shot"] for v in visuals if v.get("shot_auto")]
    assert changed == ["process"] and writer.shot_problems(visuals) == []


def _rule_problems(visuals):
    return [p for p in writer.shot_problems(visuals) if "setting" not in p]  # 고치기는 shot만 바꾼다


def test_plan_shots_keeps_a_good_plan():
    visuals = [dict(v) for v in GOOD]
    writer.plan_shots(visuals)
    assert [v["shot"] for v in visuals] == [v["shot"] for v in GOOD]


def test_plan_shots_always_meets_the_rules():
    rng = random.Random(105)
    choices = list(writer.SHOT_KINDS) + ["", "closeup"]
    for count in range(1, 17):
        for _ in range(30):
            visuals = [{"shot": rng.choice(choices), "setting": f"s{i}"} for i in range(count)]
            writer.plan_shots(visuals)
            assert _rule_problems(visuals) == [], visuals


def test_plan_shots_fills_empty_plan_without_archive_or_diagram():
    visuals = [{"shot": "", "setting": f"s{i}"} for i in range(8)]
    writer.plan_shots(visuals)
    shots = [v["shot"] for v in visuals]
    assert shots[0] in writer.SHOT_OPENERS and _rule_problems(visuals) == []
    assert "archive" not in shots and "diagram" not in shots  # 장면 글에 기대는 종류는 억지로 넣지 않는다


# ---------- 대본 맞추기·다시 묻기 ----------

def _answer(plan, texts=None):
    texts = texts or [f"장면 {i} 이야기예요." for i in range(1, len(plan) + 1)]
    return {"visual_style": "Real photo.", "visual_context": "Korean instant ramyeon packet.",
            "scenes": [{"text": t, "claim_ids": [], "names": [],
                        "visual": {"kind": "gen_image", "shot": shot, "setting": setting, "action": f"move {i}"}}
                       for i, (t, (shot, setting)) in enumerate(zip(texts, plan), start=1)]}


PLAN = [("macro", "inside one wavy noodle strand"), ("process", "a noodle factory line"),
        ("aerial", "a large food factory complex"), ("cutaway", "a noodle block cut in half")]
BAD = [("wide", "a home kitchen"), ("wide", "a home kitchen"), ("wide", "a home kitchen"), ("wide", "a home kitchen")]


def test_fit_keeps_plan_and_puts_shot_first_in_prompt():
    scenes = writer.fit_scenes(_answer(PLAN), set(), 16, image_on=True, strict_shots=True)
    assert [s["visual"]["shot"] for s in scenes] == [shot for shot, _ in PLAN]
    first = scenes[0]["visual"]
    assert first["setting"] == "inside one wavy noodle strand"
    assert first["prompt"].startswith(f"Shot: {writer.SHOT_PHRASES['macro']} Setting: inside one wavy noodle strand")
    assert first["prompt"].index("Setting:") < first["prompt"].index("Real photo.") < first["prompt"].index("move 1")


def test_fit_strict_refuses_bad_plan_and_lenient_repairs_it():
    with pytest.raises(writer.ShapeError, match="샷 계획"):
        writer.fit_scenes(_answer(BAD), set(), 16, image_on=True, strict_shots=True)
    scenes = writer.fit_scenes(_answer(BAD), set(), 16, image_on=True)
    assert _rule_problems([s["visual"] for s in scenes]) == []


def test_fit_repairs_opening_scene_copy():
    """첫마디 장면은 첫 장면 화면을 복사해 넣는다: 이웃이 같은 샷이 되지 않게 고친다."""
    scenes = writer.fit_scenes(_answer(PLAN), set(), 16, {"opening": "오늘의 왜!"}, image_on=True, strict_shots=True)
    assert scenes[0]["text"] == "오늘의 왜!" and _rule_problems([s["visual"] for s in scenes]) == []


def test_write_script_asks_again_for_bad_plan_then_repairs():
    prompts = []

    def ask(answers):
        def inner(prompt):
            if "까다로운 편집자" in prompt:
                return REVIEW_PASS
            prompts.append(prompt)
            return json.dumps(answers.pop(0), ensure_ascii=False)
        return inner

    scenes = writer.write_script("라면", "라면", {"claims": []}, 14, 16, image_on=True, ask=ask([_answer(BAD), _answer(PLAN)]))
    assert len(prompts) == 2 and "[다시 요청]" in prompts[1] and "샷 계획" in prompts[1]
    assert [s["visual"]["shot"] for s in scenes] == [shot for shot, _ in PLAN]
    prompts.clear()
    # 다시 물은 답도 어기면 대본을 버리지 않고 고쳐 맞춘다
    scenes = writer.write_script("라면", "라면", {"claims": []}, 14, 16, image_on=True, ask=ask([_answer(BAD), _answer(BAD)]))
    assert len(prompts) == 2 and _rule_problems([s["visual"] for s in scenes]) == []


def test_fake_script_follows_the_rules():
    data = json.loads(writer.fake_script("라면", {"claims": []}))
    assert writer.shot_problems([s["visual"] for s in data["scenes"]]) == []


def test_old_scenes_without_shot_keep_old_prompt():
    assert writer.video_prompt("Style.", "move", "ctx") == f"Style. Real-world context: ctx move {writer.VIDEO_TAIL}"
    assert writer.shot_lead("closeup", "") == "" and writer.shot_lead("", "a road") == "Setting: a road"


# ---------- 대본 지시문 ----------

def test_script_prompt_asks_shot_plan():
    prompt = writer.build_script_prompt("라면", "라면은 왜 꼬불꼬불할까", "why", {"claims": []}, 14, 16, image_on=True)
    for name in writer.SHOT_KINDS:
        assert f"{name}(" in prompt
    assert "visual.shot" in prompt and "visual.setting" in prompt
    assert "이웃한 두 장면은 같은 shot을 쓰지 않습니다" in prompt and "이웃한 두 장면은 같은 setting을 쓰지 않습니다" in prompt
    assert f"{writer.SHOT_MIN_KINDS}종류 이상" in prompt and "aerial·macro·cutaway·wide 중 하나" in prompt
    assert "억지로 끼우지 않습니다" in prompt
    assert '"shot": "aerial", "setting": "..."' in prompt
    # 한 편 공통 맥락에는 장소·소품을 적지 않는다(같은 부엌·같은 냄비가 매 장면에 나오던 까닭)
    context_rule = prompt.split("- visual_context:")[1].split("[답 형식]")[0]
    assert "kitchen" not in context_rule and "aluminum pot" not in context_rule and "convenience store" not in context_rule
    assert "장소·배경·곁들이는 소품" in context_rule


# ---------- 그림 지시문 ----------

def test_image_prompt_puts_shot_and_setting_first():
    prompt = providers.build_image_prompt("A noodle block on a conveyor", "Real photo.", shot="process",
                                          setting="a noodle factory line")
    lines = prompt.splitlines()
    assert lines[0] == f"Shot: {writer.SHOT_PHRASES['process']} Setting: a noodle factory line"
    assert lines[1].startswith("Use your built-in image generation tool")
    assert "Scene: A noodle block on a conveyor" in prompt


def test_image_prompt_does_not_repeat_the_shot_lead():
    lead = writer.shot_lead("macro", "inside one noodle strand")
    prompt = providers.build_image_prompt(f"{lead} Real photo. move", "", shot="macro", setting="inside one noodle strand")
    assert prompt.count("Shot: ") == 1 and "Scene: Real photo. move" in prompt


def test_reference_is_color_only_and_korea_rule_is_per_scene():
    prompt = providers.build_image_prompt("scene", "", with_reference=True, shot="aerial", setting="a city")
    assert providers.REFERENCE_RULE in prompt and "same style, same colors" not in prompt
    assert "Match ONLY its color palette, lighting, texture and photographic tone" in providers.REFERENCE_RULE
    assert "Do NOT copy its objects, props, background, place, composition or camera angle" in providers.REFERENCE_RULE
    rule = providers.KOREA_SCENE_RULE
    assert rule in prompt and providers.KOREA_RULE not in prompt
    assert rule.startswith("Context: this video is for a Korean audience. Only when this scene itself")
    assert "Korean convenience stores" not in rule and "Korean homes" not in rule
    assert "follow that instead" in rule and "logos" in rule
    # 보안 문구는 그대로
    assert "Do not run any commands." in prompt and "Do not browse the web." in prompt
    assert "features.shell_tool=false" in providers.IMAGE_CONFIG


def test_default_styles_do_not_fix_a_viewpoint():
    """화풍은 색감·빛·톤만(시점은 장면 shot이 정한다). 예전 기본 화풍의 "wide/aerial establishing shot"이 모든 장면을 같은 시점으로 묶었다."""
    for style in (providers.DEFAULT_STYLE, writer.DEFAULT_VISUAL_STYLE):
        lowered = style.lower()
        assert "aerial" not in lowered and "establishing" not in lowered and "depth of field" not in lowered
    prompt = writer.build_script_prompt("라면", "라면", "why", {"claims": []}, 14, 16)
    assert "구도·시점·장소는 넣지 않습니다" in prompt



# ---------- PR #107 검토 반영 ----------

def test_shots_only_first_answer_is_kept_when_retry_fails_on_length():
    """검토 1: 첫 답이 샷 규칙만 어겨 다시 물었는데 두 번째 답이 길이로 실패하면, 첫 답을 샷만 고쳐 쓴다(대본 단계 성공)."""
    too_long = _answer([("macro", f"s{i}") for i in range(30)], [f"말{i}이죠." for i in range(30)])
    for second in (too_long, "형식이 아닌 답"):
        prompts = []
        answers = [json.dumps(_answer(BAD), ensure_ascii=False),
                   second if isinstance(second, str) else json.dumps(second, ensure_ascii=False)]

        def ask(prompt):
            if "까다로운 편집자" in prompt:
                return REVIEW_PASS
            prompts.append(prompt)
            return answers.pop(0)

        scenes = writer.write_script("라면", "라면", {"claims": []}, 14, 16, image_on=True, ask=ask)
        assert len(prompts) == 2 and "샷 계획" in prompts[1]
        assert [s["text"] for s in scenes] == [f"장면 {i} 이야기예요." for i in range(1, 5)]  # 첫 답 그대로
        assert _rule_problems([s["visual"] for s in scenes]) == []


def test_first_answer_with_length_problem_is_not_used_as_fallback():
    """첫 답이 길이로 실패했다면(샷 문제가 아니면) 두 번째도 실패할 때 예전처럼 대본 단계가 실패한다."""
    from app.ai.base import AIError

    too_long = json.dumps(_answer([("macro", f"s{i}") for i in range(30)], [f"말{i}이죠." for i in range(30)]),
                          ensure_ascii=False)
    answers = [too_long, too_long]
    with pytest.raises(AIError, match="대본이 너무 길어요"):
        writer.write_script("라면", "라면", {"claims": []}, 14, 16, image_on=True, ask=lambda prompt: answers.pop(0))


def test_card_scenes_join_the_plan():
    """이슈 #114: 글자 카드도 Codex 그림 위에 숫자를 얹으므로 shot·setting을 받고 이웃 규칙도 같이 본다
    (#107 검토 2에서는 카드에 그림이 없어 뺐었다)."""
    visuals = [{"kind": "gen_image", "shot": "aerial", "setting": "a city"},
               {"kind": "card", "shot": "archive", "setting": "an old record shop shelf"},
               {"kind": "gen_image", "shot": "macro", "setting": "a brick"},
               {"kind": "card", "shot": "", "setting": ""},
               {"kind": "upload_video", "shot": "process", "setting": "a kiln"},
               {"kind": "gen_image", "shot": "scale", "setting": "a brick in a hand"}]
    problems = writer.shot_problems(visuals)
    assert any("장면 4의 shot" in p for p in problems) and any("장면 4의 setting" in p for p in problems)
    neighbors = [dict(v) for v in visuals]
    neighbors[1]["shot"] = "aerial"  # 카드와 그림 장면도 이웃이다
    assert any("장면 1과 2이 같은 shot(aerial)" in p for p in writer.shot_problems(neighbors))
    writer.plan_shots(neighbors)
    assert neighbors[1]["shot"] in writer.SHOT_PHRASES and neighbors[1]["shot"] != "aerial"
    assert neighbors[3]["shot"] in writer.SHOT_PHRASES  # 빠진 카드 샷도 채운다
    assert _rule_problems(neighbors) == []
    # 카드 장면도 샷 계획이 지시문 앞에 들어간다(배경 그림 지시문)
    data = _answer(PLAN)
    data["scenes"][2]["visual"]["kind"] = "card"
    scenes = writer.fit_scenes(data, set(), 16, image_on=True, strict_shots=True)
    card = scenes[2]["visual"]
    assert card["kind"] == "card" and card["shot"] == "aerial" and card["prompt"].startswith("Shot: ")


def test_changed_shot_says_the_shot_wins():
    """검토 3: plan_shots가 shot을 바꾼 장면은 지시문에 샷이 우선이라고 적고, 그림 지시문에는 언제나 샷 우선 줄이 있다."""
    scenes = writer.fit_scenes(_answer(BAD), set(), 16, image_on=True)
    changed = [s for s in scenes if s["visual"].get("shot_auto")]
    kept = [s for s in scenes if not s["visual"].get("shot_auto")]
    assert changed and kept
    for scene in changed:
        visual = scene["visual"]
        assert visual["prompt"].startswith(writer.shot_lead(visual["shot"], visual["setting"]) + " " + writer.SHOT_OVERRIDE)
    for scene in kept:
        assert writer.SHOT_OVERRIDE not in scene["visual"]["prompt"]
    visual = changed[0]["visual"]
    prompt = providers.build_image_prompt(visual["prompt"], "", shot=visual["shot"], setting=visual["setting"])
    assert providers.SHOT_RULE in prompt and writer.SHOT_OVERRIDE not in prompt and prompt.count("Shot: ") == 1


def test_old_scene_without_shot_keeps_the_old_korea_rule():
    """검토 4: 샷 계획이 없는 예전 숏폼은 예전 한국 맥락 문구(약해지지 않게), 샷 우선 줄도 없다."""
    prompt = providers.build_image_prompt("Instant noodles in a pot", "", with_reference=True)
    assert providers.KOREA_RULE in prompt and providers.KOREA_SCENE_RULE not in prompt
    assert "Korean convenience stores" in prompt and providers.SHOT_RULE not in prompt



def test_cutaway_phrase_asks_a_real_cross_section():
    """#105 [메인] 실제 견본: cutaway가 단면 대신 열린 봉지로 나왔다. 평평한 자른 면과 속 층을 분명히 요구한다."""
    phrase = writer.SHOT_PHRASES["cutaway"]
    assert "cross-section cut straight through the object" in phrase and "museum cutaway model" in phrase
    assert "the cut face is flat and clearly visible" in phrase and "opened package" in phrase
