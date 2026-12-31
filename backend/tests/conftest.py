import os
import tempfile
import threading

# app 모듈을 불러오기 전에 설정해야 한다 (설정과 DB 연결이 import 시점에 만들어진다).
_tmp = tempfile.mkdtemp(prefix="blog-auto-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
os.environ["AI_PROVIDER"] = "fake"
# .env의 잠금 비밀번호가 컨테이너로 들어와도 테스트는 잠금 없이 돈다. 인증 테스트는 각자 비밀번호를 넣는다.
os.environ["APP_PASSWORD"] = ""
# 컨테이너 안에서 돌려도 실제 알림 메일·슬랙을 보내지 않는다
for _key in ("NOTIFY_EMAIL_USER", "NOTIFY_EMAIL_APP_PASSWORD", "SLACK_BOT_TOKEN"):
    os.environ[_key] = ""
os.environ.setdefault("TRIAL_WEB_APPLY", "false")  # 운영과 같게 꺼짐. 웹 신청을 시험하는 테스트만 web_apply_on으로 켠다
# 체험단 잠시 멈춤(운영 기본값은 켬)은 꺼 두고 기존 흐름을 시험한다. 멈춤을 시험하는 테스트만 trials_paused_on으로 켠다
os.environ.setdefault("TRIALS_PAUSED", "false")
# 진짜 구글·유튜브(#226)와 메타(#262)를 부르지 않는다. 부르는 시험은 tests/fake_google.py·fake_meta.py의 가짜 서버로 바꾼다
for _key in ("GOOGLE_AUTH_URL", "GOOGLE_TOKEN_URL", "GOOGLE_REVOKE_URL", "YOUTUBE_API_BASE", "META_AUTH_URL", "META_GRAPH_BASE"):
    os.environ[_key] = "http://127.0.0.1:9"

import pytest  # noqa: E402

_db_ready = False
TEST_ASIDE_PROFILE = "test-profile"
# 앱이 고리로 돌리는 스레드. 시험 뒤에 남으면 같은 프로세스의 다음 시험 줄을 가로챈다(#256)
APP_LOOP_THREADS = ("social-upload", "codex-login", "shortform-side", "heartbeat", "worker-watch")


@pytest.fixture(autouse=True)
def no_app_thread_left():
    """시험이 띄운 앱 스레드가 남으면 그 시험을 실패시킨다. 맨 먼저 둬서 다른 정리가 끝난 뒤에 본다."""
    before = set(threading.enumerate())
    yield
    left = [t for t in threading.enumerate() if t not in before and t.name in APP_LOOP_THREADS]
    for thread in left:
        thread.join(1)  # 멈추라고 한 스레드가 끝나는 틈
    names = sorted(t.name for t in left if t.is_alive())
    assert not names, f"시험이 끝났는데 앱 스레드가 남았다: {names}"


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


@pytest.fixture(autouse=True)
def reset_logins(monkeypatch, local_user_with_aside_profile):
    """로그인 상태(service_logins)를 테스트마다 비우고 알림 보내기를 막는다(docs/tasks/login-state.md).

    한 테스트가 '풀림'으로 남기면 다음 테스트의 신청·자동 작업이 막히고, SQLite는 계정을 지워도 상태가 남아
    같은 id를 다시 쓸 때 이어진다. 보낸 알림은 이 고정값(목록)으로 볼 수 있다.
    """
    from sqlalchemy import delete

    from app import logins, models
    from app.db import SessionLocal

    def wipe():
        with SessionLocal() as session:
            session.execute(delete(models.ServiceLogin))
            session.commit()

    sent = []
    monkeypatch.setattr(logins, "dispatch", lambda text, *, subject, to: sent.append((subject, text, to)))
    wipe()
    yield sent
    wipe()


@pytest.fixture
def web_apply_on(monkeypatch):
    """무신사 웹 신청(TRIAL_WEB_APPLY)을 켠다. 운영 기본값은 꺼짐이라, 웹 신청 흐름을 시험하는 테스트만 이 fixture를 쓴다."""
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "trial_web_apply", True)


@pytest.fixture
def trials_paused_on(monkeypatch):
    """체험단 잠시 멈춤(TRIALS_PAUSED)을 켠다. 운영 기본값은 켬이지만 테스트는 꺼 두고, 멈춤을 시험하는 테스트만 이 fixture를 쓴다."""
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "trials_paused", True)


@pytest.fixture
def client():
    """앱을 띄운 TestClient(여러 파일이 같이 쓴다, 2026-12-03 모음). 다른 준비가 필요한 파일은 자기 client를 따로 둔다."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c
