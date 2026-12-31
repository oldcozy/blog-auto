# 조사: 쓰지 않는 코드·파일·설정 (2026-12-31, 이슈 #248)

## 결론
1. 안 쓰는 코드는 있지만 양이 적다. 함수·상수·CSS 몇십 줄, 화면이 안 부르는 API 2개, 빈 파일 1개. 안 쓰는 설정 때문에 탈이 나는 곳은 못 찾았다.
2. 더 볼 만한 것은 시험 시간이다. CI 백엔드 시험이 **16~22분**이다(제한 30분). 작업자 문서에는 "약 2분 40초"(12-14)로 적혀 있다.
3. 추천: 작은 배정 하나(빈 파일, 안 부르는 함수, 60초를 그냥 기다리는 시험 1개, 뮤즈 ▶ 모양). CI 시간이 왜 늘었는지는 따로 조사.

기준: main `8a1be66`(#227 포함). 도구(vulture, knip, 직접 만든 훑기)로 후보를 뽑고 grep으로 확인했다. 코드는 고치지 않았다.

## 찾은 것 (효과 큰 순)

### 1. 시험 시간 — 바로 만들기(60초 시험), 나머지는 따로 조사
- 직접 본 것: CI의 pytest 단계가 `f1d1a71` 15분 41초, `d4937f7` 21분 26초, `8a1be66` 21분 50초. `ci.yml`의 `timeout-minutes: 30`.
- 직접 본 것: 이 컨테이너(4코어, `-n 4`)에서 4447 통과·71 건너뜀, 12분 2초.
- 추측: 시험이 늘어서다(12-14에는 1700여 개). 어느 시험이 언제 늘렸는지는 안 봤다.

가장 오래 걸리는 열 개(`-n 4`라 서로 밀려 조금 부풀 수 있음):

| 초 | 시험(`backend/tests/`) |
|---|---|
| 60.1 | `test_shortform_rewrite.py::test_login_error_waits_and_can_be_stopped` |
| 59.5 | `test_shortform_narration.py::test_long_natural_voice_passes_and_video_keeps_all_of_it` |
| 23.3 | `test_clip_story.py::test_story_flow_script_srt_and_capcut_video` |
| 22.7 | `test_clips.py::test_flow_script_then_video` |
| 19.4 | `test_clip_effects.py::test_real_render_with_effects[strong-film]` |
| 16.4 | `test_motion_road.py::test_no_road_to_see_means_a_short_trip` |
| 14.7 | `test_muse_results.py::test_status_ip_limit_and_global_limit` |
| 14.3 | `test_cards_magazine.py::test_every_layout_and_long_texts` |
| 14.0 | `test_shortform_button_names.py::test_every_named_button_can_be_reached[render3d-plain]` |
| 13.8 | 같은 시험 `[render3d-absurd]` |

- 첫 번째(혼자 돌려도 60.1초): 가짜 로그인 오류를 내면 `worker.AUTH_PAUSE_SECONDS = 60`(`app/worker.py:41`, `:240`)만큼 **실제로 쉰다**. 시험에서 `worker._pause`를 바꿔 끼우면 끝(1줄). CI는 병렬이라 전체는 그만큼 다 줄지 않는다.
- 두 번째(혼자 53.6초): 90초가 넘는 영상을 진짜로 만든다. 그 길이를 보는 시험이라 그대로 두는 것을 추천.
- 느린 80개 안에서 합이 큰 파일: `test_motion_road.py` 138초, `test_motion_engine.py` 120초, `test_shortform_button_names.py` 76초(6개).

### 2. 화면·연결기·스크립트가 부르지 않는 API — 사용자에게 묻지 않아도 됨, 버리기(그대로 두기) 추천
- `POST /api/shortforms/{id}/voice/pace`(`app/shortform/api.py:1103`). 주석에 "화면에서는 부르지 않는다(#153)"라고 적어 둔 것. 화면 호출은 `48acd5c`(12-24)에서 없어짐.
- `POST /api/shortforms/{id}/reopen-visual`(`app/shortform/api.py:1616`). [돌아가기]가 `/back`으로 바뀐 `be8f33c`(12-24) 무렵부터 화면에서 안 부른다. `test_shortform_redraw_all.py`, `test_shortform_voice_reuse.py`가 여러 번 쓴다.
- 지우면 시험 여러 곳을 고쳐야 해서 얻는 것보다 손이 더 든다.

### 3. 어디서도 안 부르는 백엔드 함수·상수 — 바로 만들기(지우기, 작음, 40줄 안팎)
- 함수: `app/ai/reviews.py:186 notice_for`, `app/shortform/review.py:76 estimate_krw`, `app/shortform/budget.py:50 day_start`, `app/trials/daily.py:80 _made_daily_today`, `app/clips/scenes.py:289 scene_source`(같은 이름이 `shortform/motion.py`에 따로 있음. 지울 때 `scenes.py:5` 설명도).
- 상수: `trials/daily.py:32 ACTIVE`, `models.py`의 `MAX_REF_IDS`·`CLIP_STATUSES`·`CLIP_STYLES`·`CLIP_SOUNDS`·`CLIP_MAKERS`·`MEDIA_PHOTO`, `clips/captions.py`의 `GRAY`·`GOLD`, `clips/effects.py`의 `PRESET_LABELS`·`COLOR_LABELS`, `clips/render.py:444 SOUNDS`, `muse_results.py:60 VARIANT_LABELS`, `shortform/factcheck.py:29 SECONDARY_KINDS`, `shortform/sound.py:386 TRANSITION_LEVEL`, `worker_state.py:20 STATES`, `scripts/motion/blocks/places.py:293 OPEN`.
- `models.PAYMENT_OWN`, `ai/story.OLD_PARTS`는 값의 뜻을 적어 둔 것이라 두는 것을 추천.
- 언제부터인지는 하나씩 확인하지 않았다.

### 4. 시험만 쓰는 코드 — 대부분 두기
- 지워도 될 만한 것: `cover.py:966 create_cover`(앱은 `render_cover`를 씀, `test_cover.py`가 씀), `shortform/budget.py:97 check_spend`, `ai/shortform.py:1003 write_script`, `shortform/factcheck.py:817 summary`. 지우면 시험을 새 함수로 바꿔야 한다.
- 예전 이름: `ai/reviews.py`의 `REVIEW_TEXT_MIN`·`MUSINSA_TRIAL_TEXT_MAX`.
- 두기(시험이 규칙을 지키거나 상태를 비우는 것): `reset_failures`·`reset_limits`·`reset_samples`, `states.DONE_NEXT`·`PAID`, `SHOT_KINDS`, `AI_SCENES_MAX`, `style_info.MUTED`·`INK`, `ai/examples.KINDS`, `mood.SECONDS`, `scripts/motion/engine.is_nvidia`.

### 5. 프런트 — 바로 만들기(작음)
- 작은 결함: `components/MusePanel.tsx:142`의 `<span className="play">`에는 `app/clips/clips.module.css:299 .museThumb .play`(글자 크기 1.1rem)가 **닿지 않는다**. CSS 모듈은 이름을 바꿔 쓰기 때문이다(`8232aec`, 12-12). `className={css.play}`로 한 곳. 화면으로는 못 봄.
- 안 쓰는 CSS: `components/Trials.module.css`의 `.listBar`·`.barLeft`·`.applyBox`(11-17 화면 정리 때 남은 것), `app/globals.css:600`의 `.field-hint`.
- 안 쓰는 값: `MUSE_DELETE_WHAT`(`MusePanel.tsx:96`), `CLIP_STATUS_LABEL`·`clipStyleLabel`·`MUSE_STYLES`(`lib/api/clips.ts:17, 59, 231`).
- knip이 알려 준 나머지 "안 쓰는 export"는 같은 파일 안에서 쓴다. `export` 글자만 남는 것이라 버리기.
- 안 쓰는 화면 파일·npm 패키지: 없음(knip).

### 6. 파일·설정
- `frontend/core.30`: 0바이트, `b05ac25`(12-24, PR #156)에 실수로 들어옴. **바로 지우기**(1개).
- 읽지 않는 설정: `gemini_api_key`(`config.py`) 하나. "아직 쓰는 코드 없음"이라고 적어 둔 자리라 두기. `.env.example`의 이름은 모두 코드나 compose에 있다.
- 참고: 저장소 파일 53MB 가운데 `docs/`가 23MB(화면 그림, 견본 소리). 문서가 가리키는 것들이라 손대지 않는 것을 추천.

## 일부러 뺀 것
멈춘 체험단·숨긴 상품 후기의 흐름, 예비 기능 기록, `scripts/server/`, DB 리비전, `clips/block_scene.py`·`motion_recipe.py`(노트북 프로그램과 바이트까지 같게 두는 복사본, 시험이 지킴), 리뷰의 '예전 방식 사라짐' 처리(`docs/STATUS.md`에 운영 DB를 보고 지우기로 이미 적힘).

## 못 본 것
- 운영 로그·DB(어느 API가 실제로 불리는지). 저장소 밖에서 부르는 것(뮤즈 쪽, 사용자가 손으로 치는 것)은 알 수 없다.
- 응답 칸·요청 칸·클래스 메서드 가운데 안 쓰는 것, DB의 안 쓰는 칸, 파이썬 패키지 가운데 안 쓰는 것.
- 이름을 만들어 부르는 곳(`getattr`로 부르는 움직임 `_do_*`·`fx_*`, 소품 표 `MAKERS`, 화면의 `styles[...]`)은 확인한 범위에서 모두 쓰는 것으로 봤다.
