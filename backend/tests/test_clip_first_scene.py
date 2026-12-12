"""해설형 첫 장면 사진 고르기: 가게 바깥·간판 사진이 '먹음직스러운 사진' 자리에 골라지던 일을 막는다.

실제 Claude는 부르지 않고, 고르기 함수와 지시문 문구만 확인한다.
"""

from app.clips import script
from app.clips.script import PhotoInfo, ScriptRequest, build_prompt, first_scene_photo


def _request(photos, body="", style="story"):
    return ScriptRequest(title="제목", store_name="가게", area="청주", store_info=(), body=body,
                         photos=tuple(photos), style=style)


def test_food_note_beats_outside_note():
    request = _request([PhotoInfo(1, note="가게 외관 간판"), PhotoInfo(2, note="대표 메뉴 소금빵"), PhotoInfo(3, note="내부")])
    assert first_scene_photo(request) == 2


def test_outside_photo_never_recommended_even_with_food_words_nearby():
    request = _request([PhotoInfo(1, note="입구 간판, 메뉴판 맛집")])
    assert first_scene_photo(request) is None


def test_position_in_body_is_used_when_notes_are_empty():
    body = "## 가게 외관\n[사진1]\n\n## 대표 메뉴 소금빵\n[사진2]\n"
    request = _request([PhotoInfo(1), PhotoInfo(2)], body=body)
    assert first_scene_photo(request) == 2


def test_no_clue_means_no_recommendation():
    assert first_scene_photo(_request([PhotoInfo(1), PhotoInfo(2)], body="좋았다.")) is None


def test_story_prompt_has_food_first_rule_and_hint():
    request = _request([PhotoInfo(1, note="간판"), PhotoInfo(2, note="대표 메뉴")])
    prompt = build_prompt(request)
    assert script.FIRST_SCENE_RULE in prompt
    assert "가게 바깥·간판·입구·건물 사진은 첫 장면에 쓰지 않습니다" in prompt
    assert "추천: 사진2" in prompt
    assert "가장 먹음직스럽거나 눈길을 끄는 사진" not in prompt


def test_story_prompt_without_clue_has_rule_but_no_hint():
    prompt = build_prompt(_request([PhotoInfo(1), PhotoInfo(2)]))
    assert script.FIRST_SCENE_RULE in prompt
    assert "서버가 메모·글 위치로 본 추천" not in prompt
