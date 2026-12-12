"""/api/* 경로를 묶는 파일. 실제 코드는 구역별 파일에 있다.

- routes_common.py: 공용 도우미·상수, 상태 확인, Codex 로그인
- posts_api.py: 글·버전·검토, 사진·대표 이미지, 홈의 블로그 카드
- style_api.py: 문체 샘플·참고 블로그
- collections_api.py: 카드뉴스 모음·카드 만들기·브랜드, 홈의 카드뉴스 카드
- clips/api.py: 클립(세로 짧은 영상)·클립 음악
- muse.py: 뮤즈 피드(docs/tasks/muse-feed.md)

등록 순서는 나누기 전과 같다(상태·Codex 로그인 → 글 → 문체·참고 블로그 → 사진·대표 이미지 → 카드뉴스), 클립은 맨 뒤.
"""
from fastapi import APIRouter

from app import collections_api, muse, posts_api, routes_common, style_api
from app.clips import api as clips_api

# 예전 `from app.routes import ...`가 그대로 동작하게 다시 내보낸다
from app.collections_api import STALE_CARDS_MESSAGE, home_cards  # noqa: F401
from app.posts_api import MAX_VERSIONS, home_blog  # noqa: F401
from app.routes_common import CANCELLED_MESSAGE, STALE_MESSAGE  # noqa: F401

router = APIRouter()
router.include_router(routes_common.router)
router.include_router(posts_api.router)
router.include_router(style_api.router)
router.include_router(posts_api.media_router)
router.include_router(collections_api.router)
router.include_router(clips_api.router)
router.include_router(muse.router)
