"""체험단 테스트 공용: 무신사 로그인 상태(service_logins)를 테스트마다 비운다.

한 테스트가 '풀림'으로 남기면 다음 테스트의 신청·자동 고르기가 막히므로, 체험단 테스트 모듈이
`from tests.trial_logins import reset_logins  # noqa: F401` 로 가져다 쓴다(autouse). 실제 메일은 보내지 않는다.
"""

import pytest
from sqlalchemy import delete

from app import logins, models
from app.db import SessionLocal


def _wipe():
    with SessionLocal() as session:
        session.execute(delete(models.ServiceLogin))
        session.commit()


@pytest.fixture(autouse=True)
def reset_logins(monkeypatch):
    sent = []
    monkeypatch.setattr(logins, "dispatch", lambda text, *, subject, to: sent.append((subject, text, to)))
    _wipe()
    yield sent
    _wipe()
