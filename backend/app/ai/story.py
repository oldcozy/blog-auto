"""숏폼 대본의 이야기 규칙(이슈 #142·#159, 12-31 #291에서 짜임을 바꿈): 한 편에 주인공 하나, 이야기 줄기 하나. 궁금한 물음(첫마디) → 15초 안쪽에 짧은 답 →
왜 그런지를 일어난 차례나 원인→결과 순서로 → 짧은 맺음. 맺음은 뼈대에서 먼저 정한다(그 일 때문에 지금 어떻게 됐는지, 앞에서 아직 말하지 않은 것). 줄기에 없는 사실은 버리고, 줄기가 짧으면 짧게 끝낸다.

12-31 사용자(제야의 종 편을 보고): "이해가 쉽지 않고 흐름이 뒤죽박죽인 느낌". #159 규칙은 답을 전체의 3분의 2 뒤로 미루고 고비 두세 개와
장면 12~14개를 채우게 해서, 답이 짧은 주제에서는 곁가지로 시대를 오갔다. 지금은 답을 먼저 주고 "왜 그런지"가 끝까지 끌고 간다.
말투 규칙(12-24 사용자: 이어 말하기, 혼자 묻고 답하지 않기, 제 이름으로 부르기)은 그대로다.

- 지시문 조각: rules()(이야기·말투), ANSWER_FIELDS(답 형식). app/ai/shortform.build_script_prompt가 끼워 넣는다. 본보기는 EXAMPLES 둘 가운데
  이번 주제와 다른 물건의 것(example_for): 같은 물건이면 문장을 그대로 베낀다.
- 답 읽기: read() → 이야기 {hooks, hook, new_title(나열형 제목을 좁힌 것, 사람이 고른다), lead(주인공), title_question, answer, expect, ending(맺음에서 할 말), steps: [왜 그런지를 잇는 일], drop: [{id, why}], chosen(사용자가 정한
  첫마디), forms({첫마디: 꼴}), warnings}. research["story"]에 저장한다(다시 조사하면 research와 같이 새로 바뀐다). 장면마다 part(PARTS)와 visual.change도.
  #291 전 이야기는 steps 대신 turns(고비)이고 part는 TURN_PARTS도, #159 전 것은 question·thread·useful이고 OLD_PARTS도 있다. 읽기만 하고 고치지 않는다.
- 코드 검사: problems()(두 번째 답도 어기면 warnings로 남김), asks()(한 번만 되묻고 남기지 않음). 제목에 답했는지, 앞 줄과 이어지는지 같은 뜻은
  다른 Claude가 본다(app/ai/story_review.py).
사실·화면·강조 색 규칙은 shortform.py에 그대로 있다. 이 파일은 shortform.py를 불러오지 않는다(서로 물리지 않게).
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.ai import plain_words
from app.clips.scenes import plain_text
from app.shortform import tags as hashtags

PARTS = ("시작", "답", "이유", "맺음")
TURN_PARTS = ("의문", "고비", "지금")  # #159~#291 대본에만 있는 자리(시작·답·맺음은 같다). 저장된 대본은 그대로 열린다
OLD_PARTS = ("비밀", "원리", "정리", "쓸모")  # #159 전 대본에 저장된 자리(그대로 열리고 렌더된다). 새 대본에는 쓰지 않는다
REVEAL_FIRST = '  reveal을 달 장면은 part가 "이유"이나 "답"인 장면 가운데 이유나 답이 눈으로 드러나는 곳에서 먼저 고릅니다. 첫 장면은 그다음입니다.'  # 대본 지시문의 REVEAL_GUIDE 바로 뒤
HOOKS = 5
HOOK_FORMS = ("물음", "숫자", "장면", "어긋남", "뒤집기")  # 첫마디의 꼴. 후보마다 하나씩 적게 한다
FORMS_MIN = 4  # 후보 다섯에 서로 다른 꼴이 이만큼은 있어야 한다(뒤집기가 안 맞는 주제에서는 한 꼴을 두 번 써도 된다)
ECHO = 0.9  # 첫마디 물음이 제목과 이만큼 같으면 되묻기로 본다
ECHO_WARNING = "첫 장면이 제목을 그대로 되물어요"
DENIALS_MAX = 2  # 첫마디 후보 가운데 "~가 아닙니다"처럼 부정으로 끝나는 것은 이만큼까지(이어 만들면 첫 줄이 다 똑같아진다)
HOOK_MAX = 48  # 첫마디 = 장면 하나. shortform.SCENE_TEXT_MAX와 같은 값(시험으로 고정)
SCENES = (6, 14)  # 바라는 장면 수: 줄기가 짧으면 짧게 끝낸다. limits.SCENES_MIN~SCENES_TARGET과 같다(시험으로 고정)
PASTED_SCENES = (SCENES[0], 16)  # 직접 써 붙인 대본(자리 없음)에 받는 줄 수와 같다(shortform/paste.scenes_range, 시험으로 고정)
SECONDS = (0, 55)  # 바라는 길이(초). 위쪽은 limits.TARGET_SECONDS와 같다(시험으로 고정)
SECONDS_SLACK = 0.05  # 길이는 어림이라 이만큼은 봐준다
FIRST_SYLLABLES = 19  # 장면 1은 3.5초 이하(이슈 #147): 목소리를 초당 5.5음절로 맞춘 뒤의 길이
QUESTIONS_MAX = 1  # 묻는 문장은 한 편에 한 번까지(첫마디 포함)
GEODEUNYO_MAX = 2  # "~거든요"는 한 편에 두 번까지
EXPLAIN_MAX = 1  # "~때문입니다·~위해서입니다·~라고 합니다" 같은 설명문 말끝
SAME_ENDING = 3  # 같은 말끝이 이만큼 이어지면 문제
HEDGE_MAX = 2  # "~수 있습니다·~지도 모릅니다" 같은 누그러뜨린 말은 한 편에 두 번까지(사실이 그렇게 말한 것은 세지 않는다). 답 장면에는 쓰지 않는다
STEPS = (2, 6)  # "왜 그런지"를 잇는 일의 수
ANSWER_BY = 15.0  # 짧은 답은 이만큼(초) 안에 끝나야 한다
CARRY = 3  # 한 문장이 이만큼의 장면에 걸치면 문제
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
                "  hooks는 빈 목록으로 둡니다. title_question·lead·ending·steps와 장면 차례는 이 첫마디에 맞춰 새로 짭니다.")
    return f"""- hooks: 첫마디 후보 다섯 개를 **서로 다른 꼴로** 쓰고, 후보마다 form({'·'.join(HOOK_FORMS)})을 적습니다. 하나하나 띄어쓰기 포함 {HOOK_MAX}자 이하입니다.
  · 물음: "비행기 창문은 왜 모서리가 둥글까요?" 제목을 그대로 되묻지 않습니다.  · 숫자: "문어는 심장이 세 개입니다." 듣자마자 크기가 느껴지는 숫자만.
  · 장면(정말 눈에 보이는 움직임이나 모습): "사막 한가운데에 배들이 서 있습니다."  · 어긋남(안 맞아 보이는 두 가지): "같은 크기의 통인데 속에 든 양은 다릅니다."
  · 뒤집기: "활주로는 매끈하면 안 됩니다." 보통 사람이 정말 그렇게 여길 때(expect)만 씁니다. 안 맞으면 다른 꼴을 한 번 더 씁니다.
  hook은 **그 한 줄만 듣고 "왜?"나 "그래서?"가 떠오르는 것**으로 고릅니다. 물음도 다른 꼴과 똑같이 고를 수 있습니다(제목과 다른 말로 물을 때).
  듣고 고개만 끄덕일 설명("벽 속에는 철근이 있습니다"), 누구나 아는 장면 묘사("~해 본 적 있죠?"), 답을 말해 버린 것은 후보에 넣지 않습니다.
  "~가 아닙니다"처럼 부정으로 끝나는 후보는 {DENIALS_MAX}개까지입니다. title_question과 **바로 이어져야** 하고, 첫마디에 꺼낸 일은 steps에서 이어지는 일이어야 합니다(한 번 말하고 버릴 사실로 시작하지 않습니다).
  사실 목록으로 뒷받침되어야 합니다. 목록이 조심스럽게 말한 것은 세게 바꾸지 말고, 단정해서 말할 수 있는 다른 사실로 후보를 만듭니다."""


@dataclass(frozen=True)
class Sample:
    """본보기 대본. own은 다른 주제로 옮겨 가면 안 되는 물건 낱말(app/ai/examples.leaked가 본다)."""
    title: str
    own: tuple[str, ...]
    lead: str
    ending: str
    steps: tuple[str, ...]
    scenes: tuple[tuple[str, str, str], ...]  # (part, 글, change)


# 앞의 것은 사용자가 "괜찮다"고 한 대본(#291. 첫 줄은 어긋남 꼴로 바꾸고, 북을 소개하고, 끝 줄을 글자 수에 맞게 줄임), 뒤의 것은 그 주제일 때만 쓴다(사실은 #159 시험 때 찾은 것).
# 코드 검사에 하나도 걸리지 않아야 한다(시험으로 고정)
EXAMPLES = (
    Sample("보신각 종은 언제부터 새해 종이 됐을까", ("보신각", "새해 종", "제야", "bosingak"), "보신각 종", "지금 자정에 치는 33번은 하루를 열던 새벽 종에서 왔다", (
        "조선 시대에 성문을 여닫는 시간을 알렸다", "북소리는 모두에게 들리지 않아 통행금지를 종으로 알렸다", "28번은 나오지 마라, 33번은 나와도 된다는 뜻이었다",
        "1953년부터 이 종이 새해도 알렸다", "지금의 33번은 그 새벽 종에서 이어졌다",
    ), (
        ("시작", "새해를 여는 종이, 원래는 문 닫는 종이었습니다.", "불꽃이 터지는 자정의 종 → 불꽃이 꺼지고 종 뒤로 큰 성문이 닫힘"),
        ("답", "이 종으로 새해를 알리기 시작한 건 1953년이에요.", "아무도 없는 종 앞 → 두꺼운 외투를 입은 사람들이 모여듦"),
        ("이유", "그전에는 조선 시대에 서울 성문을 여닫는 시간을 알리던 종이었죠.", "활짝 열린 성문 → 두꺼운 나무 문이 닫힘"),
        ("이유", "왜 종이었냐면, 밤 시각은 북으로 알렸는데 다 들리진 않았거든요.", "북에서 퍼지는 물결 → 먼 골목에 닿기 전에 흐려져 사라짐"),
        ("이유", "그래서 통행금지를 알릴 땐 종을 쳤습니다. 밤에 28번, 새벽에 33번.", "불 켜진 밤 골목 → 등불이 꺼지고 텅 빔"),
        ("이유", "28번은 이제 나오지 마라, 33번은 이제 나와도 된다는 뜻이었죠.", "굳게 닫힌 대문 → 문이 열리며 사람이 나옴"),
        ("이유", "그러다 1953년부터, 이 종이 새해가 온 것도 알리게 됩니다.", "눈 덮인 빈 종각 → 등불이 켜지고 종이 흔들림"),
        ("이유", "그래서 지금 자정에 치는 33번도, 그 새벽 종에서 이어진 거예요.", "오늘 밤의 종 → 종 표면에 옛 새벽 하늘이 비침"),
        ("맺음", "하루를 열던 종이 한 해를 여는 종이 됐죠. 33번, 세어 보세요.", "멈춰 있는 통나무 → 종에 닿으며 빛이 퍼짐"),
    )),
    Sample("소주병은 왜 다 초록색일까", ("소주", "초록병", "하늘색 병", "soju"), "초록 소주병", "내 앞의 병에도 전에는 다른 회사 소주가 담겼을지 모른다", (
        "소주는 투명하거나 옅은 하늘색 병에 담겨 팔렸다", "그 틈에서 새 소주가 깨끗해 보이려고 초록 병을 골랐다", "큰 인기를 끌자 경쟁 회사들도 초록 병을 썼다",
        "병 규격이 달라 빈 병을 골라내는 돈이 들었다", "그래서 똑같은 초록 병을 함께 쓰기로 했다", "이제 다른 회사 빈 병도 거둬서 다시 쓴다",
    ), (
        ("시작", "소주병은 원래 초록색이 아니었습니다.", "식탁 위 초록 소주병 → 초록빛이 위에서부터 빠지며 투명한 병이 됨"),
        ("답", "1994년, 소주 하나가 초록 병을 고르면서 시작됐어요.", "투명한 병들만 놓인 선반 → 가운데 병 하나가 초록으로 물듦"),
        ("이유", "그전에는 소주가 투명하거나 옅은 하늘색 병에 담겨 팔렸죠.", "빈 나무 선반의 옛 가게 → 투명한 병과 하늘색 병이 하나씩 놓여 선반이 가득 참"),
        ("이유", "새로 나온 이 소주는 그 틈에서 깨끗해 보여야 했습니다.", "투명·하늘색 병만 빽빽한 흰 진열대 → 병들이 비켜서며 가운데 빈자리가 생김"),
        ("이유", "그래서 초록 병에 담았더니, 이 소주가 큰 인기를 끌었어요.", "초록병이 가득 든 상자 → 손들이 병을 집어 가 상자가 텅 빔"),
        ("이유", "그러자 경쟁 회사들도 앞다퉈 초록병을 쓰기 시작했죠.", "투명한 병이 흐르는 공장 세 곳 → 줄마다 차례로 초록병으로 바뀜"),
        ("이유", "그런데 색만 같고 병 규격은 회사마다 달랐습니다.", "나란히 선 초록병들 → 키와 굵기가 제각각으로 늘어나고 줄어듦"),
        ("이유", "규격이 다르면 빈 병을 하나하나 골라내느라 돈이 들거든요.", "뒤섞인 빈 병이 쌓인 마당 → 회사별 상자로 갈리며 옆의 동전 더미가 줄어듦"),
        ("이유", "그래서 2009년, 흔하던 360mL 초록병을 다 같이 쓰기로 했습니다.", "탁자 위 제각각인 병들 → 하나씩 치워지고 똑같은 초록병만 나란히 남음"),
        ("이유", "이제 어느 회사 빈 병이든 거둬서 그대로 다시 쓸 수 있죠.", "회사별로 나뉜 빈 병 상자들 → 칸막이가 사라지며 한 줄로 섞여 흐름"),
        ("맺음", "지금 식탁 위 그 초록병도, 전에는 다른 회사 소주를 담았을지 모릅니다.", "저녁 식탁의 초록병 → 병 속으로 예전 식탁의 모습이 비쳐 보임"),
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
- 말한 자리(예: 끝에)가 있으면 그 자리에, 없으면 이야기 줄기에서 가장 잘 이어지는 자리에 넣습니다. 여기에 필요한 사실은 drop에 넣지 않습니다.
- 사실 목록으로 뒷받침되는 만큼만 말합니다. 목록에 없으면 지어내지 말고 뺀 뒤 fixed에 "꼭 넣을 이야기: 사실이 없어 뺐음"이라고 적습니다.
"""


def rules(scenes_target: int, scenes_max: int, scene_max: int, seconds: int, opening: str = "", hook: str = "",
          closing: str = "", topic: str = "", wish: str = "") -> str:
    """대본 지시문의 이야기·말투 부분. opening(사용자가 정한 고정 첫마디)이 hook(화면에서 고른 첫마디)보다 먼저다.
    topic(주제와 제목)으로 본보기를 고른다."""
    ending = f"\n- 마지막 장면 글은 정확히 \"{closing}\"로 끝냅니다." if closing else ""
    sample = example_for(topic)
    example = "\n".join(f"{n} [{part}] {text} || {change}" for n, (part, text, change) in enumerate(sample.scenes, start=1))
    return f"""[1단계: 이야기 줄기부터 정합니다] 한 편에 주인공도 이야기 줄기도 하나입니다: 궁금한 물음 → 짧은 답 → 왜 그런지(일어난 차례나 원인→결과 순서) → 맺음.
- new_title: [제목]이 "무엇이 있나·어떤 종류가 있나"처럼 늘어놓게 만드는 제목일 때만, 이야기가 끌고 갈 질문 하나로 좁힌 제목을 {TITLE_MAX}자 안으로
  적습니다("도로 밑에는 뭐가 있을까" → "도로 밑에 뭐가 있길래 땅이 꺼질까?"). 왜·어떻게를 묻는 제목이면 비웁니다. 새 숫자는 넣지 않습니다.
- title_question: [제목](new_title을 적었으면 그 제목)이 던진 질문 하나.
- lead: 이야기의 주인공 하나(title_question이 묻는 그 물건·사람·일). 처음부터 끝까지 이 주인공에게 일어난 일을 이야기합니다. 이름이나 쓰임이 비슷한 다른 것,
  같은 때 다른 곳에서 있던 일로 주인공이 바뀌는 사실은 **시간 차례에 맞아도** 뺍니다. 주인공이 왜 그렇게 됐는지 풀어 주려고 잠깐 나오는 것은 괜찮습니다.
- answer: title_question에 곧바로 답하는 짧은 한 문장. "왜 비싼가"가 질문이면 답에 값 이야기가 들어가야 합니다.
  답의 "그래서·때문에"는 사실 목록이 직접 말한 것이어야 합니다. 직접 말하지 않은 이유는 겹겹이 누그러뜨리지 말고, 사실이 말하는 데까지만 또렷하게
  말해 나란히 놓습니다(예: "같은 한 통에 원료가 더 들어갑니다." + "회사가 값을 올리며 댄 이유도 원료비였죠."). "한몫합니다" 정도는 괜찮습니다.
  목록만으로 다 답할 수 없으면 아는 데까지만 답합니다. 핵심만 말하고, 어떻게 그렇게 됐는지와 그 결과까지 미리 말하지 않습니다(뒤가 되풀이가 됩니다).
- expect: 보는 사람이 당연히 그럴 거라 여기는 답(빗나간 짐작). **한국의 보통 사람이 정말 할 법한 짐작**만 적습니다. 외국에서만 통하는 상식은 짐작이 아닙니다.
- ending: 맺음에서 할 말. steps보다 먼저 정합니다. 사실 목록에서 (가)를 먼저 찾고, 정말 없을 때만 (나)로 합니다.
  (가) 답의 일에 **이어진** 일로 아직 말하지 않은 것: 답에 나온 그 사람·회사들이 다음에 한 일, 그래서 사람들이 지금 쓰는 방법, 답의 원리로 풀리는 실제 일. 보는 사람이 그것을 쓰거나 볼 때 닿는 말로 맺습니다.
  (나) 첫마디로 돌아가, 사실 목록에 있는 처음 모습과 지금 모습을 한 문장에서 맞대는 것("밤의 끝을 알리던 33번이, 이제는 한 해의 끝을 알립니다").
  답이나 앞말을 말만 바꿔 되풀이한 것, 답이 아니어도 생겼을 나중 소식(낡아서 새로 만들었다, 행사를 했다), "~로 보이죠" 같은 비유, "○○도 그렇다"며 딴 물건을 꺼내는 것은 맺음이 아닙니다. 새 사실을 넣으려고 줄기를 벗어나느니 (나)로 끝냅니다.
- steps: 짧은 답이 왜 그런지를 잇는, 주인공에게 일어난 일 {STEPS[0]}~{STEPS[1]}개, 한 줄씩. 맨 처음 일부터 일어난 차례로, 또는 원인→결과 순서로 놓습니다. 앞의 일이 있어서 다음 일이
  생겨야 합니다. 서로 바꿔 놓아도 말이 되면 나열(종류·이름·층을 차례로 소개)이고, 시대를 오가면 뒤섞인 것입니다. 다시 짭니다.
  첫마디와 짧은 답이 세운 어긋남("○○인데 △△")은 여기서 꼭 풉니다. 풀어 줄 사실이 목록에 없으면 그 말을 꺼내지 않습니다.
- drop: 사실마다 "steps를 잇거나, 듣는 사람이 '왜 하필 그렇게?'라고 할 곳을 풀어 주거나, 답에 이어진 일((가))인가"를 묻습니다. 그런 사실은 작아 보여도,
  질문에 직접 답하지 않아도 버리지 않습니다. 아니면 drop에 이유와 함께 넣고 쓰지 않습니다.
  사실을 다 쓰는 것은 잘못입니다. 주제와 같은 물건 이야기여도, 놀라운 숫자여도 줄기에 없으면 곁가지입니다.
{_hook_rule(opening, hook)}
{_wish_rule(wish)}
[2단계: 차례] 장면마다 part에 {'·'.join(PARTS)} 중 하나를 적습니다. 이 차례를 지킵니다.
1. 시작({'장면 1' if opening else '장면 1, 그림을 둘로 나누면 장면 1·2'}): hook 그대로만. 답은 말하지 않습니다. 앞뒤 설명을 붙이지 않습니다.
   장면 1은 소리 내어 3초 안팎(띄어쓰기 빼고 {FIRST_SYLLABLES}자 이하)입니다. 첫 문장을 짧게 쓰고{'' if opening else ', hook이 두 문장이면 문장 사이에서 장면 1과 2로 나눕니다'}.
2. 답(한 장면, 길어야 둘): 첫마디 바로 뒤, 처음부터 {ANSWER_BY:g}초 안쪽. title_question에 짧게 그대로 답하고, 첫마디와 맞물리게 합니다.
   첫마디가 물음이면 "바로 ~입니다"로 받지 말고, 무슨 일이 있었는지로 답합니다.
   짧은 답은 새 궁금증을 남깁니다(듣고 나면 "그럼 왜?").
3. 이유: steps 차례대로. 맨 처음 일로 한 번 돌아가 거기서부터 앞으로만 나아갑니다. 짧은 답에 다시 닿은 뒤 이어진 일이 있으면 한두 줄 더 갑니다. 없으면 바로 맺습니다.
   앞 말을 되풀이하거나 알맹이 없이 다음으로 넘기기만 하는 장면은 두지 않습니다.
4. 맺음(한 장면): ending을 짧게. "들여다보세요·떠올려 보세요" 같은 빈 권유, 멋 부린 말, 요약·훈계는 쓰지 않습니다. 해 볼 것을 권하려면 앞에서 풀어 준 것 하나를 콕 집습니다.
- 줄기에 드는 개수·기간(1억 병, 7개월 만에)은 "많이·잔뜩"으로 바꾸지 말고 그대로 씁니다.
- 비율이나 낯선 단위처럼 그것만 들어서는 많은지 적은지 알 수 없는 값은 견줄 사실을 나란히 붙입니다. 견줄 사실이 없거나
  정해진 횟수·번호처럼 왜 그 수인지 알 수 없는 값은, 바로 이어서 그 수가 무슨 뜻이었는지 쉬운 말로 풀어 줍니다. 풀 사실이 없으면 그 숫자를 뺍니다.

[3단계: 문장]
- 한 문장에 새 사실은 하나만 넣고, 그 문장은 한 장면 안에서 끝냅니다. 앞 문장이 꺼낸 말을 다음 문장이 받습니다("구멍으로 공기를 빨아들입니다" → "그 공기가 막히면 손잡이가 풀리죠").
  이미 이야기한 것으로 되돌아가는 문장, 새 인물·장소·시대·물건을 꺼내 놓고 뒤에서 받아 쓰지 않는 문장(곁가지)은 뺍니다. "그런데"는 정말 뒤집힐 때만 씁니다. 시대나 곳이 바뀌면 "그전에는"처럼 말로 알립니다.
  앞말을 부정하거나 되불러 딴 이야기를 끼우는 말("○○가 아니라 △△는", "○○ 말고 △△도")로 이어야 한다면, 그 이야기를 빼야 한다는 신호입니다.
- 옆 사람에게 재미난 이야기를 들려주듯 자연스럽게 씁니다. 토막 문장을 연달아 쓰지 않습니다.
- 누가·무엇이 하는 일인지 주어를 빼지 않습니다(되도록 사람·물건). "~하기 위해서입니다", "~때문입니다", "~라고 합니다" 같은 설명문 말끝은 한 편에 {EXPLAIN_MAX}번까지입니다.
- 묻는 문장은 한 편에 많아야 {QUESTIONS_MAX}번입니다(첫마디 포함). 혼자 묻고 바로 답하지 않습니다("그 힘은 어디서 올까요? 바로 기름입니다" ✕).
- 물건은 끝까지 제 이름으로 부릅니다. 비유는 한 편에 많아야 한 번이고, 그 뒤에는 다시 제 이름을 씁니다.
  비유와 누구나 아는 일상 장면은 새 사실처럼 말하지 않습니다.
{plain_words.RULE}
  회의 자료에 쓸 말도 풉니다(이익률 → 팔아서 남는 돈, 역류하다 → 거꾸로 흐르다, 인상을 주다 → ~해 보이다).
- 어려운 말(벤투리 효과, 다이어프램 등)은 쓰지 않고 쉬운 말로 풉니다(좁은 길을 지나며 끌어당긴다, 얇은 막). 꼭 써야 하면 처음 나온 그 자리에서 풉니다.
  흔한 물건도 처음 나올 때는 무엇에 쓰던 것인지 소개하고 씁니다.
- "~일지도 모릅니다·~로 볼 수 있습니다·~수 있습니다"처럼 누그러뜨린 말은 한 편에 많아야 {HEDGE_MAX}번이고, 답 장면에는 쓰지 않습니다. 사실 자체가
  "~수 있다"면 그 말투를 지키고, 이 수에 넣지 않습니다.
- 조사한 사실보다 세게 말하지 않습니다(사실이 "망가질 수 있다"면 "망가집니다" ✕). 회사나 책임자가 설명한 이유는
  한 번은 누가 그렇게 말했는지 밝힙니다.
- "~거든요"는 앞 줄의 이유를 말할 때만, 한 편에 {GEODEUNYO_MAX}번까지, 같은 말끝을 세 장면 잇지 않습니다. "비밀은 바로", "사실은", "놀랍게도", "여러분", "참고로", "또한",
  "결국 ~인 셈이죠"는 쓰지 않습니다.
- 길이는 줄기가 정합니다. 길어도 {seconds}초(공백 빼고 {seconds * 7}자), 장면 {scenes_target}개(많아도 {scenes_max}개)까지입니다. 줄기가 짧으면 9장면·40초 아래로 끝내도
  좋습니다. 길이나 장면 수를 채우려고 사실을 끼우지 않습니다.
- 장면마다 띄어쓰기 포함 18~40자({scene_max}자 이하). 마지막 장면은 문장 끝(다·요·죠)으로 끝냅니다.{ending}

[본보기] 제목 "{sample.title}"의 대본입니다(번호 [part] 글 || change). 짜임과 말투만 따르고, 문장·사실은 베끼지 않습니다(이 대본의 내용은 사실 목록이 아닙니다).
lead: {sample.lead} / ending: {sample.ending} / steps: {' → '.join(sample.steps)}
{example}

[4단계: 처음 듣는 사람 귀로 다시 읽기]
장면 2부터 link에 바로 앞 장면의 어떤 말이나 일을 받았는지 적습니다. 적을 것이 없는 장면은 뺍니다. 그리고
(가) 제목의 질문에 답 장면이 곧바로 답하는지 (나) 사실보다 세게 말한 곳, 뜻을 알 수 없는 비율·단위, 답을 흐리게 말한 곳
(다) 풀지 않고 남은 어긋남, 누가 했는지 빠진 문장, 약한 맺음을 봅니다. 고친 것을 scenes에 넣고, 무엇을 고쳤는지 fixed에 짧게 적습니다."""


ANSWER_FIELDS = ('"new_title": "", "title_question": "", "lead": "", "answer": "", "expect": "", "ending": "", "steps": ["", ""], '
                 '"hooks": [{"form": "물음", "text": ""}, {"form": "장면", "text": ""}], "hook": "", "drop": ["c3: 버린 이유"], "fixed": ["고친 것"]')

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


def same(a: str, b: str) -> bool:
    """띄어쓰기·표시와 끝의 마침표만 다르면 같은 말로 본다."""
    def key(text: str) -> str:
        return "".join(plain_text(text).split()).rstrip(".")
    return key(a) == key(b)


def first_words(scenes: list[dict], hook) -> str:
    """대본의 첫마디. 보통 장면 1이고, 첫 문장을 두 그림(넓게 → 가까이)으로 나눠 장면 1·2를 이으면 hook이 될 때는 이은 말."""
    texts = [str(scene.get("text") or "").strip() for scene in scenes[:2]]
    joined = " ".join(texts)
    return joined if len(texts) == 2 and same(joined, clean_hook(hook)) else texts[0]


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


def _steps(raw) -> list[str]:
    """왜 그런지를 잇는 일 ["…", "…"]. 한 줄로 온 것("… → …")도 읽는다."""
    items = re.split(r"\s*(?:→|->)\s*", raw) if isinstance(raw, str) else raw if isinstance(raw, list) else []
    return [text for item in items if (text := line(item))][:STEPS[1] + 1]


_ONE_QUESTION = re.compile(r"왜|어떻게|어째서|이유|까닭|얼마|언제|누가")  # 이미 질문 하나를 던진 제목


def new_title(value, title: str) -> str:
    """나열형 제목을 좁힌 제목. 이미 질문 하나를 던진 제목이면 버린다(답에 맞춰 질문을 바꾸면 "제목에 답했는지"를 볼 수 없다)."""
    text = line(value, 1000)
    if not text or len(text) > TITLE_MAX or same(text, title) or _ONE_QUESTION.search(title) or set(re.findall(r"\d+", text)) - set(re.findall(r"\d+", title)):
        return ""
    return text


def read(data: dict, claim_ids: set[str], first_text: str, fixed: str = "", title: str = "") -> dict:
    """대본 답에서 이야기 뼈대를 읽는다. 모자란 것은 빈 값(대본 자체를 버리지 않는다). fixed는 정해진 첫마디(고정 또는 고른 것)."""
    hooks: list[str] = []
    forms: dict[str, str] = {}
    for item in data.get("hooks") if isinstance(data.get("hooks"), list) else []:
        hook, form = (clean_hook(item.get("text")), line(item.get("form"), 20)) if isinstance(item, dict) else (clean_hook(item), "")
        if hook and len(hook) <= HOOK_MAX and not any(same(hook, other) for other in hooks):
            hooks.append(hook)
            if form in HOOK_FORMS:
                forms[hook] = form
    hook = fixed or clean_hook(data.get("hook")) or clean_hook(first_text)
    if not fixed and hook and len(hook) <= HOOK_MAX and not any(same(hook, other) for other in hooks):
        hooks.insert(0, hook)
    return {"hooks": hooks[:HOOKS], "hook": hook, "new_title": new_title(data.get("new_title"), title), **{key: line(data.get(key)) for key in ("title_question", "lead", "answer", "expect", "ending")},
            "steps": _steps(data.get("steps")),
            "drop": _drops(data.get("drop"), claim_ids), "chosen": bool(fixed), "forms": forms, "warnings": [], "tags": hashtags.clean(data.get("tags"))}


def form_of(story: dict, hook: str) -> str:
    """그 첫마디의 꼴(물음·숫자·장면·어긋남·뒤집기). 적지 않았으면 빈 값."""
    return next((form for text, form in (story.get("forms") or {}).items() if same(text, hook)), "")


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


def size_problems(scenes: list[dict], seconds: tuple[float, float] = SECONDS, count: tuple[int, int] = SCENES) -> list[str]:
    """장면 수와 길이(장면의 seconds 합, 어림). seconds의 아래쪽이 0이면 짧은 것은 말하지 않는다."""
    out, total = [], sum(float(scene.get("seconds") or 0) for scene in scenes)
    if not count[0] <= len(scenes) <= count[1]:
        out.append(f"장면이 {len(scenes)}개예요({count[0]}~{count[1]}개)")
    if not seconds[0] * (1 - SECONDS_SLACK) <= total <= seconds[1] * (1 + SECONDS_SLACK):
        out.append(f"길이가 약 {total:.0f}초예요({f'{seconds[0]:g}~{seconds[1]:g}초' if seconds[0] else f'{seconds[1]:g}초까지'})")
    return out


def _new_parts(scenes: list[dict]) -> bool:
    """#291부터의 짜임으로 쓴 대본인가. 붙여 넣은 대본(자리 없음)과 예전 대본은 아니다."""
    return bool(scenes) and {str(scene.get("part") or "") for scene in scenes} <= set(PARTS)


def _saved_size(scenes: list[dict]) -> list[str]:
    """저장된 대본의 장면 수·길이. 붙여 넣은 대본(자리 없음)은 받는 줄 수까지 둔다. 짧은 것은 말하지 않는다."""
    return size_problems(scenes, count=SCENES if any(scene.get("part") for scene in scenes) else PASTED_SCENES)


def ending(text: str) -> str:
    """장면 글의 말끝 갈래("거든요"·"죠"·"니다" …). 문장으로 끝나지 않으면 빈 값(긴 글을 나눈 앞 조각)."""
    body = plain_text(text).rstrip(_TAIL + "?")
    if body.endswith("지요"):
        return "죠"
    return next((end for end in _ENDINGS if body.endswith(end)), "")


def style_problems(scenes: list[dict], fixed_first: bool = False) -> list[str]:
    """장면 글만 보고 아는 문제. fixed_first면(사용자가 정한 첫마디) 장면 1에서 혼자 묻고 답해도 둔다."""
    texts = [plain_text(str(scene.get("text") or "")) for scene in scenes]
    out = []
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
    """답을 흐리게 말하거나 누그러뜨린 말이 많으면. #159부터의 대본만 본다."""
    if not {str(scene.get("part") or "") for scene in scenes} <= {*PARTS, *TURN_PARTS}:
        return []
    found = {n: count for n, count in hedges(scenes, facts).items() if not (n == 1 and fixed_first)}
    vague = [n for n in found if n in answer_scenes(scenes)]
    out = [f"장면 {_numbers(vague)}에서 답을 흐리게 말해요(\"~수 있습니다\" 같은 말 없이 사실이 말하는 데까지 또렷하게)"] if vague else []
    if (count := sum(found.values())) > HEDGE_MAX:
        out.append(f"장면 {_numbers(list(found))}에 누그러뜨린 말이 모두 {count}번 나와요({HEDGE_MAX}번까지)")
    return out


def timing_problems(scenes: list[dict], answers: list[int]) -> list[str]:
    """짧은 답이 늦게 나오면(answers는 답하는 장면 번호, 1부터). 처음 답하는 장면과 거기 이어진 한 장면까지로 본다. 시간은 장면의 seconds."""
    first = min(answers, default=0)
    if not 1 <= first <= len(scenes):
        return []
    last = first + 1 if first + 1 in answers and first < len(scenes) else first
    done = sum(float(scene.get("seconds") or 0) for scene in scenes[:last])
    if done <= ANSWER_BY * (1 + SECONDS_SLACK):
        return []
    return [f"짧은 답이 늦게 나와요(장면 {last}까지 약 {done:.0f}초. {ANSWER_BY:g}초 안쪽으로)"]


def carry_problems(scenes: list[dict]) -> list[str]:
    """한 문장이 세 장면 넘게 걸친 곳. #291부터의 대본만 본다."""
    if not _new_parts(scenes):
        return []
    out, start = [], 0
    for i, scene in enumerate(scenes):
        text = plain_text(str(scene.get("text") or "")).rstrip(" \n\"'”’)」』~")
        if text.endswith((".", "!", "?", "…")) or ending(text) or i == len(scenes) - 1:
            if i - start >= CARRY - 1:
                out.append(f"장면 {start + 1}~{i + 1}이 한 문장이에요(새 사실은 한 장면 안에서 끝내기)")
            start = i + 1
    return out


_BLUNT = re.compile(r"^(?:(?:정?답은|이유는|그 이유는|그건|그것은)\s*)?바로\s")


def second_line_problems(scenes: list[dict]) -> list[str]:
    """물음으로 열고 둘째 줄이 "바로 ~입니다"로 받은 것(장면을 나눠 혼자 묻고 바로 답함). #291부터의 대본만 본다."""
    texts = [plain_text(str(scene.get("text") or "")).strip() for scene in scenes[:2]]
    if len(texts) < 2 or not _new_parts(scenes) or not is_question(texts[0]) or not _BLUNT.search(texts[1]):
        return []
    return ["장면 2에서 첫 물음에 \"바로 ~\"로 답해요"]


def echoes(hook: str, title: str) -> bool:
    """첫마디가 제목을 그대로 되묻는 물음인가(말끝만 다른 것도)."""
    def key(text: str) -> str:
        return re.sub(r"(?:까|가|나|냐|니|지|죠)?요?$", "", "".join(char for char in plain_text(text).lower() if char.isalnum()))
    return is_question(hook) and bool(key(title)) and SequenceMatcher(None, key(hook), key(title), autojunk=False).ratio() >= ECHO


def answer_scenes(scenes: list[dict]) -> list[int]:
    return [n for n, scene in enumerate(scenes, start=1) if part_of(scene) == "답"]


FLOW_HEADS = ("장면 차례가", "빠진 자리가", "짧은 답이 늦게", "답이 너무 일찍", "답이 끝난 뒤가")  # flow_problems 문장의 머리말(뒤의 둘은 #291 전 대본에 남은 것)


def flow_problems(scenes: list[dict]) -> list[str]:
    """part로 본 짜임. part가 하나라도 없거나 예전 자리면 보지 않는다(없는 것은 asks가 되묻는다)."""
    if not _new_parts(scenes):
        return []
    parts = [scene["part"] for scene in scenes]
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


def problems(scenes: list[dict], story: dict, first_text: str, fixed: str = "", facts: dict[str, str] | None = None, title: str = "") -> list[str]:
    """이야기 규칙을 어긴 곳(사람이 읽는 말). scenes는 맞춘 장면, first_text는 모델이 쓴 장면 1(맞추면서 첫마디를 끼워 넣기 전)."""
    out = [] if same(first_text, story["hook"]) else [HOOK_WARNING]
    if not fixed and (echoes(first_text, title) or echoes(first_text, story["new_title"])):
        out.append(ECHO_WARNING)
    out += style_problems(scenes, fixed_first=bool(fixed)) + hedge_problems(scenes, facts, bool(fixed)) + carry_problems(scenes) + second_line_problems(scenes) + flow_problems(scenes)
    out += line_word_problems(story, fixed)
    dropped = {item["id"] for item in story["drop"]}
    for n, scene in enumerate(scenes, start=1):
        used = [cid for cid in scene.get("claim_ids") or [] if cid in dropped]
        if used:
            out.append(f"장면 {n}이 버리기로 한 사실({', '.join(used)})을 써요")
    return out


_DENIAL = re.compile(r"(?:아니|아닌|아닙|않|없)[가-힣]*$|(?<![가-힣])(?:안 |못 |못[하한할합했])[가-힣]*$")


def is_denial(text: str) -> bool:
    """"~가 아닙니다·~하지 않습니다·~없습니다·안 됩니다"처럼 부정으로 끝나는가."""
    return bool(_DENIAL.search(plain_text(text).rstrip(_TAIL + "?")))


def asks(scenes: list[dict], story: dict, claim_ids: set[str], fixed: str = "") -> list[str]:
    """한 번만 되묻는 것. 두 번째 답도 같으면 그대로 받고 경고도 남기지 않는다."""
    out = []
    if not fixed and len(story["hook"]) > HOOK_MAX:
        out.append(f"hook이 {len(story['hook'])}자임({HOOK_MAX}자 이하로)")
    if not fixed and len(story["hooks"]) < HOOKS:
        out.append(f"{HOOK_MAX}자 이하인 서로 다른 첫마디 후보(hooks)가 {len(story['hooks'])}개뿐임({HOOKS}개 필요)")
    if not fixed and len(kinds := {form for hook in story["hooks"] if (form := form_of(story, hook))}) < FORMS_MIN:
        out.append(f"첫마디 후보의 꼴(form)이 {len(kinds)}가지임({'·'.join(HOOK_FORMS)} 가운데 {FORMS_MIN}가지 이상으로 쓰고 후보마다 form을 적을 것)")
    if not fixed and (count := sum(map(is_denial, story["hooks"]))) > DENIALS_MAX:
        out.append(f"부정으로 끝나는 첫마디 후보가 {count}개임({DENIALS_MAX}개까지. 다른 꼴로 바꾸고 hook도 다시 고를 것)")
    if not fixed and _HEDGE.search(story["hook"]) and any(not _HEDGE.search(hook) for hook in story["hooks"]):
        out.append("hook이 누그러뜨린 말임(후보 가운데 단정해서 말할 수 있는 것을 고르고 장면 1도 그것으로)")
    if not all(part_of(scene) for scene in scenes):
        out.append(f"part({'·'.join(PARTS)})가 없는 장면이 있음")
    blank = [key for key in ("title_question", "lead", "answer", "ending") if not story[key]]
    if blank:
        out.append(f"{'·'.join(blank)}가 비었음")
    if len(story["steps"]) < STEPS[0]:
        out.append(f"왜 그런지를 잇는 일(steps)이 {len(story['steps'])}개임({STEPS[0]}~{STEPS[1]}개. 앞의 일이 있어서 다음 일이 생기게)")
    out += change_asks(scenes)
    first = first_too_long(scenes, fixed)
    if first:
        out.append(first)
    used = {cid for scene in scenes for cid in scene.get("claim_ids") or []}
    if len(claim_ids) > 1 and claim_ids <= used:
        out.append("사실을 하나도 버리지 않고 다 썼음. 줄기를 잇지도, 지금 어떻게 됐는지 말해 주지도 않는 사실이 정말 없는지 다시 보고, 있으면 drop에 넣고 "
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
    return {**story, "hooks": list(before.get("hooks") or []) or story["hooks"], "forms": before.get("forms") or story.get("forms") or {}}


# 글만 보고 아는 경고(style_problems·hedge_problems·carry_problems)의 꼴. 몇 번·몇까지는 규칙이 바뀌면 달라지므로 숫자는 보지 않는다
_FROM_TEXT = re.compile(r"첫 장면이 질문으로|묻는 문장이 |\"~거든요\"가 |\"~때문입니다·|장면 [\d, ~]+(?:에서 혼자 묻고|에서 첫 물음에|의 말끝이 모두|에 \"[^\"]+\"가 있어요|에서 답을 흐리게|에 누그러뜨린 말이|에 글에서만 쓰는 말|이 한 문장이에요)")


def refresh_warnings(story: dict, before: list[dict], after: list[dict], facts: dict[str, str] | None = None) -> dict:
    """사람이 문장을 고친 뒤: 글만 보고 아는 경고를 새로 셈하고, 나머지는 둔다(첫 장면을 고쳤으면 첫마디 경고는, 검토가 짚은 장면을
    고쳤으면 그 지적은 뺀다)."""
    chosen = bool(story.get("chosen"))
    shown = story.get("warnings") or []
    changed = {n for n, (a, b) in enumerate(zip(before, after), start=1) if a.get("text") != b.get("text")}
    reviewed = {item.get("text") for item in (story.get("review") or {}).get("items") or [] if changed & set(item.get("scenes") or [])}
    kept = [w for w in shown if not _FROM_TEXT.match(w) and w not in reviewed and w[:3] not in SIZE_HEADS and not w.startswith(FLOW_HEADS)]  # 길이는 목소리를 꽂으면 숫자가 달라져 머리말로 본다
    kinds = {w[:3] for w in _saved_size(before)} - {w[:3] for w in shown}  # 처음부터 보이지 않던 길이·장면 수 문제(가짜 대본)는 글을 고쳐도 말하지 않는다
    size = [w for w in _saved_size(after) if w[:3] not in kinds]
    if before and after and before[0].get("text") != after[0].get("text"):
        kept = [w for w in kept if w not in (HOOK_WARNING, ECHO_WARNING)]
    return {**story, "warnings": kept + style_problems(after, chosen) + hedge_problems(after, facts, chosen) + carry_problems(after) + second_line_problems(after) + flow_problems(after) + size}
