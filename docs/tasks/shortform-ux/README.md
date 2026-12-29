# 숏폼 화면 점검 (이슈 #196 1부, 2026-12-29)

처음 쓰는 사람 눈으로 숏폼 화면을 목록부터 올리기까지 따라간 기록이다. **찾은 것과 고칠 방법의 표는 이슈 #196 댓글에 있다.** 여기에는 다시 돌리는 법과 화면 그림만 둔다.
데이터는 모두 가짜다(가짜 AI 답, 색칠한 그림, 삐 소리 목소리). 운영 앱·서버·실제 AI는 부르지 않는다. 앱 코드는 고치지 않았다.

## 다시 돌리기

```
cd frontend && npm ci && npx next build && npx next start -H 127.0.0.1 -p 3000      # 터미널 1
cd backend && AUDIT_DIR=<빈 임시 폴더> python ../docs/tasks/shortform-ux/audit_server.py   # 터미널 2 (ffmpeg, 나눔글꼴 필요)
cd docs/tasks/shortform-ux && AUDIT_DIR=<같은 폴더> node flow_combo.mjs absurd doll none  # 터미널 3 (playwright 필요)
```

- `audit_server.py`: 진짜 백엔드를 임시 SQLite로 띄우고 바깥 것(Codex 그림·노트북 움직임 프로그램·뮤즈·영상 합치기)만 가짜로 바꾼다. 워커는 `/audit/step`으로 한 걸음씩 밀어 기다리는 화면을 멈춰 놓고 본다. 가짜로 만들 수 없는 상태는 `/audit/patch`로 DB에 넣는다.
- `lib.mjs`: 휴대폰(390px)·PC(1280px)로 찍고, 버튼 크기·주 버튼 자리·"안내가 말한 [버튼]이 화면에 있는가"를 잰다. 잰 값은 `<폴더>/shots/*.json`.
- `flow_photo.mjs`(담백하게×사진), `flow_combo.mjs <분위기> <느낌> <none|muse>`(나머지 조합): 주제부터 올리기까지.
- `states_script.mjs`·`states_doll.mjs`·`states_muse.mjs`·`states_more.mjs <voice|look|paste>`: 실패·기다림·돌아가기·막힘. `states_script.mjs`의 완성한 편 다시 쓰기와 `states_more.mjs`는 앞의 스크립트가 만든 편을 쓴다.
- `verify.mjs`: 표에 적은 것 가운데 몇 가지를 한 번 더 눌러 확인.
- `sheet.py <부모 폴더> <낼 폴더>`: 찍은 화면에서 볼 자리만 잘라 `shots/`의 그림을 만든다(서버 세 개를 `run1`~`run3` 폴더로 띄웠을 때).

## 화면 그림 (`shots/`)

`01`~`17`은 표의 그림 번호, `combo-*`는 분위기 2 × 그림 느낌 3 조합의 대본 확인·그림·영상 확인·올리기(위 1500px)이다. 그림 색 수를 줄여서 색이 실제와 조금 다르다.
