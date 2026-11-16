import os
import tempfile

# app 모듈을 불러오기 전에 설정해야 한다 (설정과 DB 연결이 import 시점에 만들어진다).
_tmp = tempfile.mkdtemp(prefix="blog-auto-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
os.environ["AI_PROVIDER"] = "fake"
# .env의 잠금 비밀번호가 컨테이너로 들어와도 테스트는 잠금 없이 돈다. 인증 테스트는 각자 비밀번호를 넣는다.
os.environ["APP_PASSWORD"] = ""

import pytest  # noqa: E402

_db_ready = False
TEST_ASIDE_PROFILE = "test-profile"


@pytest.fixture(autouse=True)
def local_user_with_aside_profile():
    """잠금 해제 모드의 기본 사용자(테스트의 '나')에 Aside 프로필을 붙여 둔다. 프로필 없는 경우는 각 테스트가 지운다."""
    global _db_ready
    from app import users
    from app.db import SessionLocal, init_db

    if not _db_ready:
        init_db()
        _db_ready = True
    with SessionLocal() as session:
        if users.real_user_count(session) == 0:
            user = users.local_user(session)
            if user.aside_profile != TEST_ASIDE_PROFILE:
                user.aside_profile = TEST_ASIDE_PROFILE
                session.commit()
    yield
