"""슬랙 알림(docs/INFRA.md 0-4). 공용 채널 또는 사람(멤버 ID)에게 DM으로 보낸다.

- 토큰은 설정(SLACK_BOT_TOKEN)에서만 읽고 로그에 남기지 않는다. 비어 있으면 아무것도 보내지 않는다.
- 알림이 실패해도 앱 동작은 멈추지 않는다(예외를 밖으로 내지 않고 False를 돌려준다).
- 시험: python -m app.notify test ["보낼 말"] [--to U…|C…]
"""

import json
import logging
import sys
import urllib.error
import urllib.request

from app.config import get_settings

logger = logging.getLogger("app.notify")

API_URL = "https://slack.com/api/chat.postMessage"
TIMEOUT_SECONDS = 10
MAX_TEXT = 3000  # 슬랙 한 블록 글자 한도보다 넉넉히 작게


def enabled() -> bool:
    return bool(get_settings().slack_bot_token.strip())


def send(text: str, *, to: str | None = None) -> bool:
    """to가 없으면 공용 채널(SLACK_CHANNEL_ID), 있으면 그 채널·멤버(U…, DM)에게 보낸다. 보냈으면 True."""
    settings = get_settings()
    token = settings.slack_bot_token.strip()
    target = (to or settings.slack_channel_id).strip()
    if not token or not target or not text.strip():
        return False
    body = json.dumps({"channel": target, "text": text.strip()[:MAX_TEXT], "unfurl_links": False}).encode()
    request = urllib.request.Request(API_URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8",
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
        print("사용법: python -m app.notify test [\"보낼 말\"] [--to U…|C…]")
        return 2
    args = args[1:]
    to = None
    if "--to" in args:
        i = args.index("--to")
        to = args[i + 1] if i + 1 < len(args) else None
        args = args[:i] + args[i + 2:]
    text = args[0] if args else "써봄 알림 시험이에요. 이 메시지가 보이면 슬랙 연결이 된 거예요."
    if not enabled():
        print("SLACK_BOT_TOKEN이 비어 있어요(.env에 넣고 컨테이너를 다시 만드세요: docker compose up -d)")
        return 1
    ok = send(text, to=to)
    print("보냈어요" if ok else "못 보냈어요. 로그의 '슬랙 알림' 줄을 보세요(채널에 앱을 초대했는지, 채널 ID가 맞는지)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
