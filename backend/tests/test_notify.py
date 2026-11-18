"""알림: 설정이 없으면 보내지 않고, 실패해도 예외를 내지 않으며, 비밀값을 로그에 남기지 않는다(실제로 보내지 않음)."""

import json
import logging
import smtplib
import urllib.error

from app import notify
from app.config import get_settings

APP_PASSWORD = "abcd efgh ijkl mnop"


class _FakeSMTP:
    sent: list = []
    fail_login = False

    def __init__(self, host, port, context=None, timeout=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        if _FakeSMTP.fail_login:
            raise smtplib.SMTPAuthenticationError(535, b"bad")
        self.login_args = (user, password)

    def send_message(self, message):
        _FakeSMTP.sent.append((self.login_args, message))


class _Resp:
    def __init__(self, data: dict):
        self._data = json.dumps(data).encode()

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _settings(monkeypatch, *, user="me@gmail.com", password=APP_PASSWORD, to="", slack_token="", channel=""):
    settings = get_settings()
    monkeypatch.setattr(settings, "notify_email_user", user)
    monkeypatch.setattr(settings, "notify_email_app_password", password)
    monkeypatch.setattr(settings, "notify_email_to", to)
    monkeypatch.setattr(settings, "slack_bot_token", slack_token)
    monkeypatch.setattr(settings, "slack_channel_id", channel)
    _FakeSMTP.sent = []
    _FakeSMTP.fail_login = False
    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", _FakeSMTP)


def test_nothing_configured_sends_nothing(monkeypatch):
    _settings(monkeypatch, user="", password="")
    assert notify.enabled() is False
    assert notify.send("안녕") is False and _FakeSMTP.sent == []


def test_email_to_default_and_given_address(monkeypatch):
    _settings(monkeypatch, to="a@x.com, b@x.com")
    assert notify.send("무신사 로그인이 풀렸어요\n다시 로그인해 주세요", subject="로그인 풀림") is True
    assert notify.send("개인 알림", to="seul@x.com") is True
    (user, password), first = _FakeSMTP.sent[0]
    assert user == "me@gmail.com" and password == "abcdefghijklmnop"  # 앱 비밀번호의 띄어쓰기는 빼고 쓴다
    assert first["To"] == "a@x.com, b@x.com" and first["Subject"] == "[써봄] 로그인 풀림"
    assert "다시 로그인해 주세요" in first.get_content()
    assert _FakeSMTP.sent[1][1]["To"] == "seul@x.com"


def test_email_defaults_to_sender_and_subject_from_first_line(monkeypatch):
    _settings(monkeypatch)
    assert notify.send("첫 줄이 제목\n본문") is True
    message = _FakeSMTP.sent[0][1]
    assert message["To"] == "me@gmail.com" and message["Subject"] == "[써봄] 첫 줄이 제목"


def test_email_failure_returns_false_and_hides_password(monkeypatch, caplog):
    _settings(monkeypatch)
    _FakeSMTP.fail_login = True
    with caplog.at_level(logging.WARNING):
        assert notify.send("x") is False
    assert "abcd" not in caplog.text and "로그인 거절" in caplog.text


def test_slack_used_only_without_email(monkeypatch, caplog):
    _settings(monkeypatch, user="", password="", slack_token="xoxb-secret", channel="C1")
    sent = []

    def fake_urlopen(request, timeout):
        sent.append(json.loads(request.data))
        return _Resp({"ok": True})

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_urlopen)
    assert notify.send("공용") is True and sent[0]["channel"] == "C1"

    def boom(*a, **k):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(notify.urllib.request, "urlopen", boom)
    with caplog.at_level(logging.WARNING):
        assert notify.send("x") is False
    assert "xoxb-secret" not in caplog.text


def test_cli_without_settings(monkeypatch, capsys):
    _settings(monkeypatch, user="", password="")
    assert notify.main(["test"]) == 1
    assert "NOTIFY_EMAIL_USER" in capsys.readouterr().out
