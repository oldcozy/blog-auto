"""숏폼 이야기 분위기 '병맛'(이슈 #180, app/shortform/mood.py·app/ai/absurd.py): 고르기와 기본값, 조사·사실 확인을 부르지 않는 흐름, 담백하게는
부르는 것이 그대로, 쓰기 → 따지기 → 고치기와 상한, 본보기 베끼기·실제 이름, 분위기를 바꿔 쓰고 되돌리기, [이어서 만들기], 예전 편.

바깥 AI는 부르지 않는다: 흐름은 가짜 제공자, 쓰기·따지기는 답을 정해 둔 ask로."""

import json

import pytest

from app import models, worker
from app.ai import absurd, plain_words
from app.ai import shortform as writer
from app.ai import shortform_picture as picture
from app.ai.base import AIError
from app.shortform import description, example_book, jobs, limits, mood, providers
from tests.test_shortform import _act, _create, _get, _other_user_id, _row, _run, _set, _shortform_env, client  # noqa: F401

REVIEW = models.SF_SCRIPT_REVIEW


@pytest.fixture
def calls(monkeypatch):
    """바깥 AI를 부르는 자리마다 몇 번 불렀는지."""
    seen = {}

    def count(owner, name, key):
        real = getattr(owner, name)

        def called(*args, **kwargs):
            seen[key] = seen.get(key, 0) + 1
            return real(*args, **kwargs)
        monkeypatch.setattr(owner, name, called)

    for name in ("suggest_topics", "research", "write_story", "check"):
        count(writer, name, name)
    count(absurd, "suggest_ideas", "ideas")
    count(absurd, "write_story", "absurd")
    return seen


def _absurd_review(client, **data) -> dict:  # noqa: F811
    sf = _create(client, **{"seed": "알람 소리", "mood": "absurd", **data})
    assert _run(sf["id"]) == REVIEW, _row(sf["id"]).error
    return _get(client, sf["id"])


def _approved(client, **data) -> dict:  # noqa: F811
    sf = _absurd_review(client, **data)
    return _act(client, sf, "approve-script")


# ---------- 고르기와 흐름 ----------

def test_default_is_plain_and_calls_the_same_things_as_before(client, calls):  # noqa: F811
    sf = _create(client)
    assert sf["mood"] == sf["script_mood"] == "plain" and sf["status"] == models.SF_RESEARCH_QUEUED and "mood" not in sf["options"]
    path = [sf["status"]]
    while path[-1] != REVIEW:
        assert worker.process_shortform() is True
        path.append(_row(sf["id"]).status)
    assert path == [models.SF_RESEARCH_QUEUED, models.SF_SCRIPT_QUEUED, models.SF_CHECK_QUEUED, REVIEW]
    assert calls == {"research": 1, "write_story": 1, "check": 1}
    sf = _get(client, sf["id"])
    assert "mood" not in sf["research"] and sf["research"]["claims"] and not sf["can_continue"] and sf["continues"] is None
    assert not {"speaker", "gag", "because", "extra"} & {key for scene in sf["scenes"] for key in scene}


def test_absurd_skips_research_and_fact_check(client, calls):  # noqa: F811
    sf = _create(client, seed="알람 소리", mood="absurd")
    assert sf["mood"] == "absurd" and sf["status"] == models.SF_SCRIPT_QUEUED and sf["topic_approved_at"]
    assert worker.process_shortform() is True
    sf = _get(client, sf["id"])
    assert sf["status"] == REVIEW and calls == {"absurd": 1} and sf["script_mood"] == "absurd"
    assert set(sf["research"]) == {"mood", "story"} and sf["script_blockers"] == []
    story = sf["research"]["story"]
    assert [(v["key"], v["label"], v["ok"]) for v in story["verdict"]] == [("link", "이어짐", True), ("grow", "커짐", True), ("end", "끝", True)]
    assert len(story["plots"]) == 3 and story["characters"] and mood.SCENES[0] <= len(sf["scenes"]) <= mood.SCENES[1]
    assert len({s["speaker"] for s in sf["scenes"] if s.get("speaker")}) >= 2 and any(s.get("gag") for s in sf["scenes"])


def test_absurd_goes_on_to_pictures_and_voice(client):  # noqa: F811
    """사실 확인이 있다고 여기는 뒤 단계가 막지 않는다. 그림 느낌은 여기서 고른다: 권하는 느낌이 노트북 프로그램을 기다리는 것(움직이는 인형,
    #179)이어도 이 시험은 AI 그림의 길을 본다(#183)."""
    sf = _act(client, _absurd_review(client), "picture-look", look=picture.RENDER3D)
    sf = _act(client, sf, "approve-script")
    assert sf["status"] == models.SF_ASSETS_QUEUED and _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert sf["missing_pictures"] and sf["can_continue"]
    assert not any("조사" in line or "사실" in line for change in sf["changes"].values() for line in (*change["remake"], *change["keep"]))


def test_blank_topic_gets_five_ideas_to_pick(client, calls):  # noqa: F811
    sf = _create(client, seed="", suggest=True, mood="absurd")
    assert _run(sf["id"]) == models.SF_TOPIC_WAIT and calls == {"ideas": 1}
    sf = _get(client, sf["id"])
    assert len(sf["candidates"]) == limits.CANDIDATES and all(c["title"] and c["summary"] for c in sf["candidates"])
    sf = _act(client, sf, "approve-topic", candidate=3)
    assert sf["status"] == models.SF_SCRIPT_QUEUED and sf["title"] == sf["candidates"][2]["title"] and _run(sf["id"]) == REVIEW


def test_mood_can_change_while_choosing_a_topic(client, calls):  # noqa: F811
    sf = _create(client, suggest=True)
    _run(sf["id"])
    sf = _act(client, _get(client, sf["id"]), "topics", mood="absurd", seed="지각")
    assert sf["mood"] == "absurd" and sf["candidates"] == [] and sf["seed"] == "지각"
    _run(sf["id"])
    assert calls == {"suggest_topics": 1, "ideas": 1}
    sf = _act(client, _get(client, sf["id"]), "approve-topic", topic="육교", title="육교", mood="plain")
    assert sf["mood"] == "plain" and sf["status"] == models.SF_RESEARCH_QUEUED


def test_wrong_mood_is_refused(client):  # noqa: F811
    assert client.post("/api/shortforms", json={"seed": "육교", "mood": "funny"}).status_code == 422


def test_script_failure_goes_back_and_keeps_the_mood(client, monkeypatch):  # noqa: F811
    def broken(*args, **kwargs):
        raise AIError("쓰지 못했어요")
    monkeypatch.setattr(absurd, "write_story", broken)
    sf = _create(client, mood="absurd")
    assert _run(sf["id"]) == models.SF_TOPIC_WAIT
    sf = _get(client, sf["id"])
    assert sf["error"] and sf["mood"] == "absurd"


def test_old_pieces_open_as_plain(client):  # noqa: F811
    sf = _create(client)
    for options, research in (({}, {}), (None, None), ({"mood": "이상한 값"}, {"mood": 3})):
        _set(sf["id"], options=options or {}, research=research or {}, status=REVIEW,
             scenes=[{"n": 1, "text": "예전 장면이에요.", "claim_ids": [], "visual": {}}])
        out = _get(client, sf["id"])
        assert out["mood"] == out["script_mood"] == "plain" and out["continues"] is None and not out["can_continue"]


# ---------- 분위기를 바꿔 쓰고 되돌리기 ----------

def test_switch_to_absurd_and_back_to_the_old_script(client, calls):  # noqa: F811
    sf = _create(client)
    _run(sf["id"])
    old = _get(client, sf["id"])
    sf = _act(client, old, "rewrite", mood="absurd")
    assert sf["rewriting"] and sf["status"] == models.SF_SCRIPT_QUEUED and (sf["mood"], sf["script_mood"]) == ("absurd", "plain")
    assert sf["scenes"] == old["scenes"]
    assert _run(sf["id"]) == REVIEW and calls == {"research": 1, "write_story": 1, "check": 1, "absurd": 1}
    new = _get(client, sf["id"])
    assert new["script_mood"] == "absurd" and new["previous_script"]["first"] and "claims" not in new["research"]
    back = _act(client, new, "previous-script")
    assert back["scenes"] == old["scenes"] and back["research"] == old["research"] and (back["mood"], back["script_mood"]) == ("plain", "plain")
    again = _act(client, back, "previous-script")  # 맞바꾼 것이라 병맛 대본으로도 돌아온다
    assert [s["text"] for s in again["scenes"]] == [s["text"] for s in new["scenes"]] and again["mood"] == again["script_mood"] == "absurd"


def test_switch_from_absurd_to_plain_researches_first(client, calls):  # noqa: F811
    old = _absurd_review(client)
    sf = _act(client, old, "rewrite", mood="plain")
    assert sf["status"] == models.SF_RESEARCH_QUEUED and sf["scenes"] == old["scenes"]
    assert _run(sf["id"]) == REVIEW and calls == {"absurd": 1, "research": 1, "write_story": 1, "check": 1}
    sf = _get(client, sf["id"])
    assert sf["script_mood"] == "plain" and sf["research"]["claims"]
    back = _act(client, sf, "previous-script")
    assert back["script_mood"] == back["mood"] == "absurd" and back["research"] == old["research"]


def test_stop_and_failure_keep_the_old_script_and_mood(client, monkeypatch):  # noqa: F811
    sf = _create(client)
    _run(sf["id"])
    old = _get(client, sf["id"])
    _act(client, old, "rewrite", mood="absurd")
    out = client.post(f"/api/shortforms/{sf['id']}/rewrite/stop").json()
    assert out["status"] == REVIEW and out["scenes"] == old["scenes"] and out["mood"] == "plain"

    def broken(*args, **kwargs):
        raise AIError("쓰지 못했어요")
    monkeypatch.setattr(absurd, "write_story", broken)
    _act(client, out, "rewrite", mood="absurd")
    assert _run(sf["id"]) == REVIEW
    out = _get(client, sf["id"])
    assert out["scenes"] == old["scenes"] and out["mood"] == out["script_mood"] == "plain" and out["error"]


def test_rewrite_keeps_the_mood_and_research_is_refused(client, calls):  # noqa: F811
    old = _absurd_review(client)
    assert "조사할 사실이 없어요" in _act(client, old, "research", 409)["detail"]
    sf = _act(client, old, "rewrite", wish="강아지를 넣어 줘")
    assert _run(sf["id"]) == REVIEW and calls == {"absurd": 2}
    assert _get(client, sf["id"])["options"]["wish"] == "강아지를 넣어 줘"


def test_same_topic_with_another_mood_writes_again(client, calls):  # noqa: F811
    old = _absurd_review(client)
    sf = _act(client, old, "back", to="topic")
    same = _act(client, sf, "approve-topic", topic=sf["topic"], title=sf["title"])
    assert same["status"] == REVIEW and calls == {"absurd": 1}  # 주제도 분위기도 그대로: 다시 쓰지 않는다
    sf = _act(client, same, "back", to="topic")
    sf = _act(client, sf, "approve-topic", topic=sf["topic"], title=sf["title"], mood="plain")
    assert sf["status"] == models.SF_RESEARCH_QUEUED and _run(sf["id"]) == REVIEW
    assert _get(client, sf["id"])["script_mood"] == "plain"


# ---------- 이어서 만들기 ----------

def test_continue_makes_a_new_episode_with_the_same_people(client, monkeypatch):  # noqa: F811
    first = _absurd_review(client)
    assert not first["can_continue"]
    refused = client.post(f"/api/shortforms/{first['id']}/continue", json={})
    assert refused.status_code == 409 and "승인한 뒤" in refused.json()["detail"]
    first = _act(client, first, "approve-script")
    asked = []
    real = absurd.write_story
    monkeypatch.setattr(absurd, "write_story", lambda *args, **kwargs: asked.append(args) or real(*args, **kwargs))
    response = client.post(f"/api/shortforms/{first['id']}/continue", json={"seed": "이번에는 이불이 문제"})
    assert response.status_code == 201, response.text
    sf = response.json()
    assert sf["id"] != first["id"] and sf["status"] == models.SF_SCRIPT_QUEUED and sf["mood"] == "absurd" and sf["topic"] == "이번에는 이불이 문제"
    assert sf["continues"] == {"id": first["id"], "title": first["title"]} and "continue_from" not in sf["options"]
    _set(first["id"], status=models.SF_CANCELLED)  # 워커가 앞 편을 집지 않게
    assert _run(sf["id"]) == REVIEW
    before = asked[0][4]
    assert before["characters"] == first["research"]["story"]["characters"] and before["ending"] == first["research"]["story"]["ending"]
    assert len(before["lines"]) == len(first["scenes"])
    prompt = absurd.build_script_prompt("다음", "다음", before=before)
    assert before["characters"][1]["look"] in prompt and before["ending"] in prompt and "처음 보는 사람도 이 편만 보고" in prompt


def test_continue_without_a_seed_and_only_from_absurd(client):  # noqa: F811
    first = _approved(client)
    sf = client.post(f"/api/shortforms/{first['id']}/continue", json={}).json()
    assert sf["topic"] == f"{first['title']} 다음 이야기"
    _set(first["id"], research={"claims": []})
    assert client.post(f"/api/shortforms/{first['id']}/continue", json={}).status_code == 409


def test_others_cannot_continue_mine(client):  # noqa: F811
    first = _approved(client)
    _set(first["id"], owner_id=_other_user_id())
    assert not _get(client, first["id"])["can_continue"]
    assert client.post(f"/api/shortforms/{first['id']}/continue", json={}).status_code in (403, 404)


# ---------- 설명란·그림 느낌·본보기 ----------

def test_description_says_it_is_made_up(client):  # noqa: F811
    sf = _absurd_review(client)
    texts = description.build(_row(sf["id"]))
    assert all(description.STORY_NOTICE in texts[place] for place in ("youtube", "instagram", "naver")) and "출처" not in texts["youtube"]
    plain = _create(client)
    _run(plain["id"])
    assert description.STORY_NOTICE not in description.build(_row(plain["id"]))["youtube"]


def test_recommended_look_is_the_doll_when_there_is_one(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(picture, "LOOKS", ("photo", "render3d"))
    monkeypatch.setattr(picture, "LOOK_LABELS", {"photo": "사진 느낌", "render3d": "3D 그림 느낌"})
    assert mood.recommend_look()["suggested"] == "render3d"
    monkeypatch.setattr(picture, "LOOKS", ("photo", "render3d", "puppet"))
    monkeypatch.setattr(picture, "LOOK_LABELS", {"photo": "사진 느낌", "render3d": "3D 그림 느낌", "puppet": "움직이는 인형"})
    assert mood.recommend_look()["suggested"] == "puppet"


def test_script_review_recommends_the_look_from_one_place(client):  # noqa: F811
    look = _absurd_review(client)["picture_look"]
    assert (look["suggested"], look["why"]) == (mood.recommend_look()["suggested"], mood.recommend_look()["why"])


def test_absurd_is_not_recorded_as_an_example():
    sf = models.Shortform(status=models.SF_APPROVED, scenes=[{"n": 1, "text": "가"}], research={"mood": "absurd"})
    assert "본보기로 기록하지 않아요" in example_book.refusal(sf)
    sf.research = {}
    assert example_book.refusal(sf) == ""


# ---------- 쓰는 중에 돌아가기·앞 편과 끊기(#183) ----------

def _working(sf_id: int, status: str = models.SF_SCRIPTING) -> None:
    """워커가 대본을 쓰는 한가운데."""
    _set(sf_id, status=status)


def test_back_to_script_is_refused_while_writing(client):  # noqa: F811
    first = _create(client, seed="알람 소리", mood="absurd")  # 처음 쓰는 편: 장면이 없는 대본 확인으로 들어가지 않는다
    _working(first["id"])
    _act(client, _get(client, first["id"]), "back", 409, to="script")
    assert _row(first["id"]).status == models.SF_SCRIPTING

    plain = _create(client)
    _run(plain["id"])
    _act(client, _get(client, plain["id"]), "rewrite", mood="absurd")
    _working(plain["id"])
    _act(client, _get(client, plain["id"]), "back", 409, to="script")
    sf = _act(client, _get(client, plain["id"]), "back", to="topic")  # 주제로는 전처럼 돌아간다
    assert sf["status"] == models.SF_TOPIC_WAIT and sf["script_mood"] == "plain"


def test_plain_rewrite_is_plain_whatever_was_left_behind(client, calls):  # noqa: F811
    sf = _create(client)
    _run(sf["id"])
    _set(sf["id"], options={**_row(sf["id"]).options, "mood": "absurd"})  # 예전에 남은 표시
    sf = _act(client, _get(client, sf["id"]), "rewrite", mood="plain")
    assert sf["mood"] == "plain" and "mood" not in _row(sf["id"]).options
    assert _run(sf["id"]) == REVIEW and "absurd" not in calls and _get(client, sf["id"])["script_mood"] == "plain"


def test_back_from_the_fact_check_keeps_the_mood_of_the_script_that_stays(client):  # noqa: F811
    sf = _act(client, _absurd_review(client), "rewrite", mood="plain")
    _working(sf["id"], models.SF_CHECKING)
    sf = _act(client, _get(client, sf["id"]), "back", to="script")
    assert sf["script_mood"] == sf["mood"] == "absurd"


def test_next_episode_can_be_cut_from_the_one_before(client, monkeypatch):  # noqa: F811
    seen = []
    real = absurd.write_story
    monkeypatch.setattr(absurd, "write_story", lambda *args, **kwargs: (seen.append(args[4]), real(*args, **kwargs))[1])
    first = _approved(client)
    sf = client.post(f"/api/shortforms/{first['id']}/continue", json={"seed": "점심시간"}).json()
    _run(sf["id"])
    sf = _act(client, _get(client, sf["id"]), "back", to="topic")
    assert sf["continues"]["id"] == first["id"]
    kept = _act(client, sf, "approve-topic", topic=sf["topic"], title=sf["title"])  # 끊지 않으면 전과 같다: 다시 쓰지 않는다
    assert kept["status"] == REVIEW and kept["continues"]
    sf = _act(client, _act(client, kept, "back", to="topic"), "approve-topic", topic=sf["topic"], title=sf["title"], detach=True)
    assert sf["status"] == models.SF_SCRIPT_QUEUED and sf["continues"] is None
    assert _run(sf["id"]) == REVIEW and [bool(before) for before in seen] == [False, True, False]
    plain = _create(client, suggest=True)  # 이어 만든 편이 아니면 아무 일도 없다
    _run(plain["id"])
    assert _act(client, _get(client, plain["id"]), "approve-topic", topic="육교", title="육교", detach=True)["status"] == models.SF_RESEARCH_QUEUED


# ---------- 제목(#183) ----------

def test_real_name_in_the_title_blocks_and_offers_a_plain_title(client):  # noqa: F811
    sf = _absurd_review(client, seed="트럼프가 옆집에 이사 왔다")
    for n, scene in enumerate(sf["scenes"], start=1):  # 가짜 대본은 소재를 그대로 옮긴다
        if "트럼프" in scene["text"]:
            sf = _act(client, sf, f"scenes/{n}/text", text=scene["text"].replace("트럼프", "대통령"))
    assert len(sf["script_blockers"]) == 1 and "제목" in sf["script_blockers"][0] and "트럼프" in sf["script_blockers"][0]
    assert (sf["research"]["story"]["new_title"], sf["research"]["story"]["new_title_why"]) == ("대통령이 옆집에 이사 왔다", "name")
    assert "트럼프" in _act(client, sf, "approve-script", 409)["detail"]
    sf = _act(client, _get(client, sf["id"]), "new-title", accept=True)
    assert sf["title"] == "대통령이 옆집에 이사 왔다" and sf["script_blockers"] == []
    sf = _act(client, sf, "approve-script")
    _set(sf["id"], status=models.SF_VOICE_WAIT)
    assert "쿠팡" in _act(client, _get(client, sf["id"]), "title", 422, title="쿠팡이 늦었다")["detail"]  # 승인한 뒤에도
    assert not any("트럼프" in tag for tag in description.hashtags(_row(sf["id"])))


def test_names_become_what_they_do():
    for title, plain in {"트럼프가 옆집에 이사 왔다": "대통령이 옆집에 이사 왔다", "도널드 트럼프 대통령은 바빴다": "대통령은 바빴다", "손흥민 선수와 산다": "운동선수와 산다",
                         "스타벅스에서 졸았다": "커피 가게에서 졸았다", "아이폰으로 못을 박았다": "휴대폰으로 못을 박았다"}.items():
        assert absurd.without_names(title) == plain
    assert all("가" <= role[-1] <= "힣" and not absurd.real_names(role) for role in absurd._REAL)


def test_title_name_the_judge_found_does_not_rewrite_the_script(loose):
    title = "공유가 옆집에 산다"
    ask = Asker(json.dumps({**json.loads(_verdict()), "title_name": "공유"}, ensure_ascii=False))
    scenes, story = absurd.write_story(title, title, ask=ask)
    assert len(ask.scripts) == 1 and any("제목의 “공유”" in w for w in story["warnings"]) and absurd.blockers(scenes, title, title) == []
    assert not any("공유" in w for w in absurd.recount(story, scenes, title, "배우가 옆집에 산다")["warnings"])
    ask = Asker(json.dumps({**json.loads(_verdict()), "title_name": "트럼프"}, ensure_ascii=False))
    assert not any("트럼프" in w for w in absurd.write_story(TOPIC, "트럼프가 왔다", ask=ask)[1]["warnings"])  # 코드가 이미 막는다


# ---------- 고칠 때 ----------

def test_real_name_blocks_approval_until_edited(client):  # noqa: F811
    sf = _absurd_review(client)
    text = sf["scenes"][3]["text"]
    sf = _act(client, sf, "scenes/4/text", text="유재석 씨가 나와서 알람을 껐습니다.")
    assert any("유재석" in reason for reason in sf["script_blockers"]) and sf["research"]["story"]["edited"]
    assert "유재석" in _act(client, sf, "approve-script", 409)["detail"]
    sf = _act(client, _get(client, sf["id"]), "scenes/4/text", text=text)
    assert sf["script_blockers"] == [] and not any("유재석" in w for w in sf["research"]["story"]["warnings"])


def test_cut_scene_renumbers_the_verdict(client):  # noqa: F811
    sf = _absurd_review(client)
    assert sf["research"]["story"]["verdict"][1]["scenes"] == [8]
    sf = _act(client, sf, "scenes/3/cut")
    assert sf["research"]["story"]["verdict"][1]["scenes"] == [7] and sf["script_mood"] == "absurd"


# ---------- 코드 검사 ----------

TOPIC = "강아지가 대신 출근했다"


def _scenes(*lines, speakers=()) -> list[dict]:
    who = dict(speakers)
    return [{"n": n, "text": line, **({"speaker": who[n]} if n in who else {})} for n, line in enumerate(lines, start=1)]


def _kinds(scenes, topic=TOPIC, **kwargs) -> set[str]:
    return {item["kind"] for item in absurd.problems(scenes, topic, topic, sized=False, **kwargs)}


GOOD = _scenes("아침 7시에 못 일어났습니다.", "그래서 강아지가 제 사원증을 걸고 나갔습니다.", "\"자네 지금 회의 들어왔잖아.\"", "회의가 4분 만에 끝났습니다.",
               "\"그 집은 두 번 나가요?\"", "그날 밤, 강아지가 늦잠을 잤습니다.", speakers={3: "박 과장", 5: "5층 아주머니"}.items())


def test_good_story_passes():
    assert absurd.problems(GOOD, TOPIC, TOPIC, sized=False) == []


def test_copying_the_example_fails():
    for line in absurd.EXAMPLE:
        text = line.split(" (화면:")[0]
        found = absurd.problems([*GOOD[:3], {"n": 4, "text": text}, *GOOD[4:]], TOPIC, TOPIC, sized=False)
        assert any(item["kind"] == "copy" for item in found), text
    # 인물·숫자·낱말만 가져와도 걸린다
    for text in ("관리소장님이 강아지를 봤습니다.", "312마리가 출근했습니다.", "903호도 개를 보냈습니다.", "강아지가 라면을 끓였습니다.", "온 아파트가 개를 보냈습니다."):
        assert "copy" in _kinds([*GOOD[:3], {"n": 4, "text": text}, *GOOD[4:]]), text
    # 소재에 있는 낱말은 괜찮지만 인물·문장은 아니다
    scenes = [*GOOD[:3], {"n": 4, "text": "라면이 불었습니다."}, *GOOD[4:]]
    assert "copy" not in _kinds(scenes, topic="라면을 끓이다 잠들었다")
    assert absurd.hard([{"n": 1, "text": absurd.EXAMPLE[1]}], "라면을 끓이다 잠들었다", "")


def test_the_message_tells_which_words():
    told = [item["text"] for line in ("관리소장님이 왔습니다.", "그래서 물을 조금 많이 넣었습니다.", "네이버에 올렸습니다.", "903호 할아버지가 왔습니다.")
            for item in absurd.problems([{"n": 1, "text": line}], TOPIC, TOPIC, sized=False) if item["kind"] in ("copy", "name")]
    assert len(told) == 4 and all(word in text for word, text in zip(("관리소장", "물을 조금 많이", "네이버", "903호 할아버지"), told))


def _all(text: str, topic: str = TOPIC, **kwargs) -> list[dict]:
    scenes = [{"n": 1, "text": text}]
    return [*absurd.hard(scenes, topic, topic, **kwargs), *(i for i in absurd.problems(scenes, topic, topic, sized=False, **kwargs) if i["kind"] in ("name", "copy"))]


@pytest.mark.parametrize("text", [
    "파일 공유가 안 됩니다.", "아버지가 고기를 굽네요.", "우유에 카카오 가루를 탔습니다.", "3120원을 냈습니다.", "1903년에 지은 집입니다.", "1,312원이 남았습니다.", "강아지를 아이유치원에 보냈습니다.",
    "그건 오타니까 고쳐 주세요.", "이승만큼 좋은 데가 없답니다.", "저요, 요기요.", "트럼프 카드를 섞었습니다.", "상추를 재배민이 키웠습니다.",
])
def test_everyday_words_do_not_block(text):
    assert _all(text) == []


def test_unclear_words_go_to_the_judge_only():
    scenes = [{"n": 1, "text": "파일 공유가 안 됩니다."}, {"n": 2, "text": "관리소장님이 오셨습니다."}]
    topic = "아파트 엘리베이터"
    assert not [i for i in absurd.problems(scenes, topic, topic, sized=False) if i["kind"] in ("name", "copy")]
    prompt = absurd.build_judge_prompt(topic, topic, scenes)
    assert "장면 1의 “공유”" in prompt and "장면 2의 “관리소장”" in prompt and absurd.EXAMPLE[11] in prompt
    plain = absurd.build_judge_prompt(TOPIC, TOPIC, GOOD)
    assert "[이름인지 볼 말]" not in plain and absurd.EXAMPLE[11] not in plain


def test_words_the_user_asked_for_are_not_copied(client):  # noqa: F811
    wish = "관리소장이 나와서 물을 조금 많이 넣었습니다"
    for text in ("관리소장이 나왔습니다.", "그래서 물을 조금 많이 넣었습니다."):
        assert _all(text) and _all(text, wish=wish) == []
    assert _all("네이버에 올렸습니다.", wish="네이버 이야기를 넣어 줘")  # 실제 이름은 부탁해도 쓰지 않는다
    sf = _act(client, _absurd_review(client), "rewrite", wish=wish)
    _run(sf["id"])
    sf = _act(client, _get(client, sf["id"]), "scenes/4/text", text="그래서 물을 조금 많이 넣었습니다.")
    assert sf["script_blockers"] == [] and not any("본보기" in w for w in sf["research"]["story"]["warnings"])
    _set(sf["id"], options={k: v for k, v in _row(sf["id"]).options.items() if k != "wish"})  # 다음 것을 위해 지워도 이 대본의 부탁은 남는다
    assert _get(client, sf["id"])["script_blockers"] == []


def test_real_people_and_brands_fail():
    for text in ("트럼프 대통령이 전화했습니다.", "스타벅스에서 만났습니다.", "쿠팡으로 시켰습니다."):
        assert "name" in _kinds([*GOOD[:3], {"n": 4, "text": text}, *GOOD[4:]]), text
    # 소재에 있어도 대본에는 쓰지 않는다(제목에만)
    assert absurd.hard([{"n": 1, "text": "트럼프가 왔습니다."}], "트럼프가 옆집에 이사 왔다", "트럼프가 옆집에 이사 왔다")


@pytest.mark.parametrize("text, kind", [
    ("황당하게도 강아지가 대답했습니다.", "calm"), ("놀랍게도 회의가 끝났습니다.", "calm"), ("재미있었다면 구독 부탁드립니다.", "end"),
    ("다 같이 소주를 마셨습니다.", "harm"), ("과장님이 로또를 샀습니다.", "harm"),
])
def test_words_that_do_not_belong(text, kind):
    assert kind in _kinds([*GOOD[:3], {"n": 4, "text": text}, *GOOD[4:]])


def test_harmless_words_pass():
    for text in ("강아지가 미술 시간에 졸았습니다.", "기술 팀 스물일곱 명이 개를 보냈습니다.", "창문이 술술 열렸습니다."):
        assert _kinds([*GOOD[:5], {"n": 6, "text": text}]) == set(), text


def test_quotes_and_and_then():
    one = [dict(scene) for scene in GOOD]
    one[4]["speaker"] = "박 과장"
    assert "talk" in _kinds(one)
    one[4].pop("speaker")
    assert "talk" in _kinds(one)
    assert "talk" in _kinds([scene for scene in GOOD if "\"" not in scene["text"]])
    listed = _scenes("7시에 일어났습니다.", "그리고 밥을 먹었습니다.", "또, 양치했습니다.", "게다가 비가 왔습니다.")
    assert "link" in _kinds(listed)


def test_concrete_counts_spoken_numbers():
    lines = _scenes("읽고 사흘째 답이 없었습니다.", "골목 스물일곱 채가 비둘기 집이 됐습니다.", "새벽에 문자가 왔습니다.")
    assert "concrete" not in _kinds(lines)
    assert "concrete" in _kinds(_scenes("많은 사람이 왔습니다.", "모두 좋아했습니다.", "그래서 끝났습니다."))


def test_length_and_scene_count():
    found = [item["text"] for item in absurd.problems(GOOD, TOPIC, TOPIC)]
    assert any("길이가 약" in text for text in found) and any("장면이 6개" in text for text in found)


def test_plain_words_apply_too():
    assert plain_words.RULE in absurd.build_script_prompt(TOPIC, TOPIC)


def test_limits_match():
    assert absurd.SCENES == mood.SCENES and absurd.SECONDS == mood.SECONDS


def test_rules_are_in_both_prompts():
    write, judge = absurd.build_script_prompt(TOPIC, TOPIC), absurd.build_judge_prompt(TOPIC, TOPIC, GOOD)
    for rules in (absurd.STORY_RULES, absurd.NEVER_RULES):
        assert rules in write and rules in judge
    assert "라면·아파트" in write and absurd.EXAMPLE[0] in write


# ---------- 쓰기 → 따지기 → 고치기 ----------

def _verdict(ok=True, problems=()) -> str:
    return json.dumps({"link": {"ok": ok, "scenes": [] if ok else [5], "why": "이어지는지 본 까닭"}, "grow": {"ok": True, "flip": 6, "scenes": [], "why": "커지는 까닭"},
                       "end": {"ok": True, "scenes": [], "why": "끝나는 까닭"}, "problems": list(problems)}, ensure_ascii=False)


class Asker:
    """대본 부탁에는 가짜 대본을, 따지기에는 정해 둔 판정을 차례로(모자라면 마지막 것)."""

    def __init__(self, *verdicts):
        self.verdicts, self.scripts, self.judged = list(verdicts), [], 0

    def __call__(self, prompt: str) -> str:
        if prompt.startswith("당신은 이 대본을 처음"):
            self.judged += 1
            verdict = self.verdicts[min(self.judged, len(self.verdicts)) - 1]
            if isinstance(verdict, Exception):
                raise verdict
            return verdict
        self.scripts.append(prompt)
        answer = absurd.fake_answer(TOPIC)
        answer["ending"] = f"{len(self.scripts)}번째로 쓴 대본"
        return json.dumps(answer, ensure_ascii=False)


@pytest.fixture
def loose(monkeypatch):
    """가짜 대본은 진짜보다 짧다: 길이는 여기서 보지 않는다."""
    real = absurd.problems
    monkeypatch.setattr(absurd, "problems", lambda *args, **kwargs: real(*args, **{**kwargs, "sized": False}))


def test_good_script_is_not_rewritten(loose):
    ask = Asker(_verdict())
    _, story = absurd.write_story(TOPIC, TOPIC, ask=ask)
    assert (len(ask.scripts), ask.judged) == (1, 1) and story["review"] == {"items": [], "checked": True, "rewritten": False, "rounds": 0}
    assert story["warnings"] == [] and story["verdict"][1]["scenes"] == [6]


def test_failed_script_is_rewritten_with_the_reasons(loose):
    ask = Asker(_verdict(ok=False), _verdict())
    _, story = absurd.write_story(TOPIC, TOPIC, ask=ask)
    assert (len(ask.scripts), ask.judged) == (2, 2) and "이어지는지 본 까닭" in ask.scripts[1] and "장면 5" in ask.scripts[1]
    assert story["ending"] == "2번째로 쓴 대본" and story["review"]["rounds"] == 1 and all(v["ok"] for v in story["verdict"])


def test_rewriting_stops_at_the_cap_and_tells_what_is_left(loose):
    ask = Asker(_verdict(ok=False))
    scenes, story = absurd.write_story(TOPIC, TOPIC, ask=ask)
    assert len(ask.scripts) == ask.judged == 1 + absurd.REWRITES and scenes
    assert not story["verdict"][0]["ok"] and any("앞 장면 때문에" in w for w in story["warnings"])


def test_the_better_script_is_kept(loose):
    dull = {"kind": "dull", "scenes": [3], "why": "빼도 그대로"}
    ask = Asker(_verdict(problems=[dull]), _verdict(ok=False, problems=[dull]))
    _, story = absurd.write_story(TOPIC, TOPIC, ask=ask)
    assert story["ending"] == "1번째로 쓴 대본" and story["verdict"][0]["ok"] and len(story["warnings"]) == 1


def test_a_link_problem_written_in_the_wrong_place_still_counts(loose):
    """심판이 이어짐 문제를 problems에 적고 link.ok는 true라고 한 답(실제로 있었다)."""
    ask = Asker(_verdict(problems=[{"kind": "link", "scenes": [11], "why": "귤이 갑자기 나와요"}]), _verdict())
    absurd.write_story(TOPIC, TOPIC, ask=ask)
    assert len(ask.scripts) == 2 and "귤이 갑자기 나와요" in ask.scripts[1]
    verdict, items = absurd.finish_judge(json.loads(_verdict(problems=[{"kind": "link", "scenes": [2], "why": "귤"}])), absurd.write_story(TOPIC, TOPIC)[0])
    assert not verdict[0]["ok"] and verdict[0]["text"] == "귤" and len(items) == 1


def test_judge_failure_does_not_lose_the_script(loose):
    scenes, story = absurd.write_story(TOPIC, TOPIC, ask=Asker(AIError("못 부름")))
    assert scenes and absurd.FAILED in story["warnings"] and not story["review"]["checked"] and story["verdict"] == []


def test_ideas_drop_real_names():
    names = [{"title": f"소재 {n}", "summary": "작은 일"} for n in range(4)] + [{"title": "유재석이 옆집에 산다", "summary": "작은 일"}]
    out = absurd.suggest_ideas("", ask=lambda prompt: json.dumps({"candidates": names}, ensure_ascii=False))
    assert [c["title"] for c in out] == ["소재 0", "소재 1", "소재 2", "소재 3"]


def test_tidy_scenes_keeps_the_longer_cap_only_for_absurd(monkeypatch):
    raw = [{"text": f"장면 {n}", "visual": {}} for n in range(mood.SCENES[1])]
    monkeypatch.setattr(providers, "image_off_reason", lambda: "꺼짐")
    assert len(jobs.tidy_scenes(raw, mood.SCENES[1])) == mood.SCENES[1]
    if limits.SCENES_MAX < mood.SCENES[1]:
        with pytest.raises(AIError):
            jobs.tidy_scenes(raw)


def test_a_joke_that_needs_eyes_is_rewritten_from_the_plot(loose):
    ask = Asker(_verdict(problems=[{"kind": "sound", "scenes": [4, 11], "why": "띄어쓰기를 봐야 알아요"}]), _verdict())
    absurd.write_story(TOPIC, TOPIC, ask=ask)
    assert len(ask.scripts) == 2 and "띄어쓰기를 봐야 알아요" in ask.scripts[1] and "줄거리를 다시" in ask.scripts[1]
    assert "귀로만 들어도" in absurd.STORY_RULES and "- sound:" in absurd.build_judge_prompt(TOPIC, TOPIC, GOOD)
