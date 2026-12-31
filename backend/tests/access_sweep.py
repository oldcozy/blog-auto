"""주소 전체를 훑는 두 시험(test_access_login.py, test_access_accounts.py)의 도우미. 이슈 #258.

주소 목록은 손으로 적지 않고 앱의 라우터에서 뽑는다. 새 주소는 저절로 들어오고, 어떻게 부를지 모르는 것이 생기면
건너뛰지 않고 실패한다.
"""

import re
import socket
import subprocess

from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute, iter_route_contexts
from starlette.routing import Route

from app import agent_common

LOGIN_DETAIL = "로그인이 필요합니다"
AGENT_DETAIL = "PC 실행기 인증이 필요해요"


def routes(app) -> list[tuple[str, str]]:
    """앱의 모든 (방법, 주소). include_in_schema=False인 것도 들어온다.

    같은 것은 한 번만 센다. 몇몇 시험 파일이 후기·홈 라우터를 앱에 한 번 더 붙여, 전체 시험에서는 겹쳐 나온다.
    실제 요청은 먼저 붙은 것이 받으므로 두 번 부르면 지우기가 두 번째에 404가 될 뿐이다.
    """
    found = []
    for context in iter_route_contexts(app.router.routes):
        original = context.original_route
        if not isinstance(original, (APIRoute, Route)):  # 마운트·웹소켓 등
            raise AssertionError(
                f"훑는 법을 모르는 종류의 주소예요: {type(original).__name__} {getattr(original, 'path', '?')}. "
                "tests/access_sweep.py의 routes()에 부르는 법을 더해 주세요")
        path = context.path or original.path
        found += [(method, path) for method in sorted((context.methods or original.methods) - {"HEAD", "OPTIONS"})]
    return list(dict.fromkeys(found))


def is_agent(path: str) -> bool:
    return path.startswith(agent_common.AGENT_PATHS)


def fill(path: str, values) -> str:
    """주소의 {칸}을 채운다. values(칸 이름) → 값."""
    return re.sub(r"\{(\w+)(?::\w+)?\}", lambda match: str(values(match.group(1))), path)


def params(path: str) -> list[str]:
    return re.findall(r"\{(\w+)(?::\w+)?\}", path)


def schema(app) -> dict:
    return get_openapi(title="sweep", version="0", routes=app.router.routes)


def block_outside(monkeypatch) -> list[str]:
    """바깥으로 나가는 길(네트워크: 구글·AI·메일, 다른 프로그램: claude·codex·aside)을 막는다.

    앱이 예외를 삼킬 수 있으므로 시도한 것을 목록에 남긴다. 시험은 끝에 이 목록이 비었는지 본다.
    """
    tried: list[str] = []

    def refuse(what):
        tried.append(what)
        raise OSError(f"시험 중에는 바깥을 부를 수 없어요: {what}")

    monkeypatch.setattr(socket.socket, "connect", lambda self, address: refuse(f"connect {address}"))
    monkeypatch.setattr(socket.socket, "connect_ex", lambda self, address: refuse(f"connect {address}"))
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *args, **kwargs: refuse(f"getaddrinfo {host}"))
    monkeypatch.setattr(subprocess.Popen, "__init__", lambda self, args, *a, **k: refuse(f"실행 {args}"))
    return tried
