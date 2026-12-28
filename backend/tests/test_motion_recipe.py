"""숏폼 움직임 레시피 검사기(scripts/motion/recipe.py). 앱과 노트북 프로그램이 같은 파일을 쓴다."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from motion import recipe  # noqa: E402

MARK = "MOTION-RECIPE-ORIGINAL: scripts/motion/recipe.py"
SAMPLES = SCRIPTS / "motion" / "samples"
EFFECTS = json.loads((SAMPLES / "effects.json").read_text(encoding="utf-8"))
SCENES = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in SAMPLES.glob("*.json") if p.stem != "effects"}


def bad(value):
    with pytest.raises(recipe.RecipeError) as error:
        recipe.normalize(value)
    return " / ".join(error.value.problems)


def test_backend_copy_is_byte_identical():
    """Docker 이미지에는 backend/만 들어가 앱은 복사본을 쓴다. 복사본이 있으면 원본과 한 글자도 다르지 않아야 한다."""
    original = (SCRIPTS / "motion" / "recipe.py").read_bytes()
    assert MARK.encode() in original
    copies = [p for p in (SCRIPTS.parent / "backend" / "app").rglob("*.py") if MARK.encode() in p.read_bytes()]
    different = [str(p) for p in copies if p.read_bytes().replace(b"\r\n", b"\n") != original.replace(b"\r\n", b"\n")]
    assert not different, f"scripts/motion/recipe.py를 그대로 복사해 주세요: {different}"


def test_standard_library_only():
    """백엔드에서도 쓰므로 이 파일은 다른 패키지를 부르면 안 된다(-I -S: 설치된 패키지 없이)."""
    code = f"import runpy; m=runpy.run_path({str(SCRIPTS / 'motion' / 'recipe.py')!r}); print(m['frame_count'](2, 30))"
    done = subprocess.run([sys.executable, "-I", "-S", "-c", code], capture_output=True, text=True, timeout=30)
    assert done.stdout.strip() == "60", done.stderr


def test_every_effect_has_a_sample():
    assert set(recipe.EFFECTS) <= set(EFFECTS)
    assert {"road_rain", "asphalt", "seep", "drain"} <= set(SCENES)  # 도로 편 장면 4·5·9·11과 비슷한 견본


@pytest.mark.parametrize("name", [*EFFECTS, *SCENES])
def test_samples_are_clean(name):
    sample = EFFECTS.get(name) or SCENES[name]
    clean, problems, warnings = recipe.check(sample["recipe"])
    assert not problems and not warnings
    assert recipe.normalize(clean) == clean  # 정리한 것을 다시 정리해도 같다


def test_hash_ignores_notes_and_order_but_not_values():
    one = {"version": 1, "camera": {"push": .1}, "effects": [{"type": "rain", "strength": .5}], "note": "가"}
    two = {"effects": [{"strength": .5, "type": "rain"}], "camera": {"push": .1}, "version": 1, "note": "나"}
    three = {**one, "effects": [{"type": "rain", "strength": .6}]}
    assert recipe.recipe_hash(one) == recipe.recipe_hash(two) != recipe.recipe_hash(three)


@pytest.mark.parametrize("seconds, frames", [(1.5, 45), (4.2, 126), (9, 270), (2.37, 71)])
def test_frame_count(seconds, frames):
    assert recipe.frame_count(seconds, 30) == frames


@pytest.mark.parametrize("seconds", [0, -1, 21, float("nan"), float("inf"), "네"])
def test_frame_count_rejects(seconds):
    with pytest.raises(recipe.RecipeError):
        recipe.frame_count(seconds, 30)


def test_bad_recipes_say_what_to_fix():
    assert "explode" in bad({"version": 1, "effects": [{"type": "explode"}]})
    assert bad({"version": 1, "effects": [{"type": "flow"}]})  # 자리 없음
    assert bad({"version": 1, "effects": [{"type": "move"}]})  # items 없음
    assert bad({"version": 2, "effects": []})
    assert bad("글자")
    assert bad({"version": 1, "effects": [{"type": "rain"}] * 9})


@pytest.mark.parametrize("code", [
    "#define A 1", "while(true){}", "for(int i=0;i<n;i++){}", "for(int i=0;i<257;i++){}",
    "for(int i=0;i<40;i++){for(int j=0;j<40;j++){}}", "} void x(){", "x" * 6001, "uniform float z;",
    "for(int i=0;i<8;i++){ i--; }", "// /*\nwhile(true){c.r+=.1;}\n// */\nc=c;", "/* // */ while(true){}", "c=c; /* 안 닫힘", "// a \\\nc=c;",
])
def test_custom_glsl_refuses(code):
    assert recipe.glsl_problems(code)


def test_custom_glsl_accepts_sample():
    assert not recipe.glsl_problems(EFFECTS["custom"]["recipe"]["custom"]["glsl"])


def test_fallback_and_guide():
    assert recipe.normalize(recipe.fallback())["effects"] == []
    guide = recipe.describe()
    assert all(name in guide for name in recipe.EFFECTS)


def test_huge_numbers_are_problems_not_crashes():
    assert bad({"version": 1, "camera": {"push": 10 ** 400}, "effects": []})


def test_too_many_moves_keep_the_big_ones():
    """차가 많은 도로에서 move 다섯 개를 써도 레시피를 통째로 버리지 않는다."""
    def move(size):
        return {"type": "move", "path": [[.5, .1, .1], [.5, .9, .4]], "items": [{"box": [.1, .1, .1 + size, .1 + size]}]}
    effects = [move(.05), {"type": "rain"}, move(.2), move(.3), {"type": "lift", "box": [.2, .2, .6, .5]}, move(.1)]
    clean, problems, warnings = recipe.check({"version": 1, "effects": effects})
    assert not problems and len(warnings) == 1 and "2개" in warnings[0]
    assert [e["type"] for e in clean["effects"]] == ["rain", "move", "move", "lift"]
    assert [e["items"][0]["box"][2] for e in clean["effects"] if e["type"] == "move"] == [.3, .4]
    assert recipe.check(clean) == (clean, [], [])


# ---- 속이 드러남·관 속 흐름(이슈 #141)
OLD = {"version": 1, "camera": {"push": .1}, "effects": [{"type": "rain", "strength": .5}]}
REVEAL = {"type": "reveal", "at": [.25, .45], "polygon": [[.2, .3], [.8, .3], [.8, .8]]}
STREAM = {"type": "stream", "path": [[.5, .9, .1], [.5, .3, .1]], "fill_at": [.45, .65]}


def test_raising_the_engine_keeps_old_hashes(monkeypatch):
    """엔진만 올리면 새 효과가 없는 장면은 다시 만들지 않는다. LOOK을 올리면 모두 바뀐다."""
    assert recipe.recipe_hash(EFFECTS["flow"]["recipe"]) == "1aa6ee3e20ff45e9"  # 엔진 3이 적어 둔 값
    before = recipe.recipe_hash(OLD), recipe.recipe_hash({**OLD, "effects": [STREAM]})
    monkeypatch.setattr(recipe, "ENGINE", "7")
    assert (recipe.recipe_hash(OLD), recipe.recipe_hash({**OLD, "effects": [STREAM]})) == before
    monkeypatch.setattr(recipe, "LOOK", "7")
    assert recipe.recipe_hash(OLD) != before[0] and recipe.recipe_hash({**OLD, "effects": [STREAM]}) != before[1]


def test_engine_number_covers_new_effects():
    assert set(recipe.SINCE) <= set(recipe.EFFECTS) and max(recipe.SINCE.values()) <= int(recipe.ENGINE) and int(recipe.LOOK) <= int(recipe.ENGINE)
    assert recipe.needs_engine(OLD) == 0 and recipe.needs_engine({**OLD, "effects": [REVEAL]}) == 4 and recipe.needs_engine(None) == 0


def test_only_scenes_with_moving_objects_are_drawn_again():
    """엔진 5·6은 move의 그림만 달라졌다: move가 있는 장면만 해시가 바뀌고 엔진 6을 기다린다."""
    move = {**OLD, "effects": [{"type": "move", "path": [[.5, 0, .7], [.5, 1, .7]], "items": [{"box": [.4, .4, .6, .6]}]}]}
    assert recipe.needs_engine(move) == 6
    before = recipe.recipe_hash(move), recipe.recipe_hash(OLD)
    recipe.SINCE.pop("move")
    try:
        assert recipe.recipe_hash(move) != before[0] and recipe.recipe_hash(OLD) == before[1]
    finally:
        recipe.SINCE["move"] = 6


def test_reveal_keeps_away_big_effects():
    split = {"type": "split", "cuts": [.5]}
    clean, problems, warnings = recipe.check({"version": 1, "effects": [split, REVEAL, STREAM]})
    assert not problems and [e["type"] for e in clean["effects"]] == ["reveal", "stream"] and "split" in warnings[0]
    clean = recipe.normalize({"version": 1, "effects": [{k: v for k, v in REVEAL.items() if k != "at"} | {"start": .1, "end": .4}]})
    assert clean["effects"][0]["at"] == [.1, .4]
    assert "at" in bad({"version": 1, "effects": [{**REVEAL, "at": [.4, .2]}]})
    assert recipe.normalize({"version": 1, "effects": [{**REVEAL, "at": [.25, .3]}]})["effects"][0]["at"] == [.25, .3]
    assert "fill_at" in bad({"version": 1, "effects": [{**STREAM, "fill_at": [.4, .42]}]})
    assert "path" in bad({"version": 1, "effects": [{"type": "stream"}]})


def test_guide_can_leave_out_effects():
    guide = recipe.describe({"reveal"})
    assert "- reveal:" not in guide and "- stream:" in guide
