"""숏폼 해시태그를 검색할 만한 말로(#259): 저장된 글에서 규칙으로 뽑기, 대본 답에 함께 받은 것 쓰기, AI 호출이 늘지 않는 것."""

import json

import pytest

from app import models
from app.ai import absurd, claude_code
from app.ai import shortform as writer
from app.ai import story as stories
from app.ai import story_review as reviews
from app.shortform import description, tags

# (제목, 병맛인가, 장면 글, 확인한 사실, 기대하는 해시태그). 모두 지어낸 시험 자료
CASES = [
    ("강아지는 왜 밥을 밥그릇에서 안먹고 다른 곳에 가져가서 먹을까?", False,
     ["강아지가 밥을 물고 거실로 가요.",
      "원래 ==강아지==의 조상은 무리에서 먹이를 나눠 먹었거든요.",
      "밥그릇 앞에서는 다른 개에게 빼앗길 수 있었죠.",
      "그래서 조용한 곳으로 옮겨 먹는 습성이 남았어요.",
      "밥그릇의 소리가 싫은 강아지도 있어요."],
     ["강아지는 무리 생활을 한 늑대의 습성을 이어받았다"],
     "#강아지 #밥그릇 #반려견 #생활상식"),
    ("주유기는 기름이 가득 찬 걸 어떻게 알고 멈출까?", False,
     ["주유기를 꽂아 두면 저절로 멈춰요.",
      "주유기 끝에는 작은 ==구멍==이 있어요.",
      "기름이 차올라 구멍을 막으면 공기가 막히죠.",
      "그러면 주유기의 손잡이가 탁 풀려요.",
      "주유소에서 기름을 넣을 때 들리는 소리예요."],
     ["주유기에는 자동 정지 장치가 있다"],
     "#주유기 #주유소 #생활상식 #궁금증"),
    ("인스타 댓글에서는 왜 링크를 클릭하지 못할까?", False,
     ["인스타 댓글에 주소를 적어도 눌리지 않아요.",
      "인스타에서는 링크가 글자로만 보이죠.",
      "광고 댓글을 막으려는 것으로 알려져 있어요.",
      "링크는 프로필이나 스토리에 달아야 해요.",
      "댓글의 주소는 복사해야 하거든요."],
     ["인스타그램 댓글의 링크는 눌리지 않는다"],
     "#인스타 #댓글 #링크 #SNS"),
    ("하겐다즈는 왜 그렇게 비쌀까요?", False,
     ["하겐다즈 한 통은 왜 비쌀까요?",
      "아이스크림에는 공기가 들어가요.",
      "하겐다즈는 공기를 적게 넣은 아이스크림이에요.",
      "그래서 같은 통에 원료가 더 들어가죠.",
      "회사가 하겐다즈의 값을 올린 까닭도 원료비였어요."],
     ["하겐다즈는 아이스크림의 공기 함량이 낮다"],
     "#하겐다즈 #아이스크림 #공기 #디저트"),
    ("밤마다 쿵쿵, 범인은 더 위에 있었다", True,
     ["밤마다 쿵쿵 소리가 났습니다.",
      "윗집에 올라가 따졌습니다.",
      "윗집은 자고 있었습니다.",
      "알고 보니 윗집의 윗집이었습니다.",
      "범인이 절구를 찧고 있었습니다.",
      "층간소음에 윗집을 의심한 저는 떡을 받았습니다."],
     [],
     "#윗집 #층간소음 #지어낸이야기 #병맛"),
    ("라면 봉지는 왜 은색일까", False,
     ["라면 봉지를 뜯으면 안쪽이 은색이에요.",
      "은색 막은 빛을 막아요.",
      "라면의 기름은 빛을 받으면 상하거든요.",
      "그래서 봉지에 얇은 알루미늄을 입혔어요.",
      "알루미늄은 공기도 막아 주죠."],
     ["라면 봉지 안쪽의 알루미늄은 빛과 산소를 차단한다"],
     "#라면 #봉지 #음식 #생활상식"),
    ("도로 밑에 뭐가 있길래 포트홀이 생길까?", False,
     ["도로에 갑자기 구멍이 생겨요.",
      "도로의 아스팔트 틈으로 물이 스며들어요.",
      "물이 얼면 틈이 벌어지죠.",
      "그 위를 차가 지나가면 아스팔트가 깨져요.",
      "이렇게 생긴 구멍이 ==포트홀==이에요.",
      "비 온 뒤에는 포트홀을 조심해야 해요."],
     ["포트홀은 아스팔트에 스민 물이 얼었다 녹으며 생긴다"],
     "#도로 #포트홀 #아스팔트 #교통"),
    ("소주병은 왜 다 초록색이었을까?", False,
     ["소주병은 원래 초록이 아니었어요.",
      "예전 소주병은 투명하거나 파랬거든요.",
      "그런데 한 회사가 초록 병을 내놓았죠.",
      "그 소주가 잘 팔리자 다른 회사도 따라 했어요.",
      "병을 같이 쓰면 다시 씻어 쓰기 쉬웠어요."],
     ["소주병은 재사용을 위해 규격을 통일했다"],
     "#소주병 #술 #생활상식 #궁금증"),
]

# 조사·서술어가 붙어 나오던 낱말들
BROKEN = ("강아지는", "밥을", "밥그릇에서", "안먹고", "주유기는", "기름이", "가득", "알고", "댓글에서는", "링크를", "클릭하지", "하겐다즈는",
          "그렇게", "비쌀까요", "밤마다", "범인은", "위에", "봉지는", "은색일까", "밑에", "뭐가", "있길래", "소주병은", "초록색이었을까")


def _sf(title: str, scenes=(), claims=(), absurd_story: bool = False, **research) -> models.Shortform:
    research["claims"] = [{"id": f"c{i}", "text": text, "color": "green", "used": True} for i, text in enumerate(claims)]
    if absurd_story:
        research["mood"] = "absurd"
    return models.Shortform(title=title, topic=title, seed="", research=research,
                            scenes=[{"n": i, "text": text, "claim_ids": []} for i, text in enumerate(scenes, start=1)])


@pytest.fixture(autouse=True)
def _no_ai(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("해시태그를 만들 때는 AI를 부르지 않는다")

    monkeypatch.setattr(claude_code, "run_text", refuse)


@pytest.mark.parametrize(("title", "absurd_story", "scenes", "claims", "expected"), CASES)
def test_tags_from_saved_text(title, absurd_story, scenes, claims, expected):
    assert " ".join(description.hashtags(_sf(title, scenes, claims, absurd_story))) == expected


@pytest.mark.parametrize(("title", "absurd_story", "scenes", "claims", "expected"), CASES)
def test_title_only_has_no_particles_or_predicates(title, absurd_story, scenes, claims, expected):
    found = description.hashtags(_sf(title, absurd_story=absurd_story))
    assert 3 <= len(found) <= 5 and not {t.lstrip("#") for t in found} & set(BROKEN)


def test_words_that_look_like_they_end_in_particles_are_not_cut():
    """도로의 '로', 라면의 '면', 고양이의 '이'."""
    scenes = ["도로에 물이 고여요.", "도로의 틈이 벌어져요.", "고양이가 다가가요. 고양이는 물을 피해요.", "라면에 물을 부어요. 라면의 면이 풀려요.",
              "올라가서 올라도 보고 사라지는 것과 사라지도록 먹는 법을 먹을 때까지 똑같이 똑같은 높이로."]
    found = tags.nouns(["도로와 고양이와 라면"], scenes)
    assert found[:3] == ["도로", "고양이", "라면"]
    assert not set(tags.nouns([], scenes)) & {"도", "고양", "라", "올라", "사라지", "똑같"}


def test_unsure_words_are_left_out():
    assert tags.nouns(["구름은 왜 떠 있을까"], ["구름은 가벼워 보여요."]) == []
    assert description.hashtags(_sf("구름은 왜 떠 있을까")) == ["#생활상식", "#궁금증", "#상식", "#잡학"]


def test_tags_from_the_script_answer_come_first():
    sf = _sf("구름은 왜 떠 있을까", story={"tags": ["구름", "#날씨 상식", "구름", "하늘", "기상", "비", "1234"]})
    assert description.hashtags(sf) == ["#구름", "#날씨상식", "#하늘", "#기상"]
    short = _sf("구름은 왜 떠 있을까", story={"tags": ["구름"]})
    assert description.hashtags(short) == ["#구름", "#생활상식", "#궁금증", "#상식"]


@pytest.mark.parametrize("bad", [None, "", "#구름 #하늘", 3, {"a": 1}, [], [None, 3, ""], ["구름은 왜 떠 있을까요", "1234", "이유"]])
def test_bad_answer_falls_back_to_rules(bad):
    sf = _sf("주유기는 어떻게 멈출까", story={"tags": bad})
    assert description.hashtags(sf)[:2] == ["#주유기", "#주유소"]
    assert stories.read({"tags": bad}, set(), "첫마디")["tags"] == []


def test_absurd_story_never_gets_real_names():
    sf = _sf("윗집의 비밀", absurd_story=True, story={"tags": ["트럼프", "층간소음", "윗집", "웃긴영상"]})
    assert description.hashtags(sf) == ["#층간소음", "#윗집", "#웃긴영상", "#지어낸이야기"]


def test_partial_rewrite_keeps_a_skeleton_tag_list():
    first = {"tags": ["앞"], "scenes": [{"text": "가"}, {"text": "나"}]}
    second = {"tags": ["뒤"], "scenes": [{"text": "가"}, {"text": "다"}]}
    assert reviews.put_back(first, second, {2}, 2)["tags"] == ["앞"]
    assert reviews.put_back(first, second, None, 2)["tags"] == ["뒤"]


RESEARCH = {"claims": [{"id": "c1", "text": "가"}, {"id": "c2", "text": "나"}]}


@pytest.mark.parametrize("given", [["다리", "건축", "상식", "교통"], "틀린 답", None])
def test_script_call_count_does_not_change(given):
    def run(extra: dict) -> tuple[int, dict]:
        asked = []

        def ask(prompt):
            asked.append(prompt)
            return json.dumps({**json.loads(writer.fake_script("다리", RESEARCH)), **extra}, ensure_ascii=False)

        _, story = writer.write_story("다리", "다리의 비밀", RESEARCH, 12, 16, ask=ask)
        assert "tags에 올릴 때 붙일 말" in asked[0]
        return len(asked), story

    plain_count, plain_story = run({})
    count, story = run({} if given is None else {"tags": given})
    assert count == plain_count and plain_story["tags"] == []
    assert story["tags"] == (given if isinstance(given, list) else [])


def test_absurd_script_call_count_does_not_change():
    def run(extra: dict) -> tuple[int, dict]:
        asked = []

        def ask(prompt):
            asked.append(prompt)
            return json.dumps({**absurd.fake_answer("알람"), **extra}, ensure_ascii=False)

        _, story = absurd.write_story("알람", "알람 마흔 개", ask=ask)
        return len(asked), story

    plain_count, plain_story = run({})
    count, story = run({"tags": ["알람", "늦잠"]})
    assert count == plain_count and plain_story["tags"] == [] and story["tags"] == ["알람", "늦잠"]


# 제야의 종 편(#294)
BELL_TITLE = "제야의 종소리는 언제부터 시작된 걸까?"
BELL = ["자정에 울리는 보신각 종, 원래는 ==새해 종==이 아니었습니다.",
        "이 종으로 새해를 알리기 시작한 건 ==1953년==이에요.",
        "그전에는 조선 시대에 서울 성문을 여닫는 시간을 알리던 종이었죠.",
        "왜 종이었냐면, 시각을 알리는 북소리는 모두에게 들리지 않았거든요.",
        "그래서 통행금지를 알릴 땐 종을 쳤습니다. 밤에 28번, 새벽에 33번.",
        "28번은 이제 나오지 마라, 33번은 이제 나와도 된다는 뜻이었죠.",
        "그러다 1953년부터, 이 종이 새해가 온 것도 알리게 됩니다.",
        "그래서 지금 자정에 치는 ==33번==도, 그 새벽 종에서 이어진 거예요.",
        "하루를 열던 종이 한 해를 여는 종이 된 거죠. 자정에 33번, 세어 보세요."]


@pytest.mark.parametrize("story", [None, {"tags": ["종소리", "새해", "시대"]}])
def test_title_phrase_and_name_come_first(story):
    claims = ["조선 시대에는 시간을 종으로 알렸다", "하루의 시작과 끝을 알리던 시대의 종이다"]
    found = description.hashtags(_sf(BELL_TITLE, BELL, claims, **({"story": story} if story else {})))
    assert found[:2] == ["#제야의종소리", "#보신각"]
    assert not {"#시대", "#시간", "#지금", "#하루"} & set(found)


def test_loose_of_phrases_are_not_joined():
    assert tags.of_phrase(["우리의 밤은 왜 길까"], []) == []
    assert tags.of_phrase(["회의 시간은 왜 길까"], []) == []


def test_description_lines_read_alone():
    assert description.key_lines(_sf(BELL_TITLE, BELL)) == [
        "자정에 울리는 보신각 종, 원래는 새해 종이 아니었습니다.",
        "통행금지를 알릴 땐 종을 쳤습니다. 밤에 28번, 새벽에 33번.",
        "하루를 열던 종이 한 해를 여는 종이 된 거죠. 자정에 33번, 세어 보세요."]


def test_description_prefers_a_line_that_stands_alone():
    lines = ["다리는 흔들립니다.", "바람이 붑니다.", "그래서 흔들립니다.", "그 구멍으로 바람이 빠집니다.", "다음에 건널 때 보세요."]
    assert description.key_lines(_sf("다리", lines)) == ["다리는 흔들립니다.", "바람이 붑니다.", "다음에 건널 때 보세요."]


def test_description_gets_shorter_when_nothing_stands_alone():
    lines = ["다리는 흔들립니다.", "그러다 멈춥니다.", "이 구멍 때문이죠.", "그러자 조용해졌어요.", "다음에 건널 때 보세요."]
    assert description.key_lines(_sf("다리", lines)) == ["다리는 흔들립니다.", "다음에 건널 때 보세요."]
