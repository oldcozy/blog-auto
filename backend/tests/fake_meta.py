"""시험용 가짜 메타(그래프 API). 이 컴퓨터 안에서만 뜨는 진짜 HTTP 서버이고, 연결에 쓰는 길만 안다: 그 밖의 길을 부르면 시험이 실패한다."""

import json
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

SCOPES = ["instagram_basic", "instagram_content_publish", "pages_show_list", "pages_read_engagement"]
APP_ID = "123456789012345"
APP_SECRET = "fakemetasecret0123456789abcdef"
CONFIG_ID = "987654321098765"
CODE = "AQfake-meta-code"
SHORT = "EAAfake-short-user-token"
LONG = "EAAfake-long-user-token"
PAGE = "EAAfake-page-token"
USER_ID = "555000111"
IG_ID = "17841400000000001"


def page(number: int = 1, instagram: str = IG_ID) -> dict:
    one = {"id": f"9000{number}", "access_token": PAGE if number == 1 else f"{PAGE}-{number}"}
    return one | ({"instagram_business_account": {"id": instagram}} if instagram else {})


class FakeMeta:
    def __init__(self):
        self.calls = Counter()  # 길마다 몇 번
        self.unknown: list[str] = []  # 모르는 길(시험 끝에 비어 있어야 한다)
        self.secret = APP_SECRET
        self.redirect_uri = ""
        self.scopes = list(SCOPES)
        self.pages = [page()]
        self.username = "sseobom_reels"
        self.revoked = False  # 사용자가 권한을 거뒀다: 토큰이 모두 끝난다
        self.until = 0  # 페이지 토큰의 자료 접근 기한(unix 초). 0이면 없음
        self.revoke_works = True
        self.fail: dict[str, tuple] = {}  # 길 → (상태, 번호[, 세부번호]) 또는 ("drop",)
        self.on_look = None  # 이름을 읽는 순간에 할 일
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.handle(self)

            do_POST = do_DELETE = do_GET

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def reply(self, handler, code: int, body) -> None:
        data = json.dumps(body).encode()
        handler.send_response(code)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def error(self, handler, status: int, code: int, sub: int = 0) -> None:
        """진짜처럼 message에 받은 값을 되풀이한다: 우리 로그·응답에 새면 시험이 잡는다."""
        error = {"message": f"bad {PAGE} {self.secret}", "type": "OAuthException", "code": code, "fbtrace_id": "x"}
        self.reply(handler, status, {"error": error | ({"error_subcode": sub} if sub else {})})

    def handle(self, handler) -> None:
        url = urlsplit(handler.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        bearer = (handler.headers.get("Authorization") or "").removeprefix("Bearer ")
        path = url.path.strip("/")
        name = {"oauth/access_token": "long" if query.get("grant_type") else "exchange", "debug_token": "debug", "me/accounts": "page_list",
                IG_ID: "look", f"{USER_ID}/permissions": "revoke"}.get(path, "")
        if not name or handler.command != ("DELETE" if name == "revoke" else "GET") or "access_token" in query:
            self.unknown.append(f"{handler.command} {path}")
            return self.error(handler, 400, 100)
        self.calls[name] += 1
        if name == "look" and self.on_look:
            self.on_look()
        if fail := self.fail.get(name):
            if fail[0] == "drop":
                handler.close_connection = True
                return handler.connection.close()
            return self.error(handler, *fail)
        getattr(self, name)(handler, query, bearer)

    def exchange(self, handler, query, bearer) -> None:
        if (query["client_id"], query["client_secret"]) != (APP_ID, self.secret):
            return self.error(handler, 400, 1)
        if query["code"] != CODE or query["redirect_uri"] != self.redirect_uri:
            return self.error(handler, 400, 100, 36009)
        self.revoked = False
        self.reply(handler, 200, {"access_token": SHORT, "token_type": "bearer", "expires_in": 5000})

    def long(self, handler, query, bearer) -> None:
        if query["client_secret"] != self.secret or query["fb_exchange_token"] != SHORT or query["grant_type"] != "fb_exchange_token":
            return self.error(handler, 400, 1)
        self.reply(handler, 200, {"access_token": LONG, "token_type": "bearer", "expires_in": 5183944})

    def debug(self, handler, query, bearer) -> None:
        if bearer != f"{APP_ID}|{self.secret}":
            return self.error(handler, 400, 190)
        kind = {LONG: "USER", PAGE: "PAGE"}[query["input_token"]]
        if self.revoked:
            return self.reply(handler, 200, {"data": {"app_id": APP_ID, "is_valid": False, "scopes": [],
                                                      "error": {"code": 190, "subcode": 458, "message": "gone"}}})
        self.reply(handler, 200, {"data": {
            "app_id": APP_ID, "type": kind, "is_valid": True, "user_id": USER_ID, "scopes": self.scopes,
            "expires_at": 1900000000 if kind == "USER" else 0, "data_access_expires_at": self.until}})

    def page_list(self, handler, query, bearer) -> None:
        if self.revoked or bearer != LONG:
            return self.error(handler, 400, 190)
        assert {"id", "access_token", "instagram_business_account"} == set(query["fields"].split(","))
        self.reply(handler, 200, {"data": self.pages})

    def look(self, handler, query, bearer) -> None:
        if self.revoked or bearer != PAGE:
            return self.error(handler, 400, 190, 458)
        self.reply(handler, 200, {"username": self.username, "id": IG_ID})

    def revoke(self, handler, query, bearer) -> None:
        if bearer != f"{APP_ID}|{self.secret}":
            return self.error(handler, 400, 190)
        self.revoked = self.revoke_works
        self.reply(handler, 200, {"success": self.revoke_works})
