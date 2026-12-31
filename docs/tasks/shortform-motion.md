# 숏폼 그림 움직임 — 앱 쪽 (이슈 #128)

> Claude에게 겹쳐 묻는 차례, 메모리, 보내는 그림의 크기: `docs/tasks/shortform-speed.md`(이슈 #193).

목소리에 맞춰 장면 길이가 정해진 뒤, 렌더 앞에서 장면마다 멈춘 그림을 움직이는 영상으로 만든다. 그리는 것은 서버 노트북의 Windows 프로그램(이슈 #127, `scripts/motion_agent.py`)이고, 앱은 **무엇을 어떻게 움직일지 정하고**(Claude 구독, 0원) **결과를 받아 합친다**. 블로그 클립은 그대로다.

첫 장면이 0초부터 열리는 규칙, 소리만 다시 섞기, 본보기 끼우기는 [`shortform-finish.md`](shortform-finish.md)(이슈 #147).

## 흐름
[영상 만들기] → 목소리 걸음(장면 초 확정) → **움직임 걸음** → 렌더(장면 영상이 그림 자리에, 자막·목소리·카드 글자는 그대로) → 영상 확인

장면 하나(`shortform_motions` 한 줄)의 차례:

| 상태 | 누가 | 다음 |
|---|---|---|
| `plan` | 워커가 Claude에 묻기(장면 4개씩, 그림 + 눈금 그림) | 효과가 있으면 `preview_queued`, 카메라만이면 `final_queued` |
| `preview_queued` → `preview_running` | 노트북이 시험 그림(여덟 칸 + 가장 크게 바뀌는 때를 확대한 여덟 칸 jpg. `move`면 마지막 둘은 끝 무렵) | `review` |
| `review` | 워커가 Claude에 보여 줌: 좋음 / 고친 레시피 / 이 효과 빼기 | `final_queued`, 또는 다시 `preview_queued`(모두 3번까지) |
| `final_queued` → `final_running` | 노트북이 장면 영상(h264 1080×1920 30fps) | `done` |
| `done` · `failed`(확대 방식) · `off`(사용자가 뺌) | | 모두 끝나면 걸음을 닫고 렌더 |

## 숏폼 상태를 늘리지 않은 까닭
움직임 걸음 동안 숏폼은 `render_queued`에 머문다. 열린 걸음(`shortform_motion_runs.finished_at`이 빈 줄)이 있으면 `jobs.claim_next`가 그 편을 집지 않는다.
- 목소리·그림 바꾸기 막기, 되돌리기, 그만두기, 지우기 규칙이 `render_queued`를 이미 다룬다. 새 상태를 넣으면 그 규칙을 모두 다시 고쳐야 한다.
- 코드를 되돌려도 옛 워커가 `render_queued`를 집어 지금처럼 만든다(낯선 상태로 멈추지 않는다).
- 장면 줄이 바뀌어도 `shortforms.updated_at`은 그대로라, 만드는 동안 화면 버튼이 "다른 곳에서 바뀌었어요"(409)로 막히지 않는다.

## 속이 드러나는 장면(뒤 그림, 이슈 #141)
겉이 닫힌 앞 그림에서 빛줄기가 지나가며 속이 보이는 뒤 그림으로 바뀌고, 관을 따라 액체가 차올라 흐르는 장면. 새 셰이더를 매번 짜게 하지 않고 엔진의 검증한 부품 `reveal`·`stream`의 자리와 시각만 Claude가 고른다.
- 뒤 그림은 `app.shortform.assets.after_picture(session, sf, scene_no) -> Path | None`이 준다(짝 이슈 #140). 함수가 없거나 None이거나, 오류가 나거나, 앞 그림과 크기가 다르면 지금까지와 똑같이 한다. 글자 카드에는 쓰지 않는다.
- 무엇으로 만들었는지는 `source_path`에 `앞|뒤@내용 표시`로 적는다(DB 칸 없음). 뒤 그림이 새로 생기거나 바뀌거나 없어진 장면만 다시 정하고, 다른 장면은 그대로 쓴다. 사용자가 뺀 장면은 뺀 채로 둔다. 렌더 직전에도 짝이 같은지 본다.
- 프로그램이 알려 준 엔진 번호가 4보다 낮으면 뒤 그림이 없는 것으로 다룬다(배포 때 앱이 먼저 새로워져도 막히지 않게).
- 지시문은 뒤 그림이 있는 장면이 섞인 묶음에만 `REVEAL_RULES`와 본보기를 더하고, 앞·뒤 그림을 눈금까지 넉 장 보인다. 차례: 0~25% 겉 → 25~45% 드러남 → 45~65% 차오름 → 끝까지 흐르며 다가감.
- 안 되면 앞 그림만으로 다시(`level: front`, 시험 두 번까지, 화면에 "속이 드러나는 움직임이 어색해 앞 그림만 움직였어요") → 카메라만 → 확대 방식.

## 촘촘한 검사
시험 그림 아래 두 줄은 엔진이 스스로 고른 "가장 크게 바뀌는 때와 자리"를 0.1초쯤 간격으로 확대한 것이다. Claude에는 여덟 칸 한 장과 확대한 네 칸씩 두 장(줄이지 않음)으로 보낸다. 채점 지시문에 볼 것(뭉개짐, 겹쳐 보임, 남은 선·테두리, 토막, 바탕이 비치는 틈, 앞뒤로 달라진 손·물체)을 적고 보이면 6점 아래로 하게 했다.

## 안 될 때(영상은 언제나 완성된다)
(뒤 그림이 있으면 앞 그림만으로 다시 →) 레시피 → 입체감·카메라만 → 지금의 확대 방식 순서로 내려간다.
- 화면은 프로그램이 45초 넘게 조용하면 꺼짐으로 보고 누르기 전에 알린다. 걸음을 열 때 4분 넘게 조용하면 새로 그리지 않고 바로 확대 방식(이미 만든 장면 영상은 쓴다). 45초~4분은 잠깐 끊긴 것일 수 있어 기다려 본다. 배포로 서버가 막 다시 떴으면 15분까지 봐준다(배포 때마다 움직임이 통째로 빠지지 않게).
- 도중에 4분 넘게 조용하면: 남은 장면은 확대 방식. 프로그램이 켜져 있어도 노트북 메모리가 모자라 일을 안 받는 동안(`state: waiting_memory`)도 똑같이 센다. 화면에는 "노트북 메모리가 모자라 기다리는 중이에요"로 다르게 보인다.
- 그래픽 고장: 받은 결과가 하나도 없이 프로그램 탓 실패(`engine`·`memory`·`slow`, 약속과 다른 파일)가 5번 쌓이면 남은 장면을 바로 확대 방식으로("노트북 그래픽에 문제가 있어 확대 방식으로 만들었어요"). 하나라도 그렸으면 장면마다의 횟수 제한에 맡긴다.
- 맡은 일의 연락이 120초 끊기면 다시 대기로. 같은 그림을 3번 실패하면 한 단계 내려간다. 한 일이 20분을 넘어도 내려간다.
- 시험 그림이 3번 다 통과하지 못하면 점수 6점 이상인 가장 나은 것(`SCORE_PASS`. 화면에 "조금 아쉬운 곳이 있어요"로 알린다), 없으면 통째로 버리지 않고 한 단계씩 내려간다(이슈 #160). 어느 단계에서 끝났는지는 `level`에 남고 화면에 쉬운 말로 보인다.
  1. `core` 핵심 움직임 하나만: 레시피를 새로 받아 첫 효과(없으면 custom)만 남기고 카메라를 잔잔하게 한다(`ai/motion.simple`). 시험 두 번.
  2. `redraw` → `redrawn` 그림을 그 움직임에 맞게 한 번만 새로 그려(`picture_review.redraw`로 둘 중 나은 것) 다시 시험 두 번. 새 그림이 못하면 예전 그림을 둔다.
  3. `camera` 카메라만.
  - 그리지 않는 때: 올린 그림·글자 카드·뒤 그림이 있는 장면, 편 시간의 70%(`REDRAW_UNTIL`)를 쓴 뒤, 다시 그리기 몫(`redraws.py`)이 없을 때, 그림을 그릴 수 없을 때.
- 한 편에 45분(`SHORTFORM_MOTION_BUDGET_MINUTES`, 프로그램이 다른 편을 그리거나 워커가 다른 편의 움직임을 Claude에게 묻던 시간은 빼고, #185·#186)이 넘으면 남은 장면은 카메라만, 15분 더 넘으면 확대 방식.
- Claude 한도·로그인 오류면 그 편의 통과하지 못한 장면만 확대 방식. 다른 일은 멈추지 않는다. 그 밖의 오류는 한 번 더 묻고 카메라만.
- 렌더가 실패하면 그 장면(모르면 모두)의 움직임을 빼고 다시 만든다. 시간 초과·메모리 부족이면 한 번에 모두 빼고 한 번만 다시 한다.

## 낡은 결과
숏폼이 `render_queued`이고, 걸음이 열려 있고, 맡김 표시(`claim_token`)가 같을 때만 결과를 붙인다. 되돌리기·그만두기·지우기·새 걸음이면 프로그램은 409를 받고 파일은 지운다. 렌더에는 지금 붙은 그림과 쓰임(`source_path`, `card`)으로 만든 장면만 넣고(글자 카드는 같은 그림을 어둡게 쓴다), 길이가 0.1초 넘게 다르면 쓰지 않는다. 잠그는 차례는 언제나 숏폼 → 장면 줄. 일을 맡길 때(claim)만 그 앞에 연결 줄(`motion_agent_connection`)을 잠가, 같은 claim이 겹쳐 와도 일이 하나만 나간다.

## 이어 쓰기와 [움직임 다시]·[움직임 빼기]
다시 [영상 만들기]를 누르면 그림·쓰임과 프레임 수가 같은 장면은 그대로 쓰고, 길이만 바뀌었으면 통과한 레시피로 최종만 다시 그린다. 예전 모양(`LOOK`)으로 그린 장면과 세 번 고치고도 카메라만으로 끝난 장면은 처음부터 다시 정한다(`LOOK`은 `recipe_hash`에 들어 있어 따로 저장하지 않는다. `ENGINE`만 올리면 예전 장면을 다시 만들지 않는다. 프로그램이 꺼져 있으면 있는 것을 쓴다). 뺀 장면은 뺀 채로 둔다.
영상 확인에서는 여러 장면을 골라 `POST /api/shortforms/{id}/motion {redo, off}` 한 번으로 바꾼다. `final_review → render_queued`로 바로 가서 목소리 걸음(AI 음성이면 돈이 든다)을 다시 하지 않는다. 고르지 않은 장면은 새로 시도하지 않는다. 완성한 편은 409.

## 연출과 세기(Claude 지시문 `app/ai/motion.py`)
장면마다 "이 4초 동안 무슨 일이 일어나는가"를 먼저 정한다. 시간에 차례를 두고(보여 줌 → 사건 → 남음), 층을 셋(주인공 · 영향을 받는 것 · 공기)으로 쌓고, 설명하는 부분만 밝혀 눈길을 몬다. 빛만이 아니라 물질이 실제로 움직이게 하고 물체의 제 색은 바꾸지 않는다. 준비된 효과로 모자라면 `custom.glsl`로 그 그림만의 움직임을 직접 짠다(이슈 #133, 2026-12-23).
휴대폰에서 첫 1초 안에 움직임이 보여야 한다. 카메라는 장면 동안 이동과 확대를 합쳐 화면의 12~20%를 옮긴다(훑기·다가가기·물러나기, 층이 벌어지거나 좌우를 비교하는 장면과 글자 카드는 절반), parallax 0.5~0.8. 물·차가 없는 단면·접사는 자막이 말하는 변화를 `split`·`lift`·`frost`·`glow`·`sweep`·`focus`로 보인다. 판정은 밋밋하거나 카메라가 거의 제자리이면 6점 "fix", 제 색이 바뀌었거나 오래 어두워도 "fix"이고, "거의 안 움직임"도 고치게 한다(약할 뿐 자연스러우면 6점이라 세 번 뒤에도 쓴다). 앞뒤 장면의 카메라를 알려 줘 같은 쪽으로 움직이지 않게 한다. 지시문의 견본은 엔진으로 그려 보고 고른 것이다: `glow`·`frost`에 `box`를 쓰면 네모 테두리가 보여 `path`·`polygon`+`color`로 잡는다. 견본과 예전 레시피는 8000자까지 지시문에 싣는다.

### 달리는 차(이슈 #160, 엔진 5)
낮은 시점에서 떠난 자리를 풀밭색·검은 얼룩으로 메우고, 눈대중 너비 때문에 차가 차선에서 어긋나던 것을 엔진에서 고쳤다(`scripts/motion/README.md` "달리는 차"). 예전에 만든 `move` 장면은 다음 [영상 만들기]에서 다시 정한다.
비스듬히 본 굽은 길에서 차가 밭으로 나가던 것(이슈 #166, 엔진 6)은 세 군데서 막는다. 엔진이 그림에서 도로 가장자리를 재어 길을 맞추고 도로 안인 데까지만 보낸다(README "도로를 벗어나지 않기"). 지시문은 길을 셋(위에서 본 길 · 낮은 시점의 곧은 길 · 비스듬히 본 굽은 길 5~9점)으로 나누고 도로 양 끝의 가운데를 읽어 점을 찍게 한다. 채점은 끝 무렵을 확대한 `END` 두 칸에서 바퀴가 도로를 벗어났는지·차선을 넘었는지 꼭 보고, 그러면 "fix"(6점 아래)다. `move`는 엔진 6부터 맡기고 `move`가 없는 장면은 다시 만들지 않는다.
도로가 아닌 곳까지 반으로 줄거나 멈추던 것(이슈 #171)은 레시피의 `road`(도로의 차 true, 배·비행기·컨베이어·주유소 마당 false)와 옆모습 가리기로 고쳤다. 엔진이 거리를 줄이거나 세운 까닭은 프로그램이 `X-Move-Notes`로 알리고, 앱은 시험 그림을 볼 때까지 그 장면의 `error`에 두었다가 "프로그램이 알린 것"으로 Claude에게 보인다. 지시문은 `distance`를 올려 메우지 말고 까닭을 고치라고 한다. 화면에는 보이지 않는다.
굽은 길에서 차가 떠난 자리에 흰 선이 두 겹으로 보이고 그림자가 네모나게 남던 것, 바깥 차로의 차가 도로를 못 찾아 밭으로 나가던 것(이슈 #174)은 엔진에서 고쳤다(README "굽은 길의 떠난 자리", "바깥 차로의 차"). 엔진 번호와 레시피 해시는 그대로라 이미 만든 장면은 저절로 다시 그려지지 않는다: 자국이 보이는 장면만 다시 만든다.
같은 그림인데 기계(CPU)에 따라 다른 길을 찾아 차 옆 연석이 패이거나 CI 시험이 가끔 떨어지던 것(이슈 #238)은 엔진에서 고쳤다(README "기계가 달라도 같은 길"). 도로 시험이 어떤 기계에서만 떨어지면 실패 글의 `OpenBLAS=` 값을 `OPENBLAS_CORETYPE`에 넣어 다시 돌린다.

### 움직임 목표(`scene["visual"]["change"]`, 이슈 #160)
있으면 지시문과 채점의 첫째 기준이다. 채점은 `goal`(목표가 정말 보이는가)을 꼭 답하게 하고, 안 보이면 통과라고 해도 받지 않고 점수도 5점을 넘기지 않는다(가장 나은 것으로도 쓰이지 않게). 없으면 지금처럼 글과 `action`으로 정한다. 그림과 `action`의 시점이 다르면(위에서 본 도로에 "낮은 각도") 보이는 그림을 따르게 한다.
확대해야만 보이는 작은 흠은 고칠 점으로만 적고 떨어뜨리지 않는다. 그런 흠으로 세 번 떨어져 차가 멈춰 있던 것이 #160의 한 원인이다.

## 견본
통과한 레시피를 (그림 설명, 효과, 레시피)로 `shortform_motion_samples`에 남기고, 다음 편에서 그림 설명 낱말이 겹치는 것 3개를 좋은 예로 보여 준다. 뺀 것은 나쁜 예(2개까지), [움직임 다시]한 것은 좋은 예에서 지운다. 300개까지.

## 파일
`shortforms/<id>/motion/`. 렌더가 저장되면 시험 그림과 쓰지 않는 장면 영상을 지우고, 최종 승인·그만두기 때 모두 지운다(무엇이 들어갔는지 기록은 남긴다). 모두 합쳐 `SHORTFORM_MOTION_DISK_MB`(3GB)를 넘으면 오래된 편부터 지운다. 레시피는 남아 있어 다시 만들 때 최종만 그리면 된다.

## 프로그램과 주고받는 말
`/api/motion/agent/*`, 토큰은 체험단 연결기와 같다(새 비밀값 없음). 모양은 #127의 `scripts/motion/README.md`가 기준이고 앱은 `app/shortform/motion_agent_api.py`. 레시피 검사기 `app/clips/motion_recipe.py`는 `scripts/motion/recipe.py`의 사본이다(Docker 이미지에 `scripts/`가 없어서). **한 글자도 따로 고치지 않는다.** 시험이 두 파일이 같은지 본다.

## 되돌리는 법
- 잠깐 끄기: [그림에 움직임 넣기]를 끄거나 노트북 프로그램을 끈다.
- 코드 되돌리기: **먼저** 이 코드가 떠 있는 채로 `docker compose exec backend alembic downgrade 0048`(표 네 개를 지운다), **그다음** 코드를 되돌린다. 순서를 바꾸면 예전 코드가 0049를 몰라 시작할 때 멈춘다. 두 일 사이에 백엔드·워커가 다시 시작하면 0049가 다시 적용되니 이어서 한다. 움직임을 만들던 편은 지금의 확대 방식으로 이어진다.

## 시험
`backend/tests/test_shortform_motion.py`: 가짜 프로그램이 진짜 HTTP API로 맡고 파일을 올린다(엔진 없이 돈다). 끝까지(나쁜 시험 그림 → 고침 → 최종 → 합치기), 꺼짐·죽음·늦은 결과·그림 바뀜·되돌리기, 끄면 같은 영상.

## 블록 장면(이슈 #177, 1단계: 노트북 엔진)
그림 한 장을 밀고 늘려서는 동물·사람의 몸을 움직일 수 없어, 둥근 블록 장난감으로 된 3D 장면을 처음부터 그리는 엔진을 노트북 프로그램에 더했다. 앱이 이것을 쓰는 방법은 `docs/tasks/shortform-doll.md`(이슈 #179). 만든 방식과 파일은 `scripts/motion/README.md`의 "블록 장면". 겉감(털·천·나뭇결·금속), 창으로 드는 햇빛, 뒤 흐림, 저절로 하는 숨·깜박임은 엔진이 알아서 하므로 장면 설명에 적을 것이 없다. 옥상·욕실 같은 곳 여덟, 라면과 건더기, 표정(`feel`)과 차림은 #187에서 더했다(엔진 번호 `BLOCKS` 3).

### Claude에게 주는 설명
```text
장면을 블록 장난감 인형극처럼 적는 JSON이다. 숫자 좌표가 아니라 이름으로 '누가 언제 어디로 가서 무엇을 한다'를 적으면 엔진이 거리·걸음·관절·카메라를 셈해 3D로 그린다.
{"version":2, "set":{...}, "things":[...], "cast":[...], "acts":[...], "camera":[...], "note":"무엇을 보이려는 장면인지 한 줄"}
set: kind=room(거실(나무 바닥, 벽, 창)), yard(마당(잔디, 울타리, 나무)), street(길거리(찻길, 보도, 건물)), field(들판(풀밭, 언덕, 나무)), shop(가게(타일 바닥, 진열장)), rooftop(옥상(난간, 물탱크, 실외기, 빨랫줄, 뒤로 도시)), hallway(아파트 복도(문 여럿, 계량기, 우산, 창밖)), bathroom(욕실(타일, 세면대, 욕조, 샤워기)), kitchen(부엌(싱크대, 가스레인지, 찬장, 냉장고)), office(사무실(책상, 모니터, 의자)), meeting(회의실(긴 탁자, 의자 줄, 칠판)), elevator(엘리베이터 안(좁다. 둘셋까지)), alley(골목(벽돌 빌라, 전봇대)), moon(달 위(잿빛 땅과 구덩이, 둥근 지평선, 검은 하늘의 별과 작은 지구. door를 두면 달 위의 작은 집이 함께 선다)), studio(배경 없는 한 색 바탕(물건·원리를 보일 때)); time=day(낮), evening(저녁(노을)), night(밤); tone=warm(따뜻하게), clear(맑게), cool(서늘하게), pink(분홍빛); wall·floor=빛깔(없어도 됨); decor=false면 딸린 장식을 뺀다; flood={"height":물 높이 m(발목 0.1, 어른 무릎 0.35, 허리 0.65, 가슴 0.9), "from":처음 높이(기본 0), "start"·"end":0~1, "color", "waves":0~1}(방·마당이 물이나 국물에 잠김. 앞 장면에서 이미 찼으면 from을 height와 같게. 방을 채우는 물은 build가 아니라 이것으로); moon=big(하늘에 크게 뜬 보름달(yard·street·field·rooftop·alley의 밤이나 저녁)), roof(5층 빌라 옥상에 6층처럼 얹힌 큰 달과 옥상에서 달까지 이은 사다리(alley·street의 밤)). 창·화분 같은 장식은 세트에 이미 있으니 things에는 이야기에 필요한 것만 적는다.
빛깔: 이름(white, cream, beige, sand, brown, dark brown, black, gray, light gray, dark gray, silver, gold, red, orange, yellow, green, dark green, mint, teal, sky, blue, navy, purple, lavender, pink, coral) 또는 "#rrggbb".
자리(at·to): "center" · "left" · "right" · "front" · "back" · "front left" · "front right" · "back left" · "back right"(화면에서 본 칸. back은 멀리) · {"by":이름,"side":"left"}(그 곁. side는 화면 쪽이고 없으면 그것의 앞) · {"on":이름} · {"in":이름} · [x,z](m, x는 오른쪽·z는 화면 앞. 꼭 필요할 때만. 방은 가로·세로 약 -2~2). 이름만 적으면 그 곁이다.
things: {"id":영어 이름, "kind", "at", "face"(보는 쪽: front|back|left|right 또는 이름), "size"(0.3~3배), "color", "accent"(둘째 빛깔)}. 최대 24개
  - 위에 놓을 수 있는 것: sofa(소파), chair(의자), bench(긴 의자), bed(침대), table(탁자), low_table(낮은 탁자), counter(계산대·조리대), shelf(선반장), plate(접시), box(상자), rock(돌), boat(배. 위에 서거나 앉아 함께 움직인다), sink(싱크대), stove(가스레인지), washbasin(세면대와 거울), bathtub(욕조), office_desk(모니터 놓인 사무 책상), office_chair(사무 의자), long_table(긴 회의 탁자), water_tank(옥상 물탱크), outdoor_unit(에어컨 실외기), kimchi_box(김치통), build(목록에 없는 것을 parts로 직접 지음)
  - 앉을 수 있는 것: sofa(소파), chair(의자), bench(긴 의자), bed(침대), office_chair(사무 의자)
  - 그 밖: fridge(냉장고), lamp(키 큰 전등), tv(텔레비전), plant(화분), tree(나무), pine(뾰족한 나무), bush(덤불), flower(꽃), fence(울타리), house(집), dog_house(개집), car(차), street_lamp(가로등), sign(세운 간판(글자 없음)), mailbox(우체통), copier(복사기), clothesline(빨래 널린 빨랫줄), utility_pole(전봇대), bin(쓰레기통), ladder(이어 붙인 아주 긴 사다리. 바닥에 서서 화면 위로 끝없이 올라간다(밖에서만))
  - 바닥에 까는 것: rug(깔개), cushion(방석·쿠션), pet_bed(반려동물 침대), mat(발판·매트)
  - 벽에 붙는 것: door(문), window(창), picture(액자), cupboard(찬장), shower(벽 샤워기), towel(걸린 수건), board(흰 칠판), meter(계량기), doorbell(초인종. at을 {"by":문}으로 하면 문 옆에 붙는다)
  - 안에 담는 것(fill: none|kibble|water|milk|rice|soup|coffee|ramen|broth|noodles|kimchi): bowl(밥그릇·그릇), cup(컵), pot(냄비), box(상자), basket(바구니), bathtub(욕조), water_tank(옥상 물탱크), bucket(양동이), mortar(절구. 하얀 떡 반죽이 담겨 있다)
  - 물거나 들 수 있는 것: bowl(밥그릇·그릇), plate(접시), cup(컵), pot(냄비), bottle(병), can(깡통), box(상자), bag(봉지·자루), basket(바구니), gift(선물 상자), kibble(사료 한 입), bone(뼈다귀), bread(빵), apple(사과), fish(생선), cake(케이크), ball(공), book(책), phone(휴대폰), letter(편지·종이), coin(동전), clock(시계), umbrella(접은 우산), bucket(양동이), noodle_block(마른 라면 면 덩어리), ramen_bag(라면 봉지), soup_packet(스프 봉지), noodle_pile(수북이 쌓인 익은 면 더미. moves의 grow로 부푼다), kimchi_box(김치통), chopsticks(젓가락), broom(빗자루), stick(긴 막대), back_scratcher(효자손), ladle(국자), spatula(뒤집개), pestle(절굿공이), rice_cake(하얀 떡), build(목록에 없는 것을 parts로 직접 지음)
  - 흐르는 것: stream(물줄기. at에서 to까지 자라며 흐름), smoke(연기·김. 피어오름), fire(불. 일렁임)
  - 물건에는 더 적을 수 있다: "lift"(바닥이나 놓인 곳에서 띄울 높이 m), "moves"·"sway"·"show"(시간에 따라 바뀜. build의 조각에도 하나하나 쓴다. 인물에는 못 쓴다).
  - 음식: 그릇·냄비·양동이·욕조·물탱크의 fill에 ramen(국물 라면. 달걀·파가 얹힘)·noodles(건진 면)·broth(라면 국물)·kimchi를 쓴다. topping은 얹는 것 목록: egg(달걀), scallion(파), kimchi(김치), noodle_block(마른 면 덩어리). 예: {"id":"pot","kind":"pot","fill":"water","topping":["noodle_block"]}. 젓가락에 걸린 면은 {"kind":"chopsticks","fill":"noodles"}. 면을 build로 짓지 않는다.
  - 손에 잡을 물건은 탁자나 바닥에 놓는다. lift로 공중에 띄워 두고 grab·reach·eat를 하면 엔진이 가까운 탁자나 바닥에 내려놓는다(물에 떠 있는 것은 sway float). 처음부터 손에 들고 있으면 "at":{"by":그 사람}, "lift":0.65에 두고 start 0에 grab한다.
    - moves: [{"start":0~1, "end":0~1, "to":가서 놓일 자리 | "shift":[오른쪽,위,앞] m(처음 자리에서), "grow":몇 배(숫자 하나나 [너비,높이,깊이], 처음 크기 기준), "hold":커질 때 붙박인 쪽(bottom|top|left|right|front|back|center. 기본 bottom), "turn":[x,y,z] 도, "pace":soft(천천히 떠나 천천히 멈춤), even(같은 빠르기), fall(점점 빨라져 떨어지고 살짝 튐)}]. 적은 것만 바뀌고 다음 줄까지 그대로 있는다. 조각에는 to 대신 shift. 최대 8줄. 스스로 움직이는 것에만 쓴다(인물이 옮기는 것은 grab·drop).
    - sway: float(물에 뜬 듯 오르내리며 기우뚱. set.flood가 있으면 차오르는 물을 타고 함께 오른다), wobble(젤리·면처럼 출렁출렁), shake(덜덜 떨림). 세기는 {"how":"float","size":0~1}.
    - show: [언제부터,언제까지]. 그 밖의 때는 없다. 나타날 때 톡 커지고 사라질 때 톡 줄어든다.
    - 움직이는 물건 위의 인물과 물건은 함께 움직인다(탈것). 배에 태우기: {"id":"boat","kind":"boat","at":"left","sway":"float","moves":[{"start":0,"end":0.9,"to":"right"}]}, 인물은 "at":{"on":"boat"}. 타고 있는 동안에는 walk를 쓰지 않는다(쓰면 내린다).
  - 흐르는 것 stream·smoke·fire는 흐름·일렁임이 저절로 나온다. at에 {"on":이름}을 쓰면 물건이나 사람 머리(stream은 입) 위에서 난다. size로 굵기·크기, show로 언제 나올지.
    - 물줄기: {"id":"water","kind":"stream","at":"left","lift":1.2,"to":{"in":"pot"},"arc":0.2,"show":[0.2,0.8]}. at에서 나와 to까지 자라며 떨어진다. to가 없으면 바로 아래 바닥. arc는 위로 솟는 높이 m. 사람 머리·몸에 닿으면 갈라져 흘러내린다. at에 {"on":"shower"}(sink·washbasin도)를 쓰면 그 물 나오는 데서 떨어진다.
    - 냄비의 김: {"id":"steam","kind":"smoke","at":{"in":"pot"},"color":"white","size":0.6} · 불: {"id":"flame","kind":"fire","at":"right","moves":[{"start":0.2,"end":0.7,"grow":2.5}]}
    - 떨어지는 것: {"id":"apple","kind":"apple","at":"center","lift":2,"moves":[{"start":0.2,"end":0.35,"to":"center","pace":"fall"}]} · 부풀어 넘치는 면: {"id":"heap","kind":"noodle_pile","at":{"in":"pot"},"sway":"wobble","moves":[{"start":0,"end":0.8,"grow":[1.4,2.2,1.4]}]}
  - build의 parts: [{"shape":box|ball|rod|tub, "size":[너비,높이,깊이] m, "at":[오른쪽,가운데 높이,앞] m, "color", "round":0~1(모서리 둥글기), "turn":[x,y,z] 도, "top":위쪽 굵기 비율(rod·tub), "finish":matte|wood|metal|fur|glow}]. 바닥은 높이 0. 어른 키가 1.4m, 강아지 키가 0.7m다. 최대 60조각
cast: {"id", "kind":dog(강아지), cat(고양이), adult(어른), child(아이), rabbit(토끼(두 발로 서서 손을 쓰고, 사람이 하는 행동을 모두 한다)), "at", "face", "pose":stand(서기), sit(앉기), lie(엎드리기·눕기), sleep(잠자기), "size"(0.5~1.6배)}. 최대 5명
  - 동물의 생김새: color(털), belly(배·주둥이), socks(발), ears(귀 처짐·쫑긋: floppy|pointed), pattern(얼룩·줄무늬: none|patch|stripes), collar(목걸이(인식표가 달림))
  - 사람의 생김새: top(윗옷), bottom(바지), shoes(신), skin(살갗), hair(머리 모양. perm은 뽀글 파마, chignon은 쪽진 머리: short|long|bun|tails|cap|none|perm|chignon), hair_color(머리색), cap(모자(hair가 cap일 때)), apron(앞치마), sleeves(소매: long|short), glasses(안경: true|false), old(노인: 주름·흰 눈썹·굽은 등. 머리도 light gray나 white로: true|false), beard(콧수염·턱수염·덥수룩: none|mustache|goatee|full), beard_color(수염색. 없으면 머리색), brows(눈썹색. 없으면 머리색), outfit(정장(깃·넥타이. 빛깔은 top·bottom)·잠옷: plain|suit|pajamas), tie(넥타이), helmet(안전모), badge(목에 건 사원증: true|false)
  - 토끼의 생김새: color(털), ears(귀 쫑긋·한쪽이 접힘: up|bent), top(조끼), apron(앞치마), headband(머리띠), glasses(안경: true|false)
acts: {"who":이름, "do":행동, "start":0~1, "end":0~1, ...}. 시각은 장면 길이의 비율이다. 최대 40개. 행동:
  - walk: 걸어감. 너무 멀면 저절로 뛴다 [to 꼭 · via 써도 됨 · face 써도 됨] *
  - run: 뛰어감 [to 꼭 · via 써도 됨 · face 써도 됨] *
  - turn: 제자리에서 to 쪽으로 몸을 돌림 [to 꼭] *
  - stand: 일어섬·멈춰 섬 *
  - sit: 앉음. on이 있으면 그 위에(바로 앞까지 먼저 walk) [on 써도 됨] *
  - lie: 엎드림(사람은 누움). on도 됨 [on 써도 됨] *
  - sleep: 엎드려 눈을 감고 잠 [on 써도 됨] *
  - eat: 그릇의 것이나 손·입에 든 것을 먹음 [what 꼭] *
  - grab: 동물은 입으로 물고 사람은 손으로 듦. 그 뒤로 계속 들고 다님 [what 꼭] *
  - drop: 든 것을 내려놓음. to가 없으면 바로 앞 바닥 [what 써도 됨 · to 써도 됨] *
  - pour: 든 것(what)을 to 위로 들어 기울여 부음. 물줄기가 든 것의 입에서 나와 to 안으로 떨어지고 to가 차오른다. fill은 붓는 것(안 적으면 든 것에 맞게), makes는 다 부은 뒤 to에 담긴 것(안 적으면 저절로) [to 꼭 · what 써도 됨 · fill 써도 됨 · makes 써도 됨] (사람·토끼만) *
  - add: 든 것(what)을 to 안에 넣음. 라면 봉지·면·스프·김치처럼 섞이는 것은 안으로 들어가 사라지고 to에 담긴 것이 바뀐다. makes는 넣은 뒤 to에 담긴 것(안 적으면 저절로) [to 꼭 · what 써도 됨 · makes 써도 됨] *
  - stack: 든 것(what)을 to 위의 더미에 얹음. to는 물건이나 바닥의 자리. 여럿이 같은 to에 저마다 얹으면 빈 다음 자리에 차곡차곡 쌓인다 [to 꼭 · what 써도 됨] (사람·토끼만) *
  - knock: to(문)를 두드림. to가 초인종(doorbell)이면 손끝으로 누름. answer에 사람을 적으면 그 사람은 문 뒤에 있다가(자리는 엔진이 정함) 문이 열리고 걸어 나온다 [to 꼭 · answer 써도 됨] (사람·토끼만) *
  - pound: 절굿공이(what)를 두 손으로 들어 to(절구) 안의 떡 반죽을 쿵쿵 찧음. 끝이 반죽에 닿고 반죽이 눌리는 것은 엔진이 맞춘다. times는 찧는 횟수(안 적으면 시간에 맞게) [to 꼭 · what 써도 됨 · times 써도 됨] (사람·토끼만) *
  - climb: to(사다리)를 두 손과 두 발로 한 칸씩 올라감. 여럿이 같은 사다리를 오르면 줄지어 오른다(먼저 적은 사람이 위). start가 0이면 이미 오르는 중이다. 그 뒤로는 사다리에 남는다 [to 꼭] (사람·토끼만) *
  - steady: to(사다리) 곁에 서서 두 손으로 붙잡아 줌 [to 꼭] (사람·토끼만) *
  - strike: 든 것(what)의 끝으로 to를 쿵쿵 침. to는 ceiling(천장)·wall(벽)·floor(바닥). 닿는 자리·천장 높이·디딤대·먼지는 엔진이 맞춘다. times는 치는 횟수(안 적으면 시간에 맞게) [to 꼭 · what 써도 됨 · times 써도 됨] (사람·토끼만) *
  - give: 든 것을 to에게 건넴 [to 꼭 · what 써도 됨] *
  - reach: to 쪽으로 손(앞발)을 뻗음 [to 꼭]
  - pet: to를 쓰다듬음 [to 꼭] (사람·토끼만)
  - wave: 손을 흔듦 (사람·토끼만)
  - look: to를 바라봄. 다음 look까지 이어짐 [to 꼭]
  - tilt: 고개를 갸웃
  - nod: 고개를 끄덕임
  - shake: 고개를 저음
  - talk: 입을 움직여 말함(짖음)
  - wag: 꼬리를 흔듦 (동물만)
  - feel: mood의 표정을 지음: calm(담담함) · serious(진지함) · worry(걱정) · surprise(놀람) · sleepy(졸림) · smile(웃음) · angry(화남). 안 적으면 담담한 얼굴이고, end가 없으면 다음 feel까지 말하거나 걷는 동안에도 남는다 [mood 꼭]
  - surprise: 깜짝 놀람: 눈이 커지고 움찔 [to 써도 됨]
  - joy: 기뻐함: 웃는 눈, 들썩임
  - wary: 눈치를 봄: 몸을 낮추고 귀를 눕힘
  - *표는 몸을 다 쓰는 행동이라 한 사람 것끼리는 차례로 이어진다. 나머지(look·wag·joy·tilt…)는 걷거나 앉은 채로 겹쳐 쓴다.
  - **붓기·넣기·쌓기·문 두드리기·치기·찧기·사다리 오르기는 행동 하나로 적는다**(물줄기·차오름·열리는 문·쌓이는 자리·닿는 천장과 반죽·짚는 사다리 칸은 엔진이 그린다. stream·show·moves로 흉내 내지 않는다). 곁까지 걸어가는 것도 2m 안이면 저절로 한다. pour·add·stack·strike·pound는 what에 적은 것을 처음부터 들고 있는 것으로 보므로 grab이 없어도 된다(놓여 있던 것을 집어서 하려면 grab을 먼저).
    - 붓기: {"who":"mom","do":"pour","what":"bottle","to":"pot","fill":"water","start":0.1,"end":0.7}. 받는 것의 fill에는 **붓기 전에** 담겨 있던 것만 적는다(비었으면 적지 않는다).
    - 넣기: {"who":"mom","do":"add","what":"bag","to":"pot","makes":"ramen","start":0.2,"end":0.6}. 봉지를 기울여 면만 쏟으려면 라면 봉지를 pour한다.
    - 문 두드리기: things에 {"id":"door","kind":"door","at":"center"}, {"who":"dad","do":"knock","to":"door","answer":"neighbor","start":0,"end":0.6}. 나온 사람의 talk·feel은 end 뒤에 적는다.
    - 초인종 누르기: things에 {"id":"door","kind":"door","at":"center"}, {"id":"bell","kind":"doorbell","at":{"by":"door"}}, {"who":"dad","do":"knock","to":"bell","answer":"bunny","start":0,"end":0.6}. 달 위(set moon)에서도 똑같이 적는다.
    - 떡 찧기: things에 {"id":"mortar","kind":"mortar","at":"center"}, {"id":"pestle","kind":"pestle"}, {"who":"bunny","do":"pound","what":"pestle","to":"mortar","start":0}. 찧으면서 talk도 된다.
    - 사다리 오르기: set에 "moon":"big", things에 {"id":"ladder","kind":"ladder","at":"center"}, 오를 사람마다 {"who":"dad","do":"climb","to":"ladder","start":0}, 붙잡아 줄 사람은 {"who":"mom","do":"steady","to":"ladder","start":0}. 화면에서 크게 보이게 오르는 사람은 둘까지가 알맞다.
    - 매트 깔기: mat은 손에 들 수 없으니 얇은 판을 build로 지어 들고 있다가 내려놓는다. things에 {"id":"pad","kind":"build","at":{"by":"mom"},"lift":0.65,"parts":[{"shape":"box","size":[0.62,0.04,0.56],"at":[0,0.02,0],"color":"mint"}]}, {"who":"mom","do":"grab","what":"pad","start":0,"end":0.02}, {"who":"mom","do":"drop","what":"pad","to":[0.4,0.2],"start":0.1,"end":0.4}.
    - 큰 달: set에 "moon"을 적으면 look의 to와 camera의 look에 "moon"을 쓸 수 있고(달을 올려다봄), camera를 비워 두면 사람과 달을 함께 담는다. 빌라에 얹힌 달만 보이려면 {"set":{"kind":"alley","moon":"roof"},"camera":[{"look":"moon"}]}.
    - 쌓기: 저마다 제 봉지를 들고 {"who":"dad","do":"stack","what":"bag1","to":"table"}, {"who":"mom","do":"stack","what":"bag2","to":"table"}처럼 to를 같게 적는다.
    - 치기: {"who":"dad","do":"strike","what":"broom","to":"ceiling","times":3,"start":0.1,"end":0.7}. what은 손에 드는 것이면 무엇이든(broom·stick·back_scratcher·ladle·spatula가 알맞다). 천장·벽은 안(room·shop·hallway·bathroom·kitchen·office·meeting·elevator)에만 있다. **천장을 build의 판이나 상자로 흉내 내지 않는다**: 이 행동을 쓰면 벽과 이어진 천장이 화면에 보이고, 손이 닿지 않으면 엔진이 천장을 낮추거나 디딤대를 놓는다.
    - 문을 열었더니 안에서 치고 있는 장면: 문 밖이 아니라 **집 안**에서 보여 준다. things에 {"id":"door","kind":"door","at":"left","open":1}, 문을 연 사람은 {"at":{"by":"door"}}에서 치는 사람을 look하고, 치는 사람은 "right"에서 start 0부터 strike한다.
  - 멀리 있는 것을 물거나 앉으려면 먼저 walk로 그 곁에 간다. 문 것은 drop·give를 할 때까지 저절로 따라다닌다. 거리에 비해 시간이 짧으면 뛰고, 그래도 모자라면 덜 간다(보통 걸음은 1초에 강아지 0.7m·어른 0.9m).
  - 5초 장면이면 큰 행동은 2~4개가 알맞다. 첫 1초 안에 눈에 띄는 움직임을 두고, 끝에는 0.5초쯤 표정을 보여 준다. 가만있는 인물에게도 look 하나는 준다.
  - 숨쉬기·눈 깜박임·작은 흔들림, 걸을 때 늦게 따라오는 귀와 머리카락은 엔진이 저절로 넣으니 적지 않는다. pet은 손이 닿지 않으면 조금 다가가서 쓰다듬는다(멀면 walk를 먼저).
camera: [{"start":0, "look":이름 또는 [이름들], "size":all(모두 보이게), full(온몸), knee(무릎 위), face(얼굴), detail(물건·손·입 아주 가까이), "from":auto|front|front left|front right|left|right, "height":low(바닥 가까이), eye(눈높이), high(조금 위), top(거의 위에서), "move":still(멈춤), follow(따라감), in(다가감), out(물러남), orbit(옆으로 돎)}]. **size·from·height는 적지 않는 것이 기본이다**: 엔진이 찍을 사람들이 화면에 꽉 차고 행동하는 사람의 얼굴이 보이는 크기와 쪽을 고른다. 얼굴만·물건만 크게처럼 꼭 정할 까닭이 있을 때만 적는다(적으면 그대로 따른다). 보통 하나, 최대 4개(start마다 컷이 바뀐다). 자막은 화면 높이 50~65%에 얹히므로 엔진이 주인공을 그 위에 둔다.
하지 말 것: 글자·간판 문구·로고(그릴 수 없다), 여섯 명 넘는 무리, 화면 밖에서 벌어지는 일.
보기: {"version":2,"set":{"kind":"room","time":"day","tone":"warm"},"things":[{"id":"bowl","kind":"bowl","at":"back left","color":"silver","fill":"kibble"},{"id":"bite","kind":"kibble","at":{"in":"bowl"}},{"id":"sofa","kind":"sofa","at":"right","face":"left"}],"cast":[{"id":"dog","kind":"dog","at":{"by":"bowl"},"face":"bowl","color":"orange","collar":"red"},{"id":"mom","kind":"adult","at":{"on":"sofa"},"pose":"sit","hair":"long"}],"acts":[{"who":"dog","do":"eat","what":"bowl","start":0,"end":0.16},{"who":"dog","do":"grab","what":"bite","start":0.16,"end":0.28},{"who":"dog","do":"walk","to":{"by":"mom"},"start":0.3,"end":0.68},{"who":"dog","do":"drop","start":0.7,"end":0.82},{"who":"dog","do":"look","to":"mom","start":0.82},{"who":"dog","do":"wag","start":0.66},{"who":"mom","do":"look","to":"dog","start":0.3}],"camera":[{"look":"dog","move":"follow"}]}
```
