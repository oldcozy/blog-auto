"""시험용 가짜 구글·유튜브. 이 컴퓨터 안에서만 뜨는 진짜 HTTP 서버라 이어 올리기(308·끊김)를 그대로 흉내 낸다."""

import base64
import hashlib
import json
import re
import threading
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
CLIENT_ID = "fake-app-1234.apps.googleusercontent.com"
CLIENT_SECRET = "GOCSPX-fake-client-secret"
REFRESH = "1//fake-refresh-token"
ACCESS = "ya29.fake-access-token"
CODE = "4/fake-code"


class FakeGoogle:
    def __init__(self):
        self.calls = Counter()
        self.sessions: dict[str, dict] = {}  # upload_id → {meta, size, data, video}
        self.videos: dict[str, dict] = {}  # 채널에 생긴 영상
        self.challenge = ""
        self.redirect_uri = ""
        self.scopes = SCOPES
        self.channel: dict | None = {"id": "UCmine", "title": "우리 채널"}
        self.revoked = False  # 사용자가 구글에서 권한을 거뒀다
        self.secret = CLIENT_SECRET
        self.privacy = "public"  # 유튜브가 실제로 매긴 공개 상태
        self.upload_status = "processed"
        self.listed = True  # 업로드 목록에 새 영상이 보이는가
        self.start_error: tuple[int, str] | None = None
        self.put_script: list = []  # 조각을 받을 때마다 하나씩: "ok" | "drop_before" | "drop_after" | "half" | (코드, 까닭) | ("after", 코드, 까닭)
        self.query_script: list = []  # 어디까지 받았는지 물을 때마다: "ok" | "gone" | "down" | (코드, 까닭)
        self.list_down = False
        self.on_put = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.handle(self, b"")

            def do_POST(self):
                outer.handle(self, self.rfile.read(int(self.headers.get("Content-Length") or 0)))

            do_PUT = do_POST

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ---------- 도우미 ----------

    def reply(self, handler, code: int, body: dict | None = None, **headers) -> None:
        data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
        handler.send_response(code)
        for key, value in headers.items():
            handler.send_header(key.replace("_", "-"), value)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def error(self, handler, code: int, reason: str) -> None:
        self.reply(handler, code, {"error": {"code": code, "message": f"{reason} {ACCESS}", "errors": [{"reason": reason}]}})

    def drop(self, handler) -> None:
        handler.close_connection = True
        handler.connection.close()

    def add_video(self, title: str, description: str, at: datetime | None = None) -> str:
        video_id = f"video{len(self.videos):06d}"
        at = at or datetime.now(timezone.utc)
        self.videos[video_id] = {"title": title, "description": description, "at": at.strftime("%Y-%m-%dT%H:%M:%SZ")}
        return video_id

    # ---------- 길 ----------

    def handle(self, handler, body: bytes) -> None:
        url = urlsplit(handler.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/token":
            return self.token(handler, {k: v[0] for k, v in parse_qs(body.decode()).items()})
        if url.path == "/revoke":
            self.calls["revoke"] += 1
            self.revoked = True
            return self.reply(handler, 200, {})
        if self.revoked or handler.headers.get("Authorization") != f"Bearer {ACCESS}":
            return self.error(handler, 401, "authError")
        if url.path == "/youtube/v3/channels":
            items = [] if self.channel is None else [{
                "id": self.channel["id"], "snippet": {"title": self.channel["title"]},
                "contentDetails": {"relatedPlaylists": {"uploads": "UUmine"}}}]
            return self.reply(handler, 200, {"kind": "x", "items": items})
        if url.path == "/youtube/v3/playlistItems":
            self.calls["list"] += 1
            if self.list_down:
                return self.error(handler, 503, "backendError")
            assert query["playlistId"] == "UUmine"
            videos = self.videos if self.listed else {}
            return self.reply(handler, 200, {"kind": "x", "items": [
                {"snippet": {"title": v["title"], "description": v["description"], "publishedAt": v["at"]},
                 "contentDetails": {"videoId": key}} for key, v in videos.items()]})
        if url.path == "/youtube/v3/videos":
            self.calls["video"] += 1
            found = query["id"] in self.videos
            return self.reply(handler, 200, {"kind": "x", "items": [
                {"id": query["id"], "status": {"privacyStatus": self.privacy, "uploadStatus": self.upload_status}}] if found else []})
        if url.path == "/upload/youtube/v3/videos" and handler.command == "POST":
            return self.open(handler, query, body)
        if url.path == "/upload/youtube/v3/videos" and handler.command == "PUT":
            return self.put(handler, query, body)
        self.error(handler, 404, "notFound")

    def token(self, handler, form: dict) -> None:
        self.calls["token"] += 1
        if form.get("client_secret") != self.secret or form.get("client_id") != CLIENT_ID:
            return self.reply(handler, 401, {"error": "invalid_client"})
        if form["grant_type"] == "authorization_code":
            made = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            if form["code"] != CODE or made != self.challenge or form["redirect_uri"] != self.redirect_uri:
                return self.reply(handler, 400, {"error": "invalid_grant"})
            self.revoked = False
            return self.reply(handler, 200, {"access_token": ACCESS, "refresh_token": REFRESH, "scope": self.scopes})
        if self.revoked or form["refresh_token"] != REFRESH:
            return self.reply(handler, 400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
        self.reply(handler, 200, {"access_token": ACCESS, "scope": self.scopes})

    def open(self, handler, query: dict, body: bytes) -> None:
        self.calls["open"] += 1
        if self.start_error:
            return self.error(handler, *self.start_error)
        assert query["uploadType"] == "resumable"
        key = f"secret-session-{len(self.sessions)}"
        self.sessions[key] = {"meta": json.loads(body), "part": query["part"], "size": int(handler.headers["X-Upload-Content-Length"]),
                              "data": b"", "video": None}
        self.reply(handler, 200, None, Location=f"{self.base}/upload/youtube/v3/videos?uploadType=resumable&upload_id={key}")

    def finished(self, handler, one: dict) -> None:
        self.reply(handler, 201, {"id": one["video"], "snippet": one["meta"]["snippet"], "status": one["meta"]["status"]})

    def progress(self, handler, one: dict) -> None:
        self.reply(handler, 308, None, **({"Range": f"bytes=0-{len(one['data']) - 1}"} if one["data"] else {}))

    def put(self, handler, query: dict, body: bytes) -> None:
        one = self.sessions[query["upload_id"]]
        spot = handler.headers["Content-Range"]
        if spot.startswith("bytes */"):
            self.calls["ask"] += 1
            step = self.query_script.pop(0) if self.query_script else "ok"
            if step == "gone":
                return self.error(handler, 404, "notFound")
            if step == "down":
                return self.drop(handler)
            if step != "ok":
                return self.error(handler, *step)
            return self.finished(handler, one) if one["video"] else self.progress(handler, one)
        self.calls["put"] += 1
        if self.on_put:
            self.on_put()
        step = self.put_script.pop(0) if self.put_script else "ok"
        if step == "drop_before":
            return self.drop(handler)
        if isinstance(step, tuple) and step[0] != "after":
            return self.error(handler, *step)
        first, last, total = map(int, re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", spot).groups())
        assert first == len(one["data"]) and last - first + 1 == len(body) and total == one["size"], "이어지지 않는 조각"
        one["data"] += body[: len(body) // 2] if step == "half" else body
        if len(one["data"]) == one["size"] and one["video"] is None:
            one["video"] = self.add_video(one["meta"]["snippet"]["title"], one["meta"]["snippet"]["description"])
        if step == "drop_after":
            return self.drop(handler)
        if isinstance(step, tuple):  # 다 받고도 거절로 답한다
            return self.error(handler, *step[1:])
        self.finished(handler, one) if one["video"] else self.progress(handler, one)
