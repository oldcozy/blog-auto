"""알림(docs/INFRA.md 0-4). 지금은 Gmail(SMTP + 앱 비밀번호)로 보낸다. 슬랙 봇 토큰을 넣으면 슬랙으로도 보낼 수 있다.

- 비밀값(앱 비밀번호·봇 토큰)은 설정에서만 읽고 로그에 남기지 않는다. 설정이 비어 있으면 아무것도 보내지 않는다.
- 알림이 실패해도 앱 동작은 멈추지 않는다(예외를 밖으로 내지 않고 False를 돌려준다).
- 받는 곳: to를 주면 그곳(메일 주소, 슬랙이면 채널·멤버 ID), 없으면 공용(NOTIFY_EMAIL_TO / SLACK_CHANNEL_ID).
- 시험: python -m app.notify test ["보낼 말"] [--to 받는곳]
"""

import json
import logging
import smtplib
import ssl
import sys
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import formataddr

from app.config import get_settings

logger = logging.getLogger("app.notify")

SLACK_API_URL = "https://slack.com/api/chat.postMessage"
TIMEOUT_SECONDS = 10
MAX_TEXT = 3000
SUBJECT_PREFIX = "[써봄] "


def _email_ready() -> bool:
    settings = get_settings()
    return bool(settings.notify_email_user.strip() and settings.notify_email_app_password.strip())


def _slack_ready() -> bool:
    return bool(get_settings().slack_bot_token.strip())


def enabled() -> bool:
    return _email_ready() or _slack_ready()


def send(text: str, *, subject: str | None = None, to: str | None = None) -> bool:
    """알림 하나를 보낸다. 메일이 설정돼 있으면 메일로, 아니면 슬랙으로. 보냈으면 True."""
    text = text.strip()[:MAX_TEXT]
    if not text:
        return False
    if _email_ready():
        return _send_email(text, subject=subject, to=to)
    if _slack_ready():
        return _send_slack(text, to=to)
    return False


def _send_email(text: str, *, subject: str | None, to: str | None) -> bool:
    settings = get_settings()
    sender = settings.notify_email_user.strip()
    recipients = [a.strip() for a in (to or settings.notify_email_to or sender).split(",") if a.strip()]
    if not recipients:
        return False
    message = EmailMessage()
    message["From"] = formataddr(("써봄 알림", sender))
    message["To"] = ", ".join(recipients)
    first_line = text.splitlines()[0][:80]
    message["Subject"] = SUBJECT_PREFIX + (subject or first_line)
    message.set_content(text)
    try:
        with smtplib.SMTP_SSL(settings.notify_email_host, settings.notify_email_port,
                              context=ssl.create_default_context(), timeout=TIMEOUT_SECONDS) as smtp:
            smtp.login(sender, settings.notify_email_app_password.strip().replace(" ", ""))
            smtp.send_message(message)
    except smtplib.SMTPAuthenticationError:
        logger.warning("메일 알림 실패: 로그인 거절(앱 비밀번호 확인)", extra={"stage": "notify", "error": "auth"})
        return False
    except (smtplib.SMTPException, OSError) as exc:
        logger.warning("메일 알림 실패", extra={"stage": "notify", "error": type(exc).__name__})
        return False
    return True


def _send_slack(text: str, *, to: str | None) -> bool:
    settings = get_settings()
    target = (to or settings.slack_channel_id).strip()
    if not target:
        return False
    body = json.dumps({"channel": target, "text": text, "unfurl_links": False}).encode()
    request = urllib.request.Request(SLACK_API_URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {settings.slack_bot_token.strip()}", "Content-Type": "application/json; charset=utf-8",
    })
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 (고정 주소)
            data = json.loads(response.read().decode() or "{}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("슬랙 알림 실패", extra={"stage": "notify", "error": type(exc).__name__})
        return False
    if not data.get("ok"):
        # 예: not_in_channel(앱을 채널에 초대 안 함), channel_not_found, invalid_auth(토큰 틀림)
        logger.warning("슬랙 알림 거절", extra={"stage": "notify", "error": str(data.get("error", ""))[:80]})
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] != "test":
        print("사용법: python -m app.notify test [\"보낼 말\"] [--to 받는곳]")
        return 2
    args = args[1:]
    to = None
    if "--to" in args:
        i = args.index("--to")
        to = args[i + 1] if i + 1 < len(args) else None
        args = args[:i] + args[i + 2:]
    text = args[0] if args else "써봄 알림 시험이에요. 이 메일이 보이면 알림 연결이 된 거예요."
    if not enabled():
        print("알림 설정이 비어 있어요. .env에 NOTIFY_EMAIL_USER·NOTIFY_EMAIL_APP_PASSWORD를 넣고 "
              "컨테이너를 다시 만드세요(docker compose up -d)")
        return 1
    ok = send(text, subject="알림 시험", to=to)
    print("보냈어요" if ok else "못 보냈어요. 백엔드 로그의 '알림 실패' 줄을 보세요")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
