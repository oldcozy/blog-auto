"""시험용 가짜 메타(그래프 API와 영상 받는 곳). 이 컴퓨터 안에서만 뜨는 진짜 HTTP 서버이고, 연결과 올리기에 쓰는 길만 안다:
그 밖의 길을 부르면 시험이 실패한다. 답의 꼴은 공식 문서(content-publishing, resumable-uploads, media_publish, instagram-media)를 따랐다."""

import json
import re
import threading
from collections import Counter
from datetime import datetime, timezone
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
        # 올리기: 컨테이너 번호 → {data 받은 값, file 받은 파일, state, why, media 게시된 번호}
        self.containers: dict[str, dict] = {}
        self.media: dict[str, dict] = {}  # 공개된 것. 번호 → 읽어 줄 값
        self.lose: dict[str, tuple] = {}  # 길 → 일은 해 놓고 대신 돌려줄 답. fail과 같은 꼴
        self.states: list[str] = []  # 상태를 물을 때마다 하나씩 꺼내 바꾼다. 비면 파일을 다 받은 때부터 FINISHED
        self.on: dict[str, object] = {}  # 길 → 그 순간에 할 일
        self.issue = ""  # 게시 답의 config_issue
        self.label = None  # is_ai_generated를 다르게 돌려준다(True/False/"none")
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

    def upload_name(self, method: str, path: str) -> tuple[str, str]:
        """올리기에 쓰는 길: (이름, 번호)."""
        for name, wanted, pattern in (("create", "POST", rf"({IG_ID})/media"), ("publish", "POST", rf"({IG_ID})/media_publish"),
                                      ("list", "GET", rf"({IG_ID})/media"), ("send", "POST", r"ig-api-upload/(17800\d+)"),
                                      ("state", "GET", r"(17800\d+)"), ("read", "GET", r"(180\d+)")):
            if method == wanted and (found := re.fullmatch(pattern, path)):
                return name, found.group(1)
        return "", ""

    def answer_with(self, handler, fail: tuple) -> None:
        if fail[0] == "drop":
            handler.close_connection = True
            return handler.connection.close()
        self.error(handler, *fail)

    def upload_call(self, handler, name: str, number: str, query: dict) -> None:
        self.calls[name] += 1
        size = int(handler.headers.get("Content-Length") or 0)
        body = handler.rfile.read(size) if name != "send" or "send" not in self.fail else b""
        if act := self.on.get(name):
            act()
        if fail := self.fail.get(name):
            return self.answer_with(handler, fail)
        sent = handler.headers.get("Authorization") or ""
        if self.revoked or sent != ("OAuth " if name == "send" else "Bearer ") + PAGE:
            return self.error(handler, 400, 190, 458)
        lose = self.lose.get(name)
        code, answer = getattr(self, f"do_{name}")(number, body, query, handler.headers)
        self.answer_with(handler, lose) if lose else self.reply(handler, code, answer)

    def do_create(self, number, body, query, headers):
        assert headers["Content-Type"] == "application/json"
        made = f"17800{len(self.containers) + 1:012d}"
        self.containers[made] = {"data": json.loads(body), "file": b"", "state": "IN_PROGRESS", "why": "", "media": ""}
        return 200, {"id": made, "uri": f"https://rupload.facebook.com/ig-api-upload/v27.0/{made}"}

    def do_send(self, number, body, query, headers):
        one = self.containers[number]
        assert not one["file"] and headers["offset"] == "0" and int(headers["file_size"]) == len(body)
        one["file"] = body
        one["state"] = "FINISHED"
        return 200, {"success": True, "message": "Upload successful."}

    def do_state(self, number, body, query, headers):
        one = self.containers[number]
        if self.states:
            one["state"] = self.states.pop(0)
        return 200, {"id": number, "status_code": one["state"], "status": f"{one['state']}: {one['why']} {PAGE}"}

    def go_public(self, number: str) -> str:
        one = self.containers[number]
        one["state"], one["media"] = "PUBLISHED", f"180{len(self.media) + 1:014d}"
        label = one["data"].get("is_ai_generated", False) if self.label is None else self.label
        self.media[one["media"]] = {
            "id": one["media"], "permalink": f"https://www.instagram.com/reel/C{len(self.media) + 1}abc/", "media_product_type": "REELS",
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000"),
            **({} if self.issue else {"caption": one["data"].get("caption", "").replace("@", "")}),
            **({} if label == "none" else {"is_ai_generated": label})}
        return one["media"]

    def do_publish(self, number, body, query, headers):
        asked = json.loads(body)
        assert set(asked) == {"creation_id"}
        assert self.containers[asked["creation_id"]]["state"] == "FINISHED"
        return 200, {"id": self.go_public(asked["creation_id"])} | ({"config_issue": self.issue} if self.issue else {})

    def do_read(self, number, body, query, headers):
        if number not in self.media:
            return 400, {"error": {"message": f"no {PAGE}", "code": 100, "error_subcode": 33}}
        return 200, self.media[number]

    def do_list(self, number, body, query, headers):
        return 200, {"data": list(reversed(self.media.values()))}

    def handle(self, handler) -> None:
        url = urlsplit(handler.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        bearer = (handler.headers.get("Authorization") or "").removeprefix("Bearer ")
        path = url.path.strip("/")
        name = {"oauth/access_token": "long" if query.get("grant_type") else "exchange", "debug_token": "debug", "me/accounts": "page_list",
                IG_ID: "look", f"{USER_ID}/permissions": "revoke"}.get(path, "")
        upload, number = self.upload_name(handler.command, path)
        if upload and "access_token" not in query:
            return self.upload_call(handler, upload, number, query)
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
