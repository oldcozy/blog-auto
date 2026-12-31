"""숏폼 대본의 이야기 규칙(이슈 #142, 12-28 #159에서 구조를 바꿈): 첫마디로 뒤집고 → 왜 이상한지 → 막힘이 풀리면 그 때문에 새로 막히는
고비 두세 개 → 전체의 3분의 2를 지나 제목에 답하고 → 요즘 모습이나 쓸모 하나 → 첫 장면의 물건으로 짧은 맺음. 안 쓰는 사실은 버린다.

12-28 사용자(완성한 세 편을 보고): "주제를 풀어서 궁금증을 유발하는 방법이 많이 어색하다". 예전 규칙은 비밀을 두 번째 장면에서 다 말하고 원리만
이어 궁금증이 5초 만에 끝났다. 말투 규칙(12-24 사용자: 이어 말하기, 혼자 묻고 답하지 않기, 제 이름으로 부르기)은 그대로다.

- 지시문 조각: rules()(이야기·말투), ANSWER_FIELDS(답 형식). app/ai/shortform.build_script_prompt가 끼워 넣는다. 본보기는 EXAMPLES 둘 가운데
  이번 주제와 다른 물건의 것(example_for): 같은 물건이면 문장을 그대로 베낀다.
- 답 읽기: read() → 이야기 {hooks, hook, new_title(나열형 제목을 좁힌 것, 사람이 고른다), title_question, answer, expect, turns: [{stuck, solved, then}], drop: [{id, why}], chosen(사용자가 정한
  첫마디), warnings}. research["story"]에 저장한다(다시 조사하면 research와 같이 새로 바뀐다). 장면마다 part(PARTS)와 visual.change도.
  #159 전 이야기는 question·answer·thread·useful이고 part는 OLD_PARTS도 있다. 읽기만 하고 고치지 않는다.
- 코드 검사: problems()(두 번째 답도 어기면 warnings로 남김), asks()(한 번만 되묻고 남기지 않음). 제목에 답했는지 같은 뜻은 다른 Claude가
  본다(app/ai/story_review.py).
사실·화면·강조 색 규칙은 shortform.py에 그대로 있다. 이 파일은 shortform.py를 불러오지 않는다(서로 물리지 않게).
"""

import re
from dataclasses import dataclass

from app.ai import plain_words
from app.clips.scenes import plain_text
from app.shortform import tags as hashtags

PARTS = ("시작", "의문", "고비", "답", "지금", "맺음")
OLD_PARTS = ("비밀", "원리", "정리", "쓸모")  # #159 전 대본에 저장된 자리(그대로 열리고 렌더된다). 새 대본에는 쓰지 않는다
REVEAL_FIRST = '  reveal을 달 장면은 part가 "고비"나 "답"인 장면 가운데 막힌 이유나 답이 눈으로 드러나는 곳에서 먼저 고릅니다. 첫 장면은 그다음입니다.'  # 대본 지시문의 REVEAL_GUIDE 바로 뒤
HOOKS = 5
HOOK_MAX = 48  # 첫마디 = 장면 하나. shortform.SCENE_TEXT_MAX와 같은 값(시험으로 고정)
SCENES = (12, 14)  # 바라는 장면 수. limits.SCENES_TARGET이 위쪽과 같다(시험으로 고정)
SECONDS = (40, 55)  # 바라는 길이(초). limits.TARGET_SECONDS가 위쪽과 같다(시험으로 고정)
SECONDS_SLACK = 0.05  # 길이는 어림이라 이만큼은 봐준다
FIRST_SYLLABLES = 19  # 장면 1은 3.5초 이하(이슈 #147): 목소리를 초당 5.5음절로 맞춘 뒤의 길이
QUESTIONS_MAX = 1  # 묻는 문장은 한 편에 한 번까지(첫마디 포함)
GEODEUNYO_MAX = 2  # "~거든요"는 한 편에 두 번까지
EXPLAIN_MAX = 1  # "~때문입니다·~위해서입니다·~라고 합니다" 같은 설명문 말끝
SAME_ENDING = 3  # 같은 말끝이 이만큼 이어지면 문제
HEDGE_MAX = 2  # "~수 있습니다·~지도 모릅니다" 같은 누그러뜨린 말은 한 편에 두 번까지(사실이 그렇게 말한 것은 세지 않는다). 답 장면에는 쓰지 않는다
TURNS = (2, 3)  # 고비 수
ANSWER_AFTER = 0.6  # 답은 전체(초)의 이만큼을 지나서 끝나야 한다(지시문은 3분의 2)
TAIL_MAX = 0.25  # 답이 끝난 뒤가 전체에서 차지하는 몫
LINE_MAX = 200  # title_question·answer 같은 한 줄의 글자 수
CHANGE_MAX = 200  # visual.change 글자 수
TITLE_MAX = 60  # 좁힌 제목(new_title) 글자 수
# 고른 첫마디를 대본 모델에 넘기는 options 이름(shortform/rewrite.writer_options가 다시 쓰는 동안만 넣는다)
HOOK_KEY = "hook"
HOOK_WARNING = "첫 장면이 첫마디와 달라요"
# "꼭 넣을 이야기"(shortforms.options): 사용자가 적은 말. 조사와 대본 지시문에 같이 들어가고, 지울 때까지 남는다
WISH_KEY = "wish"
WISH_MAX = 300


# ---------- 지시문 ----------

def _hook_rule(opening: str, hook: str) -> str:
    if opening or hook:
        where = "장면 1" if opening else "시작 장면"  # 고정 첫마디는 나누지 않는다(사실 대조가 한 장면 안에서만 그 말을 뺀다)
        return (f"- hook: 첫마디는 이미 정해졌습니다. 정확히 \"{opening or hook}\"입니다. 한 글자도 바꾸지 않고 hook과 {where}에 그대로 씁니다.\n"
                "  hooks는 빈 목록으로 둡니다. title_question·turns와 장면 차례는 이 첫마디에 맞춰 새로 짭니다.")
    return f"""- hooks: 첫마디 후보 다섯 개를 쓰고 가장 센 것을 hook으로 고릅니다. 하나하나 띄어쓰기 포함 {HOOK_MAX}자 이하입니다.
  좋은 첫마디 = 사람들이 당연하다고 여긴 것(이유·상태·쓰임)을 한 문장으로 부정하거나, 말이 안 되어 보이는 두 사실을 붙입니다.
  예: "활주로는 매끈하면 안 됩니다." 듣자마자 "어? 왜?"가 나와야 합니다.
  첫마디는 expect의 짐작을 깨면서 title_question과 **바로 이어져야** 합니다(제목이 값을 물으면 첫마디도 값이 그런 이유 쪽으로 당깁니다).
  한국에서 아무도 안 하는 짐작을 깨면 놀랍지 않습니다(예: "○○은 덴마크어가 아닙니다" ✕).
  답은 말하지 않습니다. 고른 hook의 첫 문장은 띄어쓰기 빼고 {FIRST_SYLLABLES}자 이하입니다.
  나쁜 첫마디: 누구나 아는 장면 묘사("~해 본 적 있죠?"), 그냥 질문("왜 ~할까요?"), 통계로 시작, 답을 말해 버림.
  부정은 사실 목록으로 뒷받침되어야 합니다. 목록이 조심스럽게 말한 것은 세게 바꾸지 말고, 또렷이 말할 수 있는 다른 사실로 후보를 만듭니다.
  hook은 단정해서 말할 수 있는 후보를 먼저 고릅니다("아이스크림은 절반이 공기일지도 모릅니다"보다 "같은 크기의 통인데 속에 든 양은 다릅니다")."""


@dataclass(frozen=True)
class Sample:
    """본보기 대본. own은 다른 주제로 옮겨 가면 안 되는 물건 낱말(app/ai/examples.leaked가 본다)."""
    title: str
    own: tuple[str, ...]
    turns: tuple[str, ...]
    scenes: tuple[tuple[str, str, str], ...]  # (part, 글, change)


# 이슈 #159의 시험 결과를 다듬은 것. 코드 검사에 하나도 걸리지 않아야 한다(시험으로 고정)
EXAMPLES = (
    Sample("소주병은 왜 다 초록색일까", ("소주", "초록병", "하늘색 병", "soju"), (
        "맑은 병들 틈에서 새 소주가 깨끗해 보여야 했다 → 초록 병을 골랐다 → 큰 인기를 끌자 경쟁사도 앞다퉈 따라 썼다",
        "여러 회사가 병을 쓰니 규격이 달라 빈 병을 골라내는 돈이 든다 → 흔하던 초록 병을 함께 쓰기로 했다 → 서로의 빈 병이 섞여 도는 사이가 됐다",
        "그 사이로 하늘색 병이 1억 병 넘게 섞여 들었다 → 한 곳이 반환을 거부했다 → 빈 병이 공장에 쌓였다",
    ), (
        ("시작", "소주병은 원래 초록색이 아니었습니다.", "식탁 위 초록 소주병 → 초록빛이 위에서부터 빠지며 투명한 병이 됨"),
        ("의문", "예전 소주는 투명하거나 옅은 하늘색 병에 담겨 팔렸는데,", "빈 나무 선반의 옛 가게 → 투명한 병과 하늘색 병이 하나씩 놓여 선반이 가득 참"),
        ("의문", "지금 식당 냉장고를 열면 초록병이 줄줄이 서 있죠.", "닫힌 채 김 서린 냉장고 → 문이 열리며 줄지어 선 초록병이 드러남"),
        ("고비", "1994년에 나온 새 소주는 맑은 병들 틈에서 깨끗해 보여야 했습니다.", "투명·하늘색 병만 빽빽한 흰 진열대 → 병들이 비켜서며 가운데 빈자리가 생김"),
        ("고비", "그래서 초록색 병을 골랐고, 이 소주가 큰 인기를 끌자", "초록병이 가득 든 상자 → 손들이 병을 집어 가 상자가 텅 빔"),
        ("고비", "경쟁 회사들도 앞다퉈 초록병을 쓰기 시작했습니다.", "투명한 병이 흐르는 공장 세 곳 → 줄마다 차례로 초록병으로 바뀜"),
        ("고비", "그런데 병 규격이 다르면 빈 병을 골라내 서로 바꾸느라 돈이 들죠.", "키와 굵기가 다른 빈 병이 뒤섞인 마당 → 회사별 상자로 갈리며 옆의 동전 더미가 줄어듦"),
        ("고비", "그래서 2009년, 흔하던 360mL 초록병을 함께 쓰기로 했습니다.", "탁자 위 제각각인 병들 → 하나씩 치워지고 똑같은 초록병만 나란히 남음"),
        ("고비", "그렇게 같이 쓰던 2019년, 한 회사가 옛 하늘색 병을 되살려 내놨고,", "창고 속 먼지 앉은 하늘색 병 → 먼지가 걷히며 반짝이는 새 병이 됨"),
        ("고비", "7개월 만에 1억 병 넘게 팔리자 빈 병이 경쟁사로 섞여 들었습니다.", "초록 빈 병만 실린 트럭 짐칸 → 하늘색 빈 병이 사이사이 끼어듦"),
        ("고비", "한 곳이 반환을 거부해 350만 병 넘게 쌓였다는 보도도 나왔죠.", "텅 빈 공장 마당 → 하늘색 빈 병 상자가 지붕 높이까지 차오름"),
        ("답", "깨끗해 보이려던 초록을 따라 쓰고 나눠 쓰다, 모두 초록이 된 겁니다.", "초록병 하나와 투명한 병 여럿 → 초록이 옆 병으로 번져 모두 초록이 됨"),
        ("지금", "그런데 2022년엔 그 경쟁사마저 투명한 병 소주를 내놓았고,", "초록병만 지나가는 밝은 공장 줄 → 투명한 병이 뒤따라 나와 줄을 채움"),
        ("맺음", "초록병 옆자리에 맑은 병이 다시 섰습니다.", "저녁 식탁에 초록병 하나만 있음 → 투명한 병이 그 옆에 놓여 둘이 나란히 섬"),
    )),
    Sample("도로 밑에 뭐가 있길래 땅이 꺼질까", ("땅꺼짐", "하수관", "sinkhole", "sewer"), (
        "트럭 무게가 바퀴 밑으로 쏠린다 → 여러 층을 깔아 나눠 받는다 → 그 층을 맨 밑에서 받치는 흙은 물에 약하다",
        "금으로 스며든 물이 흙을 깎아 낸다 → 겉에서 흘려보내고 속에 물 빼는 층을 둔다 → 땅속에 따로 있는 물길이 남는다",
    ), (
        ("시작", "트럭이 달리는 도로도 속이 빌 수 있습니다.", "옆면이 잘린 도로의 꽉 찬 흙 → 흙 한가운데 검은 빈 곳이 생김"),
        ("의문", "그 무거운 차를 매일 받치는 도로가, 어느 날 푹 꺼지기도 하거든요.", "해 질 녘 평평한 차로 → 둥글게 내려앉은 구덩이가 됨"),
        ("고비", "트럭이 지나가면 바퀴 밑으로 그 무게가 고스란히 내려옵니다.", "둥근 타이어 → 바닥에 눌려 납작해지고 붉은 힘 표시가 아래로 뻗음"),
        ("고비", "그래서 아스팔트 밑에 부순 돌 같은 층을 겹겹이 깔아 나눠 받죠.", "한 줄로 좁게 꽂히던 붉은 힘 → 돌층이 깔릴 때마다 넓게 퍼지며 옅어짐"),
        ("고비", "문제는 그 층들을 맨 밑에서 받치는 게 결국 흙이라는 겁니다.", "겹겹이 쌓인 층 → 층들이 들리며 밑에 깔린 갈색 흙바닥이 드러남"),
        ("고비", "작은 금 하나로 스며든 빗물이 그 흙을 깎아 낼 수 있습니다.", "비 오는 밤 노면의 마른 틈 → 물이 타고 내려가 아래 흙이 움푹 파임"),
        ("고비", "그래서 빗물은 겉에서 흘려보내고, 속에 물 빼는 층을 두기도 하죠.", "물이 고인 노면과 젖은 돌층 → 물이 길가와 배수층으로 빠져 둘 다 마름"),
        ("고비", "그런데 이렇게 위쪽 물을 챙겨도, 땅속에는 물길이 또 있습니다.", "아무것도 안 보이는 깜깜한 흙 속 → 푸른 물이 흐르는 관 한 줄기가 환하게 드러남"),
        ("고비", "상수도, 하수도에 전기, 가스, 통신 관까지 도로 밑을 지나가죠.", "위에서 본 회색 아스팔트 → 투명해지며 색색의 관이 한 줄씩 켜짐"),
        ("답", "2020~2024년 전국 땅꺼짐 867건의 원인을 들여다보니,", "하얀 지도에 흩어진 점들 → 점들이 모여 원인별 막대로 쌓임"),
        ("답", "가장 많은 394건이 무거운 차가 아니라 망가진 하수관 탓이었습니다.", "흙 속 멀쩡한 하수관 → 금이 벌어지며 깨져 물이 새어 나옴"),
        ("지금", "그래서 땅속을 전파로 비춰 빈 곳을 찾지만, 깊은 곳까지는 못 보죠.", "새까만 탐사 화면 → 얕은 빈 곳만 밝게 나타나고 아래쪽은 까맣게 남음"),
        ("맺음", "그 위로 트럭은 오늘도 아무것도 모른 채 달려갑니다.", "화면 앞에 크게 선 트럭 → 멀리 작은 점이 되고 빈 도로만 남음"),
    )),
)


def example_for(topic: str) -> Sample:
    """이번 주제와 다른 물건의 본보기."""
    return next((one for one in EXAMPLES if not any(word in str(topic or "").lower() for word in one.own)), EXAMPLES[0])


def wish_of(options: dict | None) -> str:
    return " ".join(str((options or {}).get(WISH_KEY) or "").split())[:WISH_MAX]


def _wish_rule(wish: str) -> str:
    if not wish:
        return ""
    return f"""
[꼭 넣을 이야기] 사용자가 이 편에 꼭 넣어 달라고 한 것입니다: "{wish}"
- 말한 자리(예: 끝에)가 있으면 그 자리에, 없으면 가장 잘 이어지는 고비나 "지금"에 넣습니다. 여기에 필요한 사실은 drop에 넣지 않습니다.
- 사실 목록으로 뒷받침되는 만큼만 말합니다. 목록에 없으면 지어내지 말고 뺀 뒤 fixed에 "꼭 넣을 이야기: 사실이 없어 뺐음"이라고 적습니다.
"""


def rules(scenes_target: int, scenes_max: int, scene_max: int, seconds_low: int, seconds: int, opening: str = "", hook: str = "",
          closing: str = "", topic: str = "", wish: str = "") -> str:
    """대본 지시문의 이야기·말투 부분. opening(사용자가 정한 고정 첫마디)이 hook(화면에서 고른 첫마디)보다 먼저다.
    topic(주제와 제목)으로 본보기를 고른다."""
    ending = f"\n- 마지막 장면 글은 정확히 \"{closing}\"로 끝냅니다." if closing else ""
    sample = example_for(topic)
    turns = "\n".join(f"고비 {n}: {turn}" for n, turn in enumerate(sample.turns, start=1))
    example = "\n".join(f"{n} [{part}] {text} || {change}" for n, (part, text, change) in enumerate(sample.scenes, start=1))
    return f"""[1단계: 이야기 뼈대부터 정합니다] 목표는 궁금증이 끝까지 이어지는 것입니다: 막힘 → 풀림 → 그 때문에 새로 막힘.
- new_title: [제목]이 "무엇이 있나·어떤 종류가 있나"처럼 늘어놓게 만드는 제목일 때만, 이야기가 끌고 갈 질문 하나로 좁힌 제목을 {TITLE_MAX}자 안으로
  적습니다("도로 밑에는 뭐가 있을까" → "도로 밑에 뭐가 있길래 땅이 꺼질까?"). 왜·어떻게를 묻는 제목이면 비웁니다. 새 숫자는 넣지 않습니다.
- title_question: [제목](new_title을 적었으면 그 제목)이 던진 질문 하나. 제목을 읽은 사람이 알고 싶어 하는 바로 그것입니다.
- answer: title_question에 곧바로 답하는 한 문장. "왜 비싼가"가 질문이면 답에 값 이야기가 들어가야 합니다. 옆길 답은 틀린 답입니다.
  답의 "그래서·때문에"는 사실 목록이 직접 말한 것이어야 합니다. 직접 말하지 않은 이유는 겹겹이 누그러뜨리지 말고, 사실이 말하는 데까지만 또렷하게
  말해 나란히 놓습니다(예: "같은 한 통에 원료가 더 들어갑니다." + "회사가 값을 올리며 댄 이유도 원료비였죠."). "한몫합니다" 정도는 괜찮습니다.
  목록만으로 다 답할 수 없으면 아는 데까지만 답합니다.
- expect: 보는 사람이 당연히 그럴 거라 여기는 답(빗나간 짐작). 이야기는 이 짐작이 깨지는 데서 움직입니다.
  **한국의 보통 사람이 정말 할 법한 짐작**만 적습니다. 한국에 그렇게 여기는 사람이 거의 없는 것(외국에서만 통하는 상식)은 짐작이 아닙니다.
- turns: 고비 {TURNS[0]}~{TURNS[1]}개. 고비 하나 = {{stuck: 막힌 일(누가·무엇이 곤란한가), solved: 풀린 방법, then: 그 때문에 새로 생긴 일}}.
  앞 고비가 풀린 바로 그 이유로 다음 고비가 생겨야 합니다(앞의 then이 다음의 stuck). 장면을 서로 바꿔 놓아도 말이 되면 나열입니다. 다시 짭니다.
  이름·종류·층을 차례로 소개하는 것도 나열입니다. 가장 큰 문제가 뒤에 묻히지 않게 일찍 꺼냅니다.
- drop: 사실마다 "이 사실이 없으면 고비나 답을 이해 못 하는가"를 묻습니다. 아니면 drop에 이유와 함께 넣고 쓰지 않습니다.
  사실을 다 쓰는 것은 잘못입니다. 이야기와 상관없는 숫자·규정·나라 이야기는 정확해도 버립니다. 목록 순서도 따르지 않습니다.
{_hook_rule(opening, hook)}
{_wish_rule(wish)}
[2단계: 차례] 장면마다 part에 {'·'.join(PARTS)} 중 하나를 적습니다. 이 차례를 지킵니다.
1. 시작({'장면 1' if opening else '장면 1, 그림을 둘로 나누면 장면 1·2'}): hook 그대로만. 당연한 것을 뒤집되 답은 말하지 않습니다. 앞뒤 설명을 붙이지 않습니다.
   장면 1은 소리 내어 3초 안팎(띄어쓰기 빼고 {FIRST_SYLLABLES}자 이하)입니다. 첫 문장을 짧게 쓰고{'' if opening else ', hook이 두 문장이면 문장 사이에서 장면 1과 2로 나눕니다'}.
2. 의문(한두 장면): 첫마디가 왜 이상한지, 보는 사람이 아는 것과 부딪히게 합니다. 묻지 말고 어긋난 두 사실을 붙여 "그럼 왜?"가 저절로 나오게 합니다.
3. 고비(여섯~여덟 장면): turns 차례대로, 고비 하나에 두세 장면. 작은 답은 빨리 주되, 답을 준 바로 그 장면이나 다음 장면에서 새로 막힌 일을 꺼냅니다.
   처지는 장면(앞 말을 되풀이하거나 다음 장면으로 넘기기만 하는 장면)은 옆 장면과 합칩니다.
4. 답(한두 장면): 전체의 3분의 2를 지나서. title_question에 그대로 답하고, 첫마디와 맞물리게 합니다. 그 전에는 답을 다 말하지 않습니다.
5. 지금(한두 장면): 답을 알고 나면 달리 보이는 요즘 모습이나 예외, 또는 주제와 바로 이어지는 쓸모 하나. 답과 상관없는 생활 정보는 넣지 않습니다.
6. 맺음(한 장면): 짧게. 첫 장면의 물건으로 돌아옵니다. 요약·훈계·"다음에 볼 때 살펴보세요"는 쓰지 않습니다.
- 답이 끝난 뒤(지금·맺음)는 전체의 4분의 1을 넘지 않습니다.
- 듣자마자 크기가 느껴지는 개수·기간(1억 병, 7개월 만에, 350만 병)은 이야기를 세게 만드는 숫자입니다. "많이·잔뜩"으로 바꾸지 말고 그대로 씁니다.
- 비율이나 낯선 단위처럼 그것만 들어서는 많은지 적은지 알 수 없는 값은 견줄 사실을 나란히 붙입니다("20%"라면 보통 것은 몇 %인지). 견줄 사실이
  없으면 그 값이 무슨 뜻인지 쉬운 말로 풀어 줍니다.
- 서로 어긋나 보이는 사실(된다/안 된다)을 이유 없이 나란히 놓지 않습니다.

[3단계: 문장]
- 옆 사람에게 재미난 이야기를 들려주듯 자연스럽게 씁니다. 앞뒤 문장이 "그래서·그런데·그러자·문제는·덕분에"로 이어져, 소리 내어 읽었을 때 끊기지
  않아야 합니다. 한 문장이 두 장면에 걸쳐도 됩니다("이 소주가 큰 인기를 끌자" → "경쟁 회사들도 …"). 토막 문장을 연달아 쓰지 않습니다.
- 주어는 되도록 사람·물건입니다(회사가, 병이, 물이). "~하기 위해서입니다", "~때문입니다", "~라고 합니다" 같은 설명문 말끝은 한 편에 {EXPLAIN_MAX}번까지입니다.
- 묻는 문장은 한 편에 많아야 {QUESTIONS_MAX}번입니다(첫마디 포함). 혼자 묻고 바로 답하지 않습니다("그 힘은 어디서 올까요? 바로 기름입니다" ✕).
- 물건은 끝까지 제 이름으로 부릅니다. 비유는 한 편에 많아야 한 번이고, 그 뒤에는 다시 제 이름을 씁니다(구멍을 계속 "빨대"라고 부르지 않습니다).
  비유와 누구나 아는 일상 장면은 새 사실처럼 말하지 않습니다. 실험은 사실 목록에 나온 것까지만 말합니다.
{plain_words.RULE}
- 어려운 말(벤투리 효과, 다이어프램 등)은 쓰지 않고 쉬운 말로 풉니다(좁은 길을 지나며 끌어당긴다, 얇은 막).
- "~일지도 모릅니다·~로 볼 수 있습니다·~수 있습니다"처럼 누그러뜨린 말은 한 편에 많아야 {HEDGE_MAX}번이고, 답 장면에는 쓰지 않습니다. 사실 자체가
  "~수 있다"면 그 말투를 지키고, 이 수에 넣지 않습니다.
- 조사한 사실보다 세게 말하지 않습니다(사실이 "망가질 수 있다"면 "망가집니다" ✕, "망가뜨릴 수 있습니다" ○).
- "~거든요"는 한 편에 {GEODEUNYO_MAX}번까지, 같은 말끝을 세 장면 잇지 않습니다. "비밀은 바로", "사실은", "놀랍게도", "여러분", "참고로", "또한",
  "결국 ~인 셈이죠"는 쓰지 않습니다.
- 전체 길이는 {seconds_low}~{seconds}초(공백 빼고 {seconds_low * 7}~{seconds * 7}자)입니다. 350자 안팎이 알맞습니다. 짧다고 사실을 채워 넣지 않습니다.
- 장면 {SCENES[0]}~{scenes_target}개(많아도 {scenes_max}개), 장면마다 띄어쓰기 포함 18~40자({scene_max}자 이하). 마지막 장면은 문장 끝(다·요·죠)으로 끝냅니다.{ending}

[본보기] 제목 "{sample.title}"의 대본입니다(번호 [part] 글 || change). 짜임과 말투만 따르고, 문장·사실은 베끼지 않습니다(이 대본의 내용은 사실 목록이 아닙니다).
{turns}
{example}

[4단계: 처음 듣는 사람 귀로 다시 읽기]
초안을 소리 내어 읽듯 훑고 (가) 제목의 질문에 answer가 곧바로 답하는지 (나) 장면을 바꿔 놓아도 말이 되는 나열이 있는지 (다) 앞 장면과 말이
안 이어지거나 혼자 묻고 답한 곳 (라) 사실보다 세게 말한 곳, 뜻을 알 수 없는 비율·단위, 답을 흐리게 말한 곳을 봅니다. 그리고 장면마다 "여기서 넘기고 싶은가"를 따져 약한 두세
장면을 새로 씁니다. 고친 것을 scenes에 넣고, 무엇을 고쳤는지 fixed에 짧게 적습니다."""


ANSWER_FIELDS = ('"new_title": "", "title_question": "", "answer": "", "expect": "", "turns": [{"stuck": "", "solved": "", "then": ""}], '
                 '"hooks": ["", "", "", "", ""], "hook": "", "drop": ["c3: 버린 이유"], "fixed": ["고친 것"]')

# 사실 확인(shortform.build_check_prompt)에 넣는 줄: 이야기 규칙이 해석·비유를 늘리므로 그 문장도 본다
CHECK_RULE = """   해석하거나 빗댄 문장과 첫마디(장면 1)도 봅니다: 사실보다 단정한 문장("~수 있다"인 사실을 "~다"로, "~지도 모른다"를 "~다"로),
   사실 목록에 없는 원인·결과를 만든 문장, 사실 목록에 근거가 없는 권유·주의("~하세요", "~하면 망가집니다")를 적습니다. 알기 쉽게 하려는 일상 비유 자체("빨대처럼")와
   "다음에 볼 때 한번 살펴보세요" 같은 가벼운 맺음말은 문제 삼지 않습니다."""


# ---------- 답 읽기 ----------

def line(value, limit: int = LINE_MAX) -> str:
    return " ".join(plain_text(str(value or "")).split())[:limit] if isinstance(value, (str, int, float)) else ""


def clean_hook(value) -> str:
    """첫마디 한 줄: 강조·끊는 표시와 겹친 띄어쓰기를 뺀다. 자르지 않는다(길면 부르는 쪽이 거절하거나 버린다)."""
    return line(value, 1000)


def _same(a: str, b: str) -> bool:
    """띄어쓰기·표시와 끝의 마침표만 다르면 같은 말로 본다."""
    def key(text: str) -> str:
        return "".join(plain_text(text).split()).rstrip(".")
    return key(a) == key(b)


def first_words(scenes: list[dict], hook) -> str:
    """대본의 첫마디. 보통 장면 1이고, 첫 문장을 두 그림(넓게 → 가까이)으로 나눠 장면 1·2를 이으면 hook이 될 때는 이은 말."""
    texts = [str(scene.get("text") or "").strip() for scene in scenes[:2]]
    joined = " ".join(texts)
    return joined if len(texts) == 2 and _same(joined, clean_hook(hook)) else texts[0]


_ID = re.compile(r"([A-Za-z]+)(\d+)")
_IDS = re.compile(r"\s*[A-Za-z]+\d+(?:\s*[,·~]\s*[A-Za-z]+\d+)*")  # 맨 앞에 이어 적은 번호만("c3 - c1과 겹침"의 c1은 까닭이다)


def _ids(head: str) -> list[str]:
    """"c3", "c4, c5", "c4~c6" → 번호들. 범위는 펼친다."""
    out: list[str] = []
    for part in re.split(r"[,·]", head):
        found = _ID.findall(part)
        if len(found) == 2 and "~" in part and found[0][0] == found[1][0]:
            out += [f"{found[0][0]}{n}" for n in range(int(found[0][1]), min(int(found[1][1]), int(found[0][1]) + 99) + 1)]
        else:
            out += ["".join(pair) for pair in found]
    return out


def _drops(raw, claim_ids: set[str]) -> list[dict]:
    """버린 사실 ["c3: 까닭", "c4, c5: 까닭"] → [{"id", "why"}]. 없는 번호는 버린다."""
    out: dict[str, str] = {}
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            head, why = str(item.get("id") or ""), line(item.get("why"))
        else:
            text = str(item or "")
            found = _IDS.match(text)
            head, why = (found.group(0), text[found.end():]) if found else ("", "")
            why = line(why).lstrip(":：-–— ")
        for cid in _ids(head):
            if cid in claim_ids:
                out.setdefault(cid, why)
    return [{"id": cid, "why": why} for cid, why in out.items()]


def _turns(raw) -> list[dict]:
    """고비 [{stuck, solved, then}]. 글로 온 것("막힌 일 → 풀린 방법 → 새로 생긴 일")도 읽는다."""
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            item = dict(zip(("stuck", "solved", "then"), re.split(r"\s*(?:→|->)\s*", line(item))))
        turn = {key: line(item.get(key)) for key in ("stuck", "solved", "then")}
        if turn["stuck"]:
            out.append(turn)
    return out[:TURNS[1] + 1]


_ONE_QUESTION = re.compile(r"왜|어떻게|어째서|이유|까닭|얼마|언제|누가")  # 이미 질문 하나를 던진 제목


def new_title(value, title: str) -> str:
    """나열형 제목을 좁힌 제목. 이미 질문 하나를 던진 제목이면 버린다(답에 맞춰 질문을 바꾸면 "제목에 답했는지"를 볼 수 없다)."""
    text = line(value, 1000)
    if not text or len(text) > TITLE_MAX or _same(text, title) or _ONE_QUESTION.search(title) or set(re.findall(r"\d+", text)) - set(re.findall(r"\d+", title)):
        return ""
    return text


def read(data: dict, claim_ids: set[str], first_text: str, fixed: str = "", title: str = "") -> dict:
    """대본 답에서 이야기 뼈대를 읽는다. 모자란 것은 빈 값(대본 자체를 버리지 않는다). fixed는 정해진 첫마디(고정 또는 고른 것)."""
    hooks: list[str] = []
    for item in data.get("hooks") if isinstance(data.get("hooks"), list) else []:
        hook = clean_hook(item)
        if hook and len(hook) <= HOOK_MAX and not any(_same(hook, other) for other in hooks):
            hooks.append(hook)
    hook = fixed or clean_hook(data.get("hook")) or clean_hook(first_text)
    if not fixed and hook and len(hook) <= HOOK_MAX and not any(_same(hook, other) for other in hooks):
        hooks.insert(0, hook)
    return {"hooks": hooks[:HOOKS], "hook": hook, "new_title": new_title(data.get("new_title"), title), **{key: line(data.get(key)) for key in ("title_question", "answer", "expect")},
            "turns": _turns(data.get("turns")),
            "drop": _drops(data.get("drop"), claim_ids), "chosen": bool(fixed), "warnings": [], "tags": hashtags.clean(data.get("tags"))}


def part_of(scene: dict) -> str:
    part = line(scene.get("part"), 20)
    return part if part in PARTS else ""


# ---------- 코드 검사 ----------

_TAIL = " \n\"'”’)」』.!…~"
_QUESTION = re.compile(r"(까요|[은는인던]가요|습니까|입니까)$")
_ENDINGS = ("거든요", "까요", "네요", "세요", "죠", "니다", "요", "다")  # 앞의 것부터 맞춰 본다
_BANNED = (("비밀은 바로", re.compile(r"비밀은 바로")), ("사실은", re.compile(r"(?:^|[.?!,]\s*|(?:그런데|하지만|근데|그리고)\s)사실은")),
           ("놀랍게도", re.compile(r"놀랍게도")), ("여러분", re.compile(r"여러분")),
           ("참고로", re.compile(r"(?<![가-힣])참고로")), ("또한", re.compile(r"(?<![가-힣])또한")),
           ("결국 ~인 셈이죠", re.compile(r"결국[^.?!]*(?<![가-힣])셈[이입인]")))


def is_question(text: str) -> bool:
    body = plain_text(text).rstrip(_TAIL)
    return body.endswith("?") or bool(_QUESTION.search(body))


_QUOTED = re.compile(r"\"[^\"]*\"|“[^”]*”|'[^']*'|‘[^’]*’")
_SELF_ASK = re.compile(r"(?<!볼)까요\?$|냐고요\?$|냐구요\?$")  # 혼자 묻는 말끝. "해 볼까요?"는 보는 사람에게 권하는 말


def sentences(text: str) -> list[str]:
    """문장으로 나눈다. 따옴표 안의 말은 남의 말이라 뺀다."""
    return [part.strip() for part in re.split(r"(?<=[.?!])\s+", _QUOTED.sub("", plain_text(text))) if part.strip(_TAIL)]


def answers_itself(text: str) -> bool:
    """"~까요? 바로 ~입니다"처럼 묻는 문장 바로 뒤에 묻지 않는 문장이 오는지. 보는 사람에게 묻는 말("~있나요? 그러면…")은 걸지 않는다."""
    parts = sentences(text)
    return any(_SELF_ASK.search(a) and not is_question(b) for a, b in zip(parts, parts[1:]))


_EXPLAIN = re.compile(r"(?:때문(?:입니다|이에요|이죠|이거든요)|위해서(?:입니다|예요|죠)|라고 (?:합니다|해요|하죠))$")  # 설명문 말끝

SIZE_HEADS = ("장면이", "길이가")  # size_problems 문장의 머리말


def size_problems(scenes: list[dict], seconds: tuple[float, float] = SECONDS) -> list[str]:
    """장면 수와 길이(장면의 seconds 합, 어림)."""
    out, total = [], sum(float(scene.get("seconds") or 0) for scene in scenes)
    if not SCENES[0] <= len(scenes) <= SCENES[1]:
        out.append(f"장면이 {len(scenes)}개예요({SCENES[0]}~{SCENES[1]}개)")
    if not seconds[0] * (1 - SECONDS_SLACK) <= total <= seconds[1] * (1 + SECONDS_SLACK):
        out.append(f"길이가 약 {total:.0f}초예요({seconds[0]:g}~{seconds[1]:g}초)")
    return out


def ending(text: str) -> str:
    """장면 글의 말끝 갈래("거든요"·"죠"·"니다" …). 문장으로 끝나지 않으면 빈 값(긴 글을 나눈 앞 조각)."""
    body = plain_text(text).rstrip(_TAIL + "?")
    if body.endswith("지요"):
        return "죠"
    return next((end for end in _ENDINGS if body.endswith(end)), "")


def style_problems(scenes: list[dict], fixed_first: bool = False) -> list[str]:
    """장면 글만 보고 아는 문제. fixed_first면(사용자가 정한 첫마디) 장면 1이 질문이어도 둔다."""
    texts = [plain_text(str(scene.get("text") or "")) for scene in scenes]
    out = []
    if texts and not fixed_first and is_question(texts[0]):
        out.append("첫 장면이 질문으로 끝나요")
    if (count := sum(is_question(part) for text in texts for part in sentences(text))) > QUESTIONS_MAX:
        out.append(f"묻는 문장이 {count}번 나와요({QUESTIONS_MAX}번까지)")
    alone = [str(n) for n, text in enumerate(texts, start=1) if answers_itself(text) and not (n == 1 and fixed_first)]
    if alone:
        out.append(f"장면 {', '.join(alone)}에서 혼자 묻고 바로 답해요")
    count = sum(text.count("거든요") for text in texts)
    if count > GEODEUNYO_MAX:
        out.append(f"\"~거든요\"가 {count}번 나와요({GEODEUNYO_MAX}번까지)")
    count = sum(bool(_EXPLAIN.search(part.rstrip(_TAIL))) for text in texts for part in sentences(text))
    if count > EXPLAIN_MAX:
        out.append(f"\"~때문입니다·~라고 합니다\" 같은 설명문 말끝이 {count}번 나와요({EXPLAIN_MAX}번까지)")
    ends = [ending(text) for text in texts]
    start = 0
    for i in range(1, len(ends) + 1):
        if i < len(ends) and ends[i] == ends[start]:
            continue
        if ends[start] and i - start >= SAME_ENDING:
            out.append(f"장면 {start + 1}~{i}의 말끝이 모두 \"~{ends[start]}\"예요")
        start = i
    for label, pattern in _BANNED:
        found = [str(n) for n, text in enumerate(texts, start=1) if pattern.search(text)]
        if found:
            out.append(f"장면 {', '.join(found)}에 \"{label}\"가 있어요")
    return out + word_problems(scenes, fixed_first)


def word_problems(scenes: list[dict], fixed_first: bool = False) -> list[str]:
    """글말(app/ai/plain_words)이 든 장면. fixed_first면 사용자가 정한 첫마디(장면 1)는 두고 본다."""
    found: dict[str, list[str]] = {}
    for n, scene in enumerate(scenes, start=1):
        if n == 1 and fixed_first:
            continue
        for word in plain_words.found(plain_text(str(scene.get("text") or "")), scene.get("names")):
            found.setdefault(word, []).append(str(n))
    return [f"장면 {', '.join(numbers)}에 {_word_note(word)}" for word, numbers in found.items()]


def _word_note(word: str) -> str:
    return f"글에서만 쓰는 말이 있어요: \"{word}\"(말할 때는 {plain_words.instead(word)})"


def line_word_problems(story: dict, fixed: str = "") -> list[str]:
    """첫마디 후보·첫마디·좁힌 제목에 든 글말. 정해진 첫마디(fixed)는 바꿀 수 없어 보지 않는다."""
    hooks = [] if fixed else [story["hook"], *story["hooks"]]
    out = []
    for label, texts in (("첫마디 후보에", hooks), ("좁힌 제목에", [story["new_title"]])):
        for word in dict.fromkeys(word for text in texts for word in plain_words.found(text)):
            out.append(f"{label} {_word_note(word)}")
    return out


_HEDGE = re.compile(r"지도? 모[르른릅를]|수(?:도|는)? 있|것 같|듯(?:합|해|하|싶)|로 보입니다|추정")
_SOFT_FACT = re.compile(r"수(?:도|는)? 있|모[르른릅]|추정|가능성|로 보[인입]|알려[져졌]")  # 사실이 스스로 누그러뜨려 말함


def hedges(scenes: list[dict], facts: dict[str, str] | None = None) -> dict[int, int]:
    """누그러뜨린 말 {장면 번호: 몇 번}. 그 장면이 기대는 사실(facts: 번호 → 글)이 스스로 그렇게 말한 장면은 뺀다."""
    out = {}
    for n, scene in enumerate(scenes, start=1):
        count = len(_HEDGE.findall(plain_text(str(scene.get("text") or ""))))
        if count and not any(_SOFT_FACT.search((facts or {}).get(cid, "")) for cid in scene.get("claim_ids") or []):
            out[n] = count
    return out


def _numbers(scenes: list[int]) -> str:
    return ", ".join(map(str, scenes))


def hedge_problems(scenes: list[dict], facts: dict[str, str] | None = None, fixed_first: bool = False) -> list[str]:
    """답을 흐리게 말하거나 누그러뜨린 말이 많으면. #159 짜임의 대본만 본다."""
    if not {str(scene.get("part") or "") for scene in scenes} <= set(PARTS):
        return []
    found = {n: count for n, count in hedges(scenes, facts).items() if not (n == 1 and fixed_first)}
    vague = [n for n in found if n in answer_scenes(scenes)]
    out = [f"장면 {_numbers(vague)}에서 답을 흐리게 말해요(\"~수 있습니다\" 같은 말 없이 사실이 말하는 데까지 또렷하게)"] if vague else []
    if (count := sum(found.values())) > HEDGE_MAX:
        out.append(f"장면 {_numbers(list(found))}에 누그러뜨린 말이 모두 {count}번 나와요({HEDGE_MAX}번까지)")
    return out


def timing_problems(scenes: list[dict], answers: list[int]) -> list[str]:
    """답이 놓인 자리(answers는 답하는 장면 번호, 1부터): 너무 일찍 다 나오거나 답 뒤가 길면. 시간은 장면의 seconds."""
    lengths = [float(scene.get("seconds") or 0) for scene in scenes]
    total, last = sum(lengths), max(answers, default=0)
    if not total or not 1 <= last <= len(scenes):
        return []
    done = sum(lengths[:last]) / total
    if done < ANSWER_AFTER:
        return [f"답이 너무 일찍 다 나와요(장면 {last}, 전체의 {done:.0%} 자리. {ANSWER_AFTER:.0%}를 지나서)"]
    if 1 - done > TAIL_MAX:
        return [f"답이 끝난 뒤가 전체의 {1 - done:.0%}예요({TAIL_MAX:.0%}까지)"]
    return []


def answer_scenes(scenes: list[dict]) -> list[int]:
    return [n for n, scene in enumerate(scenes, start=1) if part_of(scene) == "답"]


FLOW_HEADS = ("장면 차례가", "빠진 자리가", "답이 너무 일찍", "답이 끝난 뒤가")  # flow_problems 문장의 머리말


def flow_problems(scenes: list[dict]) -> list[str]:
    """part로 본 짜임. part가 하나라도 없거나 #159 전 자리면 보지 않는다(없는 것은 asks가 되묻는다)."""
    parts = [str(scene.get("part") or "") for scene in scenes]
    if not parts or not set(parts) <= set(PARTS):
        return []
    out = []
    order = [PARTS.index(part) for part in parts]
    if order != sorted(order):
        out.append(f"장면 차례가 {'→'.join(PARTS)}가 아니에요")
    missing = [part for part in PARTS if part not in parts]
    if missing:
        out.append(f"빠진 자리가 있어요({'·'.join(missing)})")
    return out + timing_problems(scenes, answer_scenes(scenes))


_CAMERA = re.compile(r"카메라|화면|시점|앵글|구도|초점|클로즈업|줌|패닝|틸트|확대|축소|당겨|당김|다가[가감간서]|물러[나난남서]|가까[이워]|멀[리어]|비[추춤]|"
                     r"훑|이동|(?:위|아래|옆|앞|뒤)에서$|천천히|서서히|점점|조금씩|점차|빠르게|더$|전체|넓게|좁게|크게|작게|보[이임]|^봄$|^본다$|잡[히힘음]")
_CAMERA_MOVES = re.compile(r"카메라[가는를]?\s.*(?:다가|물러|이동|비[추춤]|돌[아며]|당[겨김]|회전|훑|확대|축소|따라|내려|올라)")
_ENDS = re.compile(r"(?:에서|으로|까지|부터|이|가|은|는|을|를|에|의|로|도|만|과|와)$")


def _things(text: str) -> set[str]:
    """카메라 말을 뺀 낱말(조사 떼고 앞 두 글자)."""
    words = [re.sub(r"[^가-힣A-Za-z0-9]", "", word) for word in text.split()]
    kept = [word for word in words if word and not _CAMERA.search(word)]
    return {(_ENDS.sub("", word) if len(word) > 1 else word)[:2] for word in kept} - {""}


def clean_change(value) -> str:
    """visual.change 한 줄. 화살표 모양을 하나로."""
    return re.sub(r"\s*(?:→|->|=>|⇒|➜)\s*", " → ", line(value, CHANGE_MAX)).strip()


def change_problem(change: str) -> str:
    """"A → B" 꼴이 아니거나 카메라만 움직이면 그 까닭. 괜찮으면 빈 값."""
    before, arrow, after = change.partition(" → ")
    if not arrow or not before.strip() or not after.strip():
        return "\"A → B\" 꼴이 아님"
    known = _things(before)  # 조사를 떼다 한 글자가 된 말("도로" → "도")도 같은 말로 본다
    new = [one for one in _things(after) if not any(one.startswith(old) or old.startswith(one) for old in known)]
    return "" if new and not _CAMERA_MOVES.search(change) else "카메라만 움직이고 달라지는 것이 없음"


def change_asks(scenes: list[dict]) -> list[str]:
    found: dict[str, list[str]] = {}
    for n, scene in enumerate(scenes, start=1):
        why = change_problem(str((scene.get("visual") or {}).get("change") or ""))
        if why:
            found.setdefault(why, []).append(str(n))
    return [f"장면 {', '.join(numbers)}의 visual.change가 {why}(그 장면에서 눈앞의 무엇이 어떤 상태에서 어떤 상태로 바뀌는지 적을 것)"
            for why, numbers in found.items()]


def problems(scenes: list[dict], story: dict, first_text: str, fixed: str = "", facts: dict[str, str] | None = None) -> list[str]:
    """이야기 규칙을 어긴 곳(사람이 읽는 말). scenes는 맞춘 장면, first_text는 모델이 쓴 장면 1(맞추면서 첫마디를 끼워 넣기 전)."""
    out = [] if _same(first_text, story["hook"]) else [HOOK_WARNING]
    out += style_problems(scenes, fixed_first=bool(fixed)) + hedge_problems(scenes, facts, bool(fixed)) + flow_problems(scenes)
    out += line_word_problems(story, fixed)
    dropped = {item["id"] for item in story["drop"]}
    for n, scene in enumerate(scenes, start=1):
        used = [cid for cid in scene.get("claim_ids") or [] if cid in dropped]
        if used:
            out.append(f"장면 {n}이 버리기로 한 사실({', '.join(used)})을 써요")
    return out


def asks(scenes: list[dict], story: dict, claim_ids: set[str], fixed: str = "") -> list[str]:
    """한 번만 되묻는 것. 두 번째 답도 같으면 그대로 받고 경고도 남기지 않는다."""
    out = []
    if not fixed and len(story["hook"]) > HOOK_MAX:
        out.append(f"hook이 {len(story['hook'])}자임({HOOK_MAX}자 이하로)")
    if not fixed and len(story["hooks"]) < HOOKS:
        out.append(f"{HOOK_MAX}자 이하인 서로 다른 첫마디 후보(hooks)가 {len(story['hooks'])}개뿐임({HOOKS}개 필요)")
    if not fixed and _HEDGE.search(story["hook"]) and any(not _HEDGE.search(hook) for hook in story["hooks"]):
        out.append("hook이 누그러뜨린 말임(후보 가운데 단정해서 말할 수 있는 것을 고르고 장면 1도 그것으로)")
    if not all(part_of(scene) for scene in scenes):
        out.append(f"part({'·'.join(PARTS)})가 없는 장면이 있음")
    blank = [key for key in ("title_question", "answer") if not story[key]]
    if blank:
        out.append(f"{'·'.join(blank)}가 비었음")
    if not TURNS[0] <= len(story["turns"]) <= TURNS[1]:
        out.append(f"고비(turns)가 {len(story['turns'])}개임({TURNS[0]}~{TURNS[1]}개. 앞 고비가 풀린 이유로 다음 고비가 생기게)")
    out += change_asks(scenes)
    first = first_too_long(scenes, fixed)
    if first:
        out.append(first)
    used = {cid for scene in scenes for cid in scene.get("claim_ids") or []}
    if len(claim_ids) > 1 and claim_ids <= used:
        out.append("사실을 하나도 버리지 않고 다 썼음. 빼도 고비와 답을 이해할 수 있는 사실이 정말 없는지 다시 보고, 있으면 drop에 넣고 "
                   "그 장면을 뺄 것(정말 없으면 그대로 둬도 됨)")
    return out


def first_too_long(scenes: list[dict], fixed: str = "") -> str:
    """첫 장면이 3.5초를 넘을 글이면 되물을 말. 정해진 첫마디가 한 문장이면 줄일 수도 나눌 수도 없어 그대로 둔다."""
    text = plain_text(str(scenes[0].get("text") or "")) if scenes else ""
    count = sum(1 for char in text if char.isalnum())
    if count <= FIRST_SYLLABLES or (fixed and len(sentences(text)) < 2):
        return ""
    how = "문장 사이에서 장면 1과 2로 나눌 것" if len(sentences(text)) >= 2 else "첫마디를 짧게 줄일 것"
    return f"장면 1이 띄어쓰기 빼고 {count}자라 3.5초를 넘음({FIRST_SYLLABLES}자 이하로. {how})"


def finish(story: dict, scenes: list[dict], warnings: list[str]) -> dict:
    """저장할 이야기: 경고를 붙이고, 버린다면서 실제로는 쓴 사실은 버린 목록에서 뺀다(화면의 "버린 사실"이 거짓이 되지 않게)."""
    used = {cid for scene in scenes for cid in scene.get("claim_ids") or []}
    return {**story, "drop": [item for item in story["drop"] if item["id"] not in used], "warnings": warnings}


# ---------- 저장된 이야기 ----------

def of(research: dict | None) -> dict:
    story = (research or {}).get("story")
    return story if isinstance(story, dict) else {}


def keep_hooks(story: dict, before: dict) -> dict:
    """고른 첫마디로 다시 쓴 이야기에 예전 후보를 이어 준다(다른 후보로 또 바꿔 볼 수 있게)."""
    return {**story, "hooks": list(before.get("hooks") or []) or story["hooks"]}


# 글만 보고 아는 경고(style_problems·hedge_problems)의 꼴. 몇 번·몇까지는 규칙이 바뀌면 달라지므로 숫자는 보지 않는다
_FROM_TEXT = re.compile(r"첫 장면이 질문으로|묻는 문장이 |\"~거든요\"가 |\"~때문입니다·|장면 [\d, ~]+(?:에서 혼자 묻고|의 말끝이 모두|에 \"[^\"]+\"가 있어요|에서 답을 흐리게|에 누그러뜨린 말이|에 글에서만 쓰는 말)")


def refresh_warnings(story: dict, before: list[dict], after: list[dict], facts: dict[str, str] | None = None) -> dict:
    """사람이 문장을 고친 뒤: 글만 보고 아는 경고를 새로 셈하고, 나머지는 둔다(첫 장면을 고쳤으면 첫마디 경고는, 검토가 짚은 장면을
    고쳤으면 그 지적은 뺀다)."""
    chosen = bool(story.get("chosen"))
    shown = story.get("warnings") or []
    changed = {n for n, (a, b) in enumerate(zip(before, after), start=1) if a.get("text") != b.get("text")}
    reviewed = {item.get("text") for item in (story.get("review") or {}).get("items") or [] if changed & set(item.get("scenes") or [])}
    kept = [w for w in shown if not _FROM_TEXT.match(w) and w not in reviewed and w[:3] not in SIZE_HEADS and not w.startswith(FLOW_HEADS)]  # 길이는 목소리를 꽂으면 숫자가 달라져 머리말로 본다
    kinds = {w[:3] for w in size_problems(before)} - {w[:3] for w in shown}  # 처음부터 보이지 않던 길이·장면 수 문제(가짜 대본)는 글을 고쳐도 말하지 않는다
    size = [w for w in size_problems(after) if w[:3] not in kinds]
    if before and after and before[0].get("text") != after[0].get("text"):
        kept = [w for w in kept if w != HOOK_WARNING]
    return {**story, "warnings": kept + style_problems(after, chosen) + hedge_problems(after, facts, chosen) + flow_problems(after) + size}
