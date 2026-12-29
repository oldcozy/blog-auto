# 숏폼 화면 정리 2부 ③-1: 지금 할 일과 주 버튼, 돌아가서 고치기 한 번에 (이슈 #208)

그림은 왼쪽이 고치기 전(`d4e0a83`), 오른쪽이 뒤. 휴대폰은 390×844. 세 칸짜리는 맨 위·가운데·맨 아래로 내린 모습.

## 바뀐 것
- 네 화면(대본 확인, 그림·목소리, 저화질 초안, 고화질 확인)의 맨 위에 "지금 할 일" 칸, 파란 버튼은 아래 띠에 하나.
- 버튼 자리는 `frontend/app/shortform/[id]/StepAction.tsx`의 `PLACE` 하나로 바뀐다(`"dock"` 안 2, `"top"` 안 1).
- 대본 확인 순서: 할 일 → 대본 → 그림 느낌 → 첫마디·다시 쓰기(접음).
- 영상 확인의 [그림 고치기]·[대본 고치기]를 누르면 그 단계로 바로 돌아가 고칠 수 있다. 전에는 탭만 옮겨 가서 [여기로 돌아가서 고치기]를 또 눌러야 했다. 탭으로 보기만 하면 바뀌는 것이 없다.
- 바뀌는 것 표는 "무엇을 바꾸면 무엇이 다시 만들어지나요?"로 접었다. [그래도 다시 만들기]는 접힌 칸 안에 있고 이제 늘 먼저 묻는다(전에는 바로 시작했다).

## 결과
점검 서버(가짜 AI·노트북·뮤즈)와 Chromium으로 눌러 본 것. 인형 편, 사진 편, "담백하게" 편의 세 단계와 인형 편 고화질까지 화면 10개.

| 완료 기준 | 결과 |
|---|---|
| 맨 위·가운데·맨 아래에서 주 버튼이 보이고 하나 | 10개 화면 모두 됨 |
| 맨 아래 내용이 띠에 가리지 않음 | 모두 됨(띠와의 사이 8px) |
| 영상과 재생 막대가 가리지 않음 | 됨. 화면 높이 844px에서 124px, 667px에서 71px 남음 |
| 자판이 올라왔을 때 적는 칸과 [저장] | 가리지 않음. **화면 높이를 336px 줄여 흉내 낸 것**이고 진짜 자판이 아니다 |
| 띠가 돌아올 자리에 있는 [저장]을 눌렀을 때 | 눌림(띠는 0.4초 뒤에 돌아온다) |
| 탭 키로 띠까지, 초점이 띠 뒤에 숨지 않음 | 10개 화면 모두 됨 |
| 옆 넘침 | 없음 |
| [그림 고치기]·[대본 고치기] 한 번에 | 됨(초안·고화질·담백하게 편) |
| [돌아가기 취소]로 영상까지 그대로 | 됨. 시험 `test_one_press_goes_back_ready_to_edit_and_cancel_returns_the_video` |
| 탭만 눌러 보기 | 바뀐 것 없음, 띠 없음 |
| 막혔을 때 | 띠의 버튼이 꺼지고 까닭과 가는 길이 보임(빨강·노랑 사실, 그림 빠짐, 목소리 안 정함, 들어 있는 목소리) |
| 확인 창 | 띠에서 열려도 잘리지 않음(화면 높이 520px) |
| 앱이 하는 중·뮤즈를 기다리는 중·다른 사람의 편·그만둔 편 | 띠 없음 |
| 모두 직접 올린 편 | "저화질 초안"을 말하지 않음 |
| 막 바뀐 자리를 두 번 누름 | 다음 일이 시작되지 않음(0.6초) |
| [최종 승인] | 먼저 묻는다([최종 승인하기]/[닫기]). 상자가 열린 직후의 누름과 띠를 두 번 누른 것은 승인으로 받지 않음 |
| `PLACE`를 `"top"`으로 바꿔 빌드 | 같은 10개 화면에서 버튼이 맨 위 칸에 하나, 띠 없음, 옆 넘침 없음 |

## 그림
대본 확인 ![](shots/flow3-doll-script.png)
그림·목소리 ![](shots/flow3-doll-visual.png)
영상 확인(저화질 초안) ![](shots/flow3-doll-video.png)
영상 확인(고화질) ![](shots/flow3-doll-high.png)

사진 편 ![](shots/flow3-photo-script.png) ![](shots/flow3-photo-visual.png) ![](shots/flow3-photo-video.png)
담백하게 ![](shots/flow3-plain-script.png) ![](shots/flow3-plain-visual.png) ![](shots/flow3-plain-video.png)
어두운 화면 ![](shots/flow3-dark-doll-script.png) ![](shots/flow3-dark-doll-visual.png) ![](shots/flow3-dark-doll-video.png) ![](shots/flow3-dark-plain-script.png)
PC ![](shots/flow3-pc-doll-script.png) ![](shots/flow3-pc-doll-visual.png) ![](shots/flow3-pc-doll-video.png) ![](shots/flow3-pc-plain-script.png)

## 확인하지 못한 것
진짜 휴대폰과 진짜 자판, 아이폰 Safari, 진짜 AI·노트북 프로그램·뮤즈, 운영 데이터.

## 다시 재기
`audit_server.py`와 화면 서버를 띄운 뒤(`look2.md` 끝) `node flow3_setup.mjs` → `node flow3.mjs 재기` → `node flow3.mjs 누르기`. 누르기는 편을 승인까지 해 버리므로 다시 돌릴 때는 setup부터.
전후 그림은 setup 뒤 `node flow3_shots.mjs`(전 화면은 `AUDIT_WEB_BEFORE`, 기본 3001) → `python flow3_sheet.py`. 안 1은 `PLACE=top AUDIT_WEB=<주소> node flow3.mjs 재기`.
