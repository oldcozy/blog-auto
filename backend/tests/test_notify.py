"""슬랙 알림: 토큰이 없으면 보내지 않고, 실패해도 예외를 내지 않으며, 토큰을 로그에 남기지 않는다."""

import json
import logging
import urllib.error

from app import notify
from app.config import get_settings


class _Resp:
    def __init__(self, data: dict):
        self._data = json.dumps(data).encode()

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _settings(monkeypatch, token="xoxb-test-token", channel="C123"):
    settings = get_settings()
    monkeypatch.setattr(settings, "slack_bot_token", token)
    monkeypatch.setattr(settings, "slack_channel_id", channel)


def test_no_token_sends_nothing(monkeypatch):
    _settings(monkeypatch, token="")
    called = []
    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda *a, **k: called.append(1))
    assert notify.send("안녕") is False and called == []


def test_sends_to_channel_or_member(monkeypatch):
    _settings(monkeypatch)
    sent = []

    def fake_urlopen(request, timeout):
        sent.append((request.get_header("Authorization"), json.loads(request.data)))
        return _Resp({"ok": True})

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_urlopen)
    assert notify.send("공용 알림") is True
    assert notify.send("개인 알림", to="U999") is True
    assert sent[0][0] == "Bearer xoxb-test-token"
    assert sent[0][1]["channel"] == "C123" and sent[0][1]["text"] == "공용 알림"
    assert sent[1][1]["channel"] == "U999"


def test_failures_return_false_and_hide_token(monkeypatch, caplog):
    _settings(monkeypatch)
    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda *a, **k: _Resp({"ok": False, "error": "not_in_channel"}))
    with caplog.at_level(logging.WARNING):
        assert notify.send("x") is False

    def boom(*a, **k):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(notify.urllib.request, "urlopen", boom)
    with caplog.at_level(logging.WARNING):
        assert notify.send("x") is False
    assert "xoxb-test-token" not in caplog.text
    assert "not_in_channel" in " ".join(str(getattr(r, "error", "")) for r in caplog.records)


def test_cli_without_token(monkeypatch, capsys):
    _settings(monkeypatch, token="")
    assert notify.main(["test"]) == 1
    assert "SLACK_BOT_TOKEN" in capsys.readouterr().out
