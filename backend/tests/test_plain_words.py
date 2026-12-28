"""말로 할 때 쓰지 않는 글말 검사(이슈 #175)."""

import json

import pytest

from app.ai import examples, plain_words
from app.ai import shortform as writer
from app.ai import story as stories

# 사용자가 본 강아지 편(id 10)의 문장
DOG = [
    "그런데 가족 곁도 아닌데 그릇만 피한다면, 까닭이 그릇에 있던 사례가 있는데,",
    "뺏기지 않으려는 본능이란 설명 말고도, 가족 곁과 그릇 소리가 까닭이 됩니다.",
    "밥을 옮기는 까닭이 그릇에 있던 개도 있습니다.",
]


@pytest.mark.parametrize("text", DOG)
def test_dog_sentences_are_caught(text):
    assert plain_words.found(text) == ["까닭"]


@pytest.mark.parametrize("text", [
    "허나 그릇은 달랐죠.", "하여 그릇을 바꿨습니다.", "그런 연유로 밥을 옮깁니다.", "이로 인해 개가 놀랍니다.",
    "개가 원하는 바를 알아야 합니다.", "훈련에 있어서는 소리가 먼저입니다.",
])
def test_other_written_words_are_caught(text):
    assert plain_words.found(text)


@pytest.mark.parametrize("text", [
    "그릇 소리 때문에 피한 이유가 있었죠.", "연유를 얹으면 달아집니다.", "그 연유우유는 더 답니다.", "아이로 인해 달라집니다.",
    "우유는 냉장고에 있어서 차갑죠.", "일을 하는 바람에 늦었습니다.", "사용하여 굽습니다.", "설명서는 \"까닭\"이라고 적었죠.",
])
def test_ordinary_sentences_pass(text):
    assert plain_words.found(text) == []


def test_proper_nouns_are_ignored():
    assert plain_words.found("까닭 소주가 새로 나왔죠.", ["까닭 소주"]) == []


def _scenes(*texts):
    return [{"text": text, "names": [], "claim_ids": []} for text in texts]


def test_script_problems_name_scene_and_word():
    found = stories.style_problems(_scenes("개는 밥을 옮깁니다.", DOG[0], "그릇이 문제였죠.", DOG[1]))
    assert '장면 2, 4에 글에서만 쓰는 말이 있어요: "까닭"(말할 때는 "이유"·"때문")' in found
    assert stories.style_problems(_scenes(DOG[0]), fixed_first=True) == []  # 사용자가 정한 첫마디는 두고 본다


def test_hooks_and_title_are_checked_unless_fixed():
    story = {"hook": "개는 밥을 옮깁니다.", "hooks": [DOG[2]], "new_title": "개가 밥을 옮기는 까닭", "drop": []}
    found = stories.line_word_problems(story)
    assert [w.split(" 글에서만")[0] for w in found] == ["첫마디 후보에", "좁힌 제목에"]
    assert [w.split(" 글에서만")[0] for w in stories.line_word_problems(story, fixed="정한 말")] == ["좁힌 제목에"]


def test_warning_follows_edited_text():
    before, after = _scenes("개는 밥을 옮깁니다.", DOG[0]), _scenes("개는 밥을 옮깁니다.", "그릇 소리가 싫었던 거죠.")
    story = {"warnings": stories.style_problems(before)}
    assert not any("글말" in w or "글에서만" in w for w in stories.refresh_warnings(story, before, after)["warnings"])


def test_built_in_examples_pass():
    for sample in stories.EXAMPLES:
        assert stories.word_problems(_scenes(*[text for _, text, _ in sample.scenes])) == []
    for one in examples.built_in():
        assert stories.word_problems(one.data.get("scenes") or []) == []
    noodle = [text for sample in stories.EXAMPLES for _, text, _ in sample.scenes] + [
        "라면 면발은 왜 꼬불꼬불할까요?", "좁은 봉지에 긴 면을 담으려고 접은 거죠."]
    assert all(plain_words.found(text) == [] for text in noodle)


def test_prompt_has_the_rule_and_no_written_words_elsewhere():
    prompt = stories.rules(14, 14, 48, 40, 55, topic="주유기")
    assert plain_words.RULE in prompt
    assert "까닭" not in prompt.replace(plain_words.RULE, "")


def test_topic_titles_are_asked_again_once(monkeypatch):
    answers = [json.dumps({"candidates": [{"title": title}]}) for title in ("개가 밥을 옮기는 까닭", "개는 왜 밥을 옮길까")]
    asked = []
    monkeypatch.setattr(writer, "_fake", lambda: False)
    monkeypatch.setattr(writer, "_claude", lambda prompt: (asked.append(prompt), answers[len(asked) - 1])[1])
    assert writer.suggest_topics("")[0]["title"] == "개는 왜 밥을 옮길까"
    assert len(asked) == 2 and '"까닭"' in asked[1]
