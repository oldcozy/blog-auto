"""예전 경로. 2026-12-02 내용은 app/reviews/ 패키지로 옮겼다(agent_api.py, syncs_api.py, syncs.py, daily.py, coupang.py).

`from app.review_agent import router, sync_router`(main.py)와 `review_agent.<이름>`으로 쓰던 곳이 그대로 동작하도록
옮긴 이름을 다시 내보내기만 한다. 새 코드는 app.reviews의 실제 모듈에서 가져온다.
시계를 바꿔 끼우는 테스트는 `app.reviews.clock.source`를 바꾼다(여기의 now를 바꾸면 효과가 없다).
"""

from app.agent_common import NO_PROFILE, authenticate_agent, online, owner_profile  # noqa: F401
from app.reviews.clock import now  # noqa: F401
from app.timeutil import KST, as_utc as _utc, kst_date as kst_day  # noqa: F401
from app.reviews.agent_api import (  # noqa: F401
    busy_clause, claim, claim_sync, _clean_peer, _clean_product_info, _delivered, _detail, expire_stale, fail,
    FailInput, IMAGE_URL, job_data, known_keys, KNOWN_KEYS_LIMIT, logger, LOGIN_WAIT_MESSAGE, LoginInput, lost_owners,
    MAX_SYNC_ITEMS, MISSING_STATUSES, _option, owned_review, owned_sync, OwnedInput, PeerProduct, PeerReview,
    PeersInput, photo, photo_path, PLATFORMS, posting_clause, PRODUCT_INFO_MAX, result, ResultInput, router,
    STALE_MESSAGE, STALE_SECONDS, sync_fail, sync_login, sync_peers, sync_result, sync_running_clause,
    SyncFailInput, SyncResultInput, UNKNOWN_MESSAGE, VANISHED, waiting_clause, _with_deadline,
)
from app.reviews.coupang import (  # noqa: F401
    COUPANG_PRODUCT_ID, COUPANG_REVIEW_URL, coupang_urls, ISO_DAY, ITEM_NUMBER, product_id, _query_value,
    REVIEW_URL_PRODUCT_ID, SYNC_KEY, SyncItem,
)
from app.reviews.daily import (  # noqa: F401
    auto_sync_on, daily_sync_eligible, DAILY_SYNC_HOUR, DAILY_SYNC_MESSAGE, ensure_daily_sync, _ever_synced, _kst_at,
    next_daily_sync_at, _resume_today, _synced_today,
)
from app.reviews.syncs import (  # noqa: F401
    expire_stale_syncs, FINAL_SYNC, _finish_peer_stage, _finish_sync, in_peer_stage, LOGIN_CHECK, _new_sync,
    LOGIN_CHECK_MESSAGE, _notify_daily_failure, PEER_READING, PEER_REVIEWS_MAX, PEER_STATUSES, peer_targets,
    PEER_TARGETS_MAX, PEER_TEXT_MAX, sync_output, SYNC_PLATFORMS, SYNC_STALE_SECONDS,
)
from app.reviews.syncs_api import (  # noqa: F401
    cancel_sync, current_sync, _login_state, start_login_check, start_sync, sync_router, SyncStartInput,
)
