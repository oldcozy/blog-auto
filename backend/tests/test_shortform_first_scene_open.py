"""첫 장면의 드러남(이슈 #147): 0초에 열리기 시작해 1.5초 안에 다 드러난다. 다른 장면은 그대로."""

import io
import json

import pytest
from PIL import Image

from app.ai import motion
from app.clips import motion_recipe as recipes

RECIPE = {"version": 1, "camera": {"zoom": [1.04, 1.24], "push": 0.1}, "parallax": 0.4, "effects": [
    {"type": "reveal", "at": [0.25, 0.45]},
    {"type": "stream", "path": [[0.5, 0.3, 0.05], [0.5, 0.7, 0.05]], "fill_at": [0.45, 0.65]}]}


def _picture() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (270, 480), (90, 120, 150)).save(out, "JPEG")
    return out.getvalue()


def _item(n: int, seconds: float = 3.0, **extra) -> motion.PlanItem:
    return motion.PlanItem(n, "주유기는 가득 찼는지 모릅니다", seconds, _picture(), after=_picture(), reveal="a pump inside", **extra)


def _plan(item):
    asked = []
    answer = json.dumps({"scenes": [{"n": item.n, "picture": "주유기", "recipe": RECIPE}]}, ensure_ascii=False)
    got = motion.plan_recipes([item], ask=lambda parts: asked.append(parts) or answer)[item.n]
    assert isinstance(got, dict), got
    return got["recipe"], "\n".join(p for p in asked[0] if isinstance(p, str))


def _effect(recipe, kind):
    return next(e for e in recipe["effects"] if e["type"] == kind)


@pytest.mark.parametrize("seconds", [1.5, 3.0, 5.0])
def test_first_scene_opens_from_zero(seconds):
    recipe, prompt = _plan(_item(1, seconds))
    begin, end = _effect(recipe, "reveal")["at"]
    assert begin == 0.0 and end * seconds <= 1.5
    fill = _effect(recipe, "stream").get("fill_at")
    assert fill is None or fill[0] >= end - 0.35 * (seconds < 2)
    assert "영상의 첫 장면입니다" in prompt and recipes.check(recipe)[0] is not None


def test_other_scenes_keep_their_order():
    recipe, prompt = _plan(_item(4))
    assert _effect(recipe, "reveal")["at"] == [0.25, 0.45] and _effect(recipe, "stream")["fill_at"] == [0.45, 0.65]
    assert "영상의 첫 장면입니다" not in prompt


def test_first_scene_without_a_reveal_is_untouched():
    plain = recipes.normalize({"version": 1, "camera": {"zoom": [1.06, 1.3], "push": 0.12}, "effects": []})
    assert motion.open_at_once(plain, _item(1)) == plain
