"""상품 후기(docs/tasks/product-reviews.md). 2026-12-02 app/reviews.py·app/review_agent.py를 이 패키지로 나눴다(옮기기만).

- api.py: 후기 사용자 API(/api/reviews: 만들기·고치기·사진·첨삭 요청·승인·취소)
- polishing.py: 첨삭 요청 만들기(peer_texts·style_samples·polish_request). 워커가 쓴다
- syncs_api.py: 사용자용 가져오기 API(/api/reviews/syncs*)
- agent_api.py: 연결기용 API(/api/reviews/agent/*: 등록·가져오기·다른 구매자 리뷰·로그인 확인)
- syncs.py: 가져오기 공통(상태 닫기, 오래된 작업 정리, 다른 구매자 리뷰 단계)
- daily.py: 하루 한 번 자동 가져오기
- coupang.py: 쿠팡 주소·키 해석
- clock.py: 연결기·가져오기 코드가 함께 보는 시계

예전 `app.reviews` 모듈의 이름은 아래에서 그대로 다시 내보낸다(`from app import reviews`, `from app.reviews import router`).
그래서 `app.reviews.polish`는 예전처럼 첨삭 요청 라우트 함수다(첨삭 모듈 이름이 polishing인 이유).
연결기 쪽 이름은 예전 경로 `app.review_agent`가 다시 내보낸다. 새 코드는 실제 모듈에서 가져온다.
"""

from app.reviews.api import (  # noqa: F401
    add_photos, ANSWERS_MAX_BYTES, APPROVABLE, approve, APPROVED, ApproveIn, _blur_flags, cancel,
    _check_answers, _check_date, _check_kind, _check_len, _check_platform, _check_rating, _check_survey,
    _check_url, create_review, delete_review, DRAFT, DRAFT_MAX, EDITABLE, _editable, FAILED, _fill_blanks,
    FINAL_MAX, first_option, from_trial, FromTrialOut, _get, get_photo, get_review, KINDS, list_reviews, logger,
    manual_only_message, read_rules, TRIAL_REVIEW,
    MANUAL_ONLY_MESSAGE, manual_posted, _mark_trial_posted, MAX_PHOTO_BYTES, MAX_PHOTOS, MIN_DRAFT_TO_POLISH,
    NEEDS_REVIEW, _out, _parse_answers, photo_path, PhotoBlurIn, PhotoOrderIn, PLATFORM_HOSTS, polish,
    POLISHABLE, POLISHED, POLISHING, POSTED, POSTING, read_settings, refresh_peers, remove_photo, _renumber,
    reorder_photos, resolve, ResolveIn, ReviewOut, ReviewPhotoOut, ReviewSettingsIn, ReviewSettingsOut,
    ReviewUpdate, router, _save_photos, save_settings, set_photo_blur, _settings_out, STATUS_LOCKED,
    SURVEY_MAX_ITEMS, SURVEY_TEXT_KEYS, TODO, _trial_defaults, _trial_info, update_review, _upload_root,
    _with_style_ref,
)
from app.reviews.polishing import (  # noqa: F401
    get_settings_row, peer_texts, polish_request, style_samples,
)
from app.reviews.api import _now  # noqa: F401
