"""A의 자료를 심고 B가 그 번호로 모든 주소를 부른다(이슈 #258).

B는 두 사람이다: 일반 사용자, 관리자(관리자도 남의 것은 보기만 한다. posts_api._get_post·clips·shortform의 `_get`이
is_admin을 보지 않는다). 주소·칸·본문은 앱에서 뽑는다. 부를 때마다 A의 DB 행과 파일이 그대로인지 본다.

1. 남의 번호(cross): A의 번호가 든 주소는 403/404여야 한다. 아래 VIEW(보기)만 예외.
2. 섞어 부르기(mixed): B의 번호에 A의 번호를 딱 하나만 섞는다(B의 글 + A의 사진, B의 클립 + A의 음악).
   꼭 필요한 칸만 보내서 다른 검사에 먼저 걸리지 않게 하고, 403/404(MIXED_REJECTED는 422와 적은 말)여야 한다.
3. 번호 없는 주소: 아무 상태여도 되지만 A의 내용이 보이면 안 된다(SHARED_LISTS만 예외).
4. 확인(owner): A가 같은 번호로 부르면 403/404가 아니어야 한다. 번호가 틀려 1이 저절로 통과하는 것을 막는다.

새 주소를 더해 실패하면: 새 {칸}은 PARAM_TABLES와 seed()에, 본문의 새 번호 칸은 REF_FIELDS에 더한다.
"""

import hashlib
import io
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Integer, func, select

from app import auth, models
from app.ai import examples
from app.config import get_settings
from app.db import Base, SessionLocal
from app.main import app
from app.timeutil import now
from tests import access_sweep as sweep
from tests.test_access_login import PUBLIC, fake_routes
from tests.test_accounts import PASSWORD_A, PASSWORD_B, _make_user, accounts  # noqa: F401

OWNER_MARK = "OWNERA9f3"
OTHER_MARK = "OWNERB7c1"
PASSWORD_C = "carol-password-3"

# B가 A의 번호로 열 수 있는 "보기"(docs/tasks/accounts.md, clips.md, shortform-design.md 8절 13번)
VIEW = {("GET", path) for path in (
    "/api/posts/{post_id}",
    "/api/posts/{post_id}/versions",
    "/api/posts/{post_id}/versions/{version_id}",
    "/api/posts/{post_id}/cover",
    "/api/posts/{post_id}/store-lookup",
    "/api/photos/{photo_id}",
    "/api/collections/{collection_id}",
    "/api/collections/{collection_id}/cards/{index}",
    "/api/clips/{clip_id}",
    "/api/clips/{clip_id}/video",
    "/api/clips/{clip_id}/captions.srt",
    "/api/clips/{clip_id}/media/{media_id}/file",
    "/api/clips/{clip_id}/media/{media_id}/thumb",
    "/api/clips/{clip_id}/voice/file",
    "/api/shortforms/{shortform_id}",
    "/api/shortforms/{shortform_id}/description",
    "/api/shortforms/{shortform_id}/scenes/{scene_no}/file",
    "/api/shortforms/{shortform_id}/scenes/{scene_no}/after-file",
    "/api/shortforms/{shortform_id}/video",
    "/api/shortforms/{shortform_id}/voice/file",
)}
# 다른 사람 것도 함께 보여 주는 목록(scope=mine은 아니다)
SHARED_LISTS = {"/api/posts", "/api/collections", "/api/clips", "/api/shortforms"}
# 관리자에게만 허용하는 것: (방법, 주소): 보낼 본문(아무것도 바꾸지 않는 것으로 부른다)
ADMIN_ALLOWED = {("PATCH", "/api/users/{user_id}"): {}}  # 계정 관리(이름·비밀번호·사용 중지)는 관리자의 일
# 섞어 부를 때 403/404 대신 422로 거절하는 것: (방법, 주소, 섞은 칸): 거절하는 말. 말까지 맞아야 다른 검사에 걸린 것이 아니다
MIXED_REJECTED = {
    ("POST", "/api/posts/{post_id}/cover", "photo_ids"): "이 글의 사진만",
    ("PATCH", "/api/clips/{clip_id}", "music_id"): "고른 음악을 찾을 수 없어요",
    ("PATCH", "/api/clips/{clip_id}", "media"): "장면의 영상·사진을 찾을 수 없어요",
    ("PATCH", "/api/collections/{collection_id}", "post_id"): "모음에 든 글을 빠짐없이",
    ("PATCH", "/api/collections/{collection_id}", "photo_id"): "번 글의 사진만",
    ("PATCH", "/api/collections/{collection_id}", "extra_photo_ids"): "번 글의 사진만",
    ("PUT", "/api/reviews/{review_id}/photos/order", "photo_ids"): "이 후기의 사진을",
    ("POST", "/api/trials/executions/{job_id}/resume", "retry_ids"): "다시 시도할 수 없는 상품",
}
# A가 자기 번호로 불러도 403/404인 것: 까닭
OWNER_MISSING = {
    ("PATCH", "/api/users/{user_id}"): "A는 일반 사용자라 계정 관리를 못 한다",
}

# 주소의 {칸} → 심은 자료의 이름. 같은 이름이 곳마다 다른 것을 가리키면 (주소 앞부분, 이름)으로 따로 적는다
PARAM_TABLES = {
    "user_id": "user", "post_id": "post", "version_id": "version", "photo_id": "photo",
    ("/api/reviews/", "photo_id"): "review_photo",
    "job_id": "execution", ("/api/store-lookup/", "job_id"): "store_job",
    "sample_id": "sample", "reference_id": "reference", "collection_id": "collection", "index": "card_index",
    "music_id": "music", "clip_id": "clip", "media_id": "media", "request_id": "muse_request",
    "result_id": "muse_result", "pick_id": "pick", "check_id": "check", "trial_id": "trial", "sync_id": "sync",
    "review_id": "review", "shortform_id": "shortform", "scene_no": "scene_no", "claim_id": "claim",
    "key": "older_key", ("/api/shortform-examples/", "key"): "example_key",
}
CONSTANTS = {"card_index", "scene_no", "claim", "older_key"}  # 누구 것인지는 앞의 번호가 정한다
# 하위 번호: 주소에서 앞의 번호(부모) 뒤에 오는 것. 섞어 부를 때 이것만 A의 것을 쓴다
CHILD_PARAMS = {"version_id", "photo_id", "media_id"}
# 본문·폼의 번호 칸 → 심은 자료의 이름(목록이면 [이름]). (주소 앞부분, 칸)은 그 주소에서만
REF_FIELDS = {
    "post_id": "post", "post_ids": "post", "trial_id": "trial", "photo_ids": "photo", "photo_id": "photo",
    "extra_photo_ids": "photo", "music_id": "music", "retry_ids": "trial",
    ("/api/reviews/", "photo_ids"): "review_photo",
    ("/api/trials/", "ids"): "trial",
    ("/api/clips/{clip_id}", "media"): "media",  # 장면의 직접 올린 소재 번호
}
# 번호처럼 생겼지만 남의 자료를 가리키지 않는 칸
NOT_REFS = {
    "request_id", "item_id", "scanned_ids",
    ("/api/posts/{post_id}/proofread/apply", "ids"),  # 그 글 검토 결과 안의 제안 번호
}
ALWAYS = {"pilot_confirmed"}  # 섞어 부를 때도 꼭 보낸다(빠지면 주인 확인 전에 거절)
# 형식이 맞아야 주인 확인까지 가는 칸. None이면 보내지 않는다
FIELD_VALUES = {
    "avoid": None, "base_updated_at": None, "blog_url": "https://blog.naver.com/someone/223000000000",
    "decor_style": "naver", "kind": "purchase", "new_password": "intruder-password-9", "photo_blur": ["0"],
    "pilot_confirmed": True, "platform": "coupang", "product_url": "", "purchased_at": "2026-01-01",
    "received_at": "2026-01-01", "request_id": "0" * 32, "slots": ["p1"], "status": "skipped", "to": "script",
}


def _table(tables: dict, path: str, name: str) -> str | None:
    """PARAM_TABLES·REF_FIELDS에서 찾기. (주소 앞부분, 이름)이 이름만 적은 것보다 먼저다."""
    return next((t for k, t in tables.items() if isinstance(k, tuple) and path.startswith(k[0]) and k[1] == name),
                tables.get(name))


def _jpeg(mark: str) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), "plum").save(buffer, "JPEG")
    return buffer.getvalue() + mark.encode()


def _write(relative: str, data: bytes) -> str:
    path = Path(get_settings().upload_dir) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return relative


def _next_id(session, model) -> int:
    """표마다 번호대를 따로 쓴다. 다른 표의 번호를 잘못 넣어도 우연히 같아 통과하지 않고, 앞선 시험이 남긴 번호와도 겹치지 않는다."""
    base = (list(Base.metadata.tables).index(model.__tablename__) + 1) * 100_000
    return max(base, session.scalar(select(func.max(model.id))) or 0) + 1


def seed(owner_id: int, mark: str) -> dict:
    """한 사람의 자료를 종류마다 하나씩. 모든 글자에 mark를 넣는다."""
    ids = {"user": owner_id, "card_index": 0, "scene_no": 1, "claim": "c1", "older_key": "older-1"}
    with SessionLocal() as session:
        def add(name, row):
            if isinstance(row.__class__.__table__.c.id.type, Integer):
                row.id = _next_id(session, row.__class__)
            session.add(row)
            session.flush()
            if name:
                ids[name] = row.id
            return row

        post = add("post", models.Post(owner_id=owner_id, status=models.DRAFT, place=f"{mark} 구미", title=f"{mark} 제목",
                                       body=f"## {mark}\n\n본문 [사진1]", store_name=f"{mark} 가게", tags=[mark]))
        add("version", models.PostVersion(post_id=post.id, title=f"{mark} 예전", body=f"{mark} 예전 본문", tags=[]))
        add("photo", models.Photo(post_id=post.id, filename=_write(f"{post.id}/a.jpg", _jpeg(mark)), position=0,
                                  width=64, height=48))
        _write(f"{post.id}/cover.jpg", _jpeg(mark))
        add("store_job", models.StoreLookupJob(owner_id=owner_id, post_id=post.id, name=f"{mark} 가게",
                                               status=models.STORE_DONE))
        add("sample", models.StyleSample(owner_id=owner_id, title=f"{mark} 샘플", body=f"{mark} 문체"))
        add("reference", models.ReferenceStyle(owner_id=owner_id, url=f"https://blog.naver.com/{mark}/1",
                                               title=f"{mark} 참고", skeleton=f"{mark} 뼈대"))
        collection = add("collection", models.Collection(owner_id=owner_id, title=f"{mark} 모음",
                                                     status=models.DRAFT))
        add(None, models.CollectionItem(collection_id=collection.id, post_id=post.id, position=0))
        _write(f"collections/{collection.id}/card-0.jpg", _jpeg(mark))
        add(None, models.InstaBrand(owner_id=owner_id, handle=mark, default_style="magazine"))

        add("trial", models.Trial(owner_id=owner_id, source="musinsa", source_key=f"{mark}-1", title=f"{mark} 체험단",
                                  url=f"https://www.musinsa.com/{mark}", options="M"))
        add(None, models.TrialSettings(owner_id=owner_id, option_criteria=mark, apply_consent=True,
                                       delivery_request=models.DEFAULT_DELIVERY_REQUEST))
        ids["execution"] = uuid4().hex
        add(None, models.TrialExecution(id=ids["execution"], owner_id=owner_id, status="completed", items=[
            {"trial_id": ids["trial"], "title": mark, "status": "failed"}]))  # 다시 시도할 수 있는 상품 하나
        add("pick", models.TrialPick(owner_id=owner_id, prompt=f"{mark} 취향"))
        add("check", models.TrialCheck(owner_id=owner_id))

        review = add("review", models.ProductReview(owner_id=owner_id, platform="coupang", status="draft",
                                                    product_name=f"{mark} 상품", draft=f"{mark} 후기"))
        add("review_photo", models.ProductReviewPhoto(
            review_id=review.id, filename=_write(f"reviews/{review.id}/a.jpg", _jpeg(mark)), position=0,
                                  width=64, height=48))
        add("sync", models.ReviewSync(owner_id=owner_id, platform="coupang"))
        add(None, models.ReviewSettings(owner_id=owner_id, usual_size=mark))

        add("music", models.ClipMusic(owner_id=owner_id, title=f"{mark} 음악",
                                      filename=_write(f"music/{mark}.mp3", mark.encode())))
        clip = add("clip", models.Clip(owner_id=owner_id, post_id=post.id, music_id=ids["music"], status=models.CLIP_DONE,
                                       headline=f"{mark} 클립", scenes=[{"text": f"{mark} 장면", "seconds": 2}]))
        clip.video_path = _write(f"clips/{clip.id}/video.mp4", mark.encode())
        clip.voice_file = _write(f"clips/{clip.id}/voice.m4a", mark.encode())
        add("media", models.ClipMedia(clip_id=clip.id, kind="video", note=mark,
                                      filename=_write(f"clips/{clip.id}/media.mp4", mark.encode()),
                                      thumb=_write(f"clips/{clip.id}/thumb.jpg", _jpeg(mark))))

        muse = add("muse_request", models.MuseRequest(owner_id=owner_id, post_id=post.id, spec={"note": mark}))
        add("muse_result", models.MuseResult(owner_id=owner_id, request_id=muse.id, variant="with_subs",
                                             filename=_write(f"muse_results/{mark}.mp4", mark.encode())))
        add(None, models.MuseFeedToken(user_id=owner_id, token_hash=hashlib.sha256(mark.encode()).hexdigest()))
        add(None, models.MuseStatus(user_id=owner_id, status_hash=hashlib.sha256((mark + "s").encode()).hexdigest()))

        sf = add("shortform", models.Shortform(
            owner_id=owner_id, status=models.SF_FINAL_REVIEW, seed=mark, topic=f"{mark} 주제", title=f"{mark} 숏폼",
            scenes=[{"n": 1, "text": f"{mark} 장면", "visual": {"kind": "gen_image", "prompt": mark, "reveal": mark}}],
            video_seconds=5.0,
            options={"older_scripts": [{"key": "older-1", "scenes": [{"n": 1, "text": mark}]}]}))
        sf.video_path = _write(f"shortforms/{sf.id}/video.mp4", mark.encode())
        sf.voice_path = _write(f"shortforms/{sf.id}/voice.m4a", mark.encode())
        front = add(None, models.ShortformAsset(
            shortform_id=sf.id, scene_no=1, kind=models.SF_ASSET_GEN_IMAGE, status=models.SF_ASSET_DONE,
            path=_write(f"shortforms/{sf.id}/scene.png", _jpeg(mark))))
        after = add(None, models.ShortformAsset(
            shortform_id=sf.id, scene_no=1, kind=models.SF_ASSET_GEN_AFTER, status=models.SF_ASSET_DONE,
            path=_write(f"shortforms/{sf.id}/after.png", _jpeg(mark))))
        # 속 그림은 앞 그림과 짝이 맞아야 내준다(shortform/assets.after_picture)
        sf.options = {**sf.options, "asset_meta": {str(front.id): {"reveal": mark}, str(after.id): {"front": front.id}}}
        add(None, models.ShortformUpload(shortform_id=sf.id, platform="youtube", title=f"{mark} 올릴 제목"))
        add(None, models.ShortformUpload(shortform_id=sf.id, platform="instagram", description=f"{mark} 올릴 설명"))
        for platform in ("youtube", "instagram"):  # 연결한 적이 없으면(none) 이름을 가리므로, 이름이 보이는 풀림으로 심는다
            add(None, models.SocialAccount(user_id=owner_id, platform=platform, status=models.SOCIAL_LOST,
                                           channel_title=f"{mark} 채널"))
        session.commit()
    ids["example_key"] = examples.save(ids["shortform"], {"owner_id": owner_id, "title": f"{mark} 본보기"})
    return ids


# ---------------------------------------------------------------- DB·파일 지문

def _rows() -> dict:
    with SessionLocal() as session:
        return {(table.name, tuple(row._mapping[c.name] for c in table.primary_key)): dict(row._mapping)
                for table in Base.metadata.sorted_tables
                for row in session.execute(select(table))}


def _files() -> dict:
    root = Path(get_settings().upload_dir)
    return {p.relative_to(root).as_posix(): hashlib.sha1(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


# 외래 키가 없는 번호 칸
LOOSE_REFS = {"review_id": "product_reviews", "clip_id": "clips", "shortform_id": "shortforms", "music_id": "clip_music",
              "request_id": "muse_requests", "post_id": "posts", "trial_id": "trials"}


def _refs(row_key, row) -> set:
    """이 행이 가리키는 (표, 번호)."""
    table = Base.metadata.tables[row_key[0]]
    found = {(key.column.table.name, row[column.name])
             for column in table.columns for key in column.foreign_keys if key.column.table.name != "users"}
    found |= {(LOOSE_REFS[c.name], row[c.name]) for c in table.columns
              if c.name in LOOSE_REFS and isinstance(row[c.name], int)}
    return {(name, value) for name, value in found if value is not None}


class Guard:
    """A의 행·파일이 처음 그대로이고, 다른 행이 새로 A의 것을 가리키지 않는지."""

    def __init__(self, owner_rows: set, owner_dirs: set):
        rows = _rows()
        self.rows = {key: rows[key] for key in owner_rows}
        self.targets = {(table, key[0]) for table, key in owner_rows}
        self.refs = {key: _refs(key, row) & self.targets for key, row in rows.items()}
        self.files = {name: digest for name, digest in _files().items() if OWNER_MARK.encode() in
                      (Path(get_settings().upload_dir) / name).read_bytes()}
        self.dirs = owner_dirs

    def broken(self) -> list[str]:
        rows, files = _rows(), _files()
        found = [f"A의 행이 바뀜: {key}" for key, row in self.rows.items() if rows.get(key) != row]
        found += [f"A의 것을 새로 가리킴: {key}" for key, row in rows.items()
                  if key not in self.rows and _refs(key, row) & self.targets - self.refs.get(key, set())]
        found += [f"A의 파일이 바뀜: {name}" for name, digest in self.files.items() if files.get(name) != digest]
        found += [f"A의 폴더에 새 파일: {name}" for name in files
                  if name not in self.files and str(Path(name).parent) in self.dirs
                  and not name.endswith(".blur.jpg")]
        return found


# ---------------------------------------------------------------- 요청 만들기

class Calls:
    def __init__(self, spec: dict):
        self.spec = spec

    def _resolve(self, node: dict) -> dict:
        if "$ref" in node:
            return self._resolve(self.spec["components"]["schemas"][node["$ref"].rsplit("/", 1)[1]])
        for key in ("anyOf", "oneOf", "allOf"):
            if key in node:
                return self._resolve(next(n for n in node[key] if n.get("type") != "null"))
        return node

    def _value(self, path: str, name: str, node: dict, ref_ids: dict, used: set, swap: tuple | None = None):
        table = _table(REF_FIELDS, path, name)
        if table:
            used.add(name)
            value = (swap[1] if swap and swap[0] == name else ref_ids)[table]
            return [value] if self._resolve(node).get("type") == "array" else value
        numbered = name.endswith(("_id", "_ids")) or name == "ids"
        assert not numbered or name in NOT_REFS or (path, name) in NOT_REFS, (
            f"본문의 새 번호 칸 '{name}': 채우는 법을 REF_FIELDS(남의 자료가 아니면 NOT_REFS)에 더해 주세요")
        if name in FIELD_VALUES:
            return FIELD_VALUES[name]
        node = self._resolve(node)
        if "enum" in node or "const" in node:
            return node.get("const", node.get("enum", [None])[0])
        kind = node.get("type")
        if kind == "string":
            if node.get("format") == "date-time":
                return "2026-01-01T00:00:00Z"
            if node.get("format") in ("binary",) or "contentMediaType" in node:
                return ("a.jpg", _jpeg("upload"), "image/jpeg")
            return "x" * max(1, node.get("minLength", 1))
        if kind in ("integer", "number"):
            return max(node.get("minimum", 1), 1)
        if kind == "boolean":
            return True
        if kind == "array":
            return [self._value(path, name.removesuffix("s"), node.get("items", {}), ref_ids, used, swap)]
        # 섞어 부를 때(swap)는 꼭 필요한 칸과 섞는 번호가 든 칸만 보낸다
        made = {}
        for key, sub in node.get("properties", {}).items():
            inside = set()
            value = self._value(path, key, sub, ref_ids, inside, swap)
            used |= inside
            if swap is None or key in {*node.get("required", []), *ALWAYS} or swap[0] in inside:
                made[key] = value
        return made

    def request(self, method: str, path: str, path_ids, ref_ids: dict, scope: str,
                swap: tuple | None = None) -> tuple[str, dict, set]:
        """(주소, httpx 인자, 본문에 쓴 번호 칸).

        swap=(칸, 번호들)이면 그 칸만 그 번호로 채우고, 본문에는 꼭 필요한 칸과 그 칸이 든 것만 넣는다. 칸이 ""이면 꼭 필요한 칸만.
        """
        def value(name):
            table = _table(PARAM_TABLES, path, name)
            assert table, (
                f"새 칸 {{{name}}} ({method} {path}): 채우는 법을 PARAM_TABLES와 seed()에 더해 주세요")
            return path_ids(name)[table]

        url = sweep.fill(path, value)
        operation = self.spec["paths"].get(path, {}).get(method.lower(), {})
        options, used = {}, set()
        query = {}
        for parameter in operation.get("parameters", []):
            name = parameter["name"]
            if parameter["in"] != "query":
                continue
            if name == "scope":
                query[name] = scope
            elif name in REF_FIELDS or name.endswith(("_id", "_ids")):
                query[name] = self._value(path, name, parameter["schema"], ref_ids, used)
            elif parameter.get("required"):
                query[name] = "x"
        if query:
            options["params"] = query
        for content_type, content in operation.get("requestBody", {}).get("content", {}).items():
            node = self._resolve(content["schema"])
            body = self._value(path, "", node, ref_ids, used, swap)
            body = {name: v for name, v in body.items() if v is not None}
            if content_type != "application/json" and "answers" in body:
                body["answers"] = "{}"  # 폼에서는 JSON 글자
            if content_type == "application/json":
                options["json"] = body
            else:
                files = [(name, one) for name, v in body.items() for one in (v if isinstance(v, list) else [v])
                         if isinstance(one, tuple)]
                options["files"] = files or None
                options["data"] = {name: v for name, v in body.items() if name not in dict(files)}
        return url, options, used


# ---------------------------------------------------------------- 훑기

def _owned_params(path: str) -> list[str]:
    """주소에서 주인이 있는 번호 칸."""
    return [name for name in sweep.params(path) if _table(PARAM_TABLES, path, name) not in CONSTANTS]


def account_routes(route_list) -> list[tuple[str, str]]:
    """로그인 없이 여는 주소와 연결기 주소(계정이 아니라 연결기 열쇠로 지킨다)는 test_access_login이 본다.
    지우기(DELETE와 목록 비우기)는 맨 뒤에, 깊은 것부터. 먼저 지우면 뒤의 확인이 헛돈다."""
    found = [(m, p) for m, p in route_list if (m, p) not in PUBLIC and not sweep.is_agent(p)]
    def order(route):
        method, path = route
        if method == "DELETE" or path.endswith("/clear"):
            return 2, -path.count("/")
        return (0 if method == "GET" else 1), 0

    return sorted(found, key=order)


def intrude(client, calls, route_list, guard, owner: dict, mine: dict, admin: bool) -> list[str]:
    problems = []
    who = "관리자 B" if admin else "B"

    def send(kind, method, path, path_ids, ref_ids, scope="all", swap=None):
        url, options, _ = calls.request(method, path, path_ids, ref_ids, scope, swap)
        if admin and (method, path) in ADMIN_ALLOWED:
            options = {"json": ADMIN_ALLOWED[method, path]}
        response = client.request(method, url, follow_redirects=False, **options)
        label = f"[{who} {kind}] {method} {url} → {response.status_code} {response.text[:120]}"
        for broken in guard.broken():
            problems.append(f"{label}\n    {broken}")
        return response, label

    for method, path in route_list:
        owned = _owned_params(path)
        _, _, refs = calls.request(method, path, lambda name: owner, owner, "all")
        # 1. A의 번호
        parameters = calls.spec["paths"].get(path, {}).get(method.lower(), {}).get("parameters", [])
        scopes = ["all", "others", "mine"] if any(p["name"] == "scope" for p in parameters) else ["all"]
        for scope in scopes:
            response, label = send("남의 번호", method, path, lambda name: owner, owner, scope)
            allowed = (method, path) in VIEW or (admin and (method, path) in ADMIN_ALLOWED)
            if owned and not allowed and response.status_code not in (403, 404):
                problems.append(label)
            if response.status_code == 500:
                problems.append(label)
            shared = method == "GET" and path in SHARED_LISTS and scope != "mine"
            if not owned and not shared and OWNER_MARK.encode() in response.content:
                problems.append(f"{label}\n    A의 내용이 보임")
        # 2. B의 번호에 A의 번호 하나만: 하위 번호 칸마다, 본문 번호 칸마다
        swaps = [(name, "") for name in owned[1:] if name in CHILD_PARAMS]
        swaps += [("", field) for field in sorted(refs)]
        for child, field in swaps:
            response, label = send(f"섞어 부르기 {child or field}", method, path,
                                   lambda name: owner if name == child else mine, mine, swap=(field, owner))
            words = MIXED_REJECTED.get((method, path, child or field))
            rejected = (response.status_code == 422 and words in response.text) if words else (
                response.status_code in (403, 404))
            if not rejected:
                problems.append(label)
                continue
            # 거절이 남의 번호 때문이 맞는지: 같은 요청을 B 자기 번호로만 부르면 그 거절이 나오면 안 된다
            response, label = send(f"섞지 않고 {child or field}", method, path, lambda name: mine, mine, swap=(field, mine))
            if (words in response.text) if words else response.status_code in (403, 404):
                problems.append(f"{label}\n    자기 번호인데도 거절돼 확인이 안 됨. 그 칸에 넣는 번호가 맞는지 보세요")
    return problems


def owner_check(client, calls, route_list, owner: dict) -> list[str]:
    """A 자신이 부르면 403/404가 아니어야 한다(심은 번호가 맞다는 확인)."""
    problems = []
    for method, path in route_list:
        if not _owned_params(path) or (method, path) in OWNER_MISSING:
            continue
        url, options, _ = calls.request(method, path, lambda name: owner, owner, "all")
        response = client.request(method, url, follow_redirects=False, **options)
        if response.status_code in (403, 404, 500):
            problems.append(f"[A 확인] {method} {url} → {response.status_code} {response.text[:120]}")
    return problems


@pytest.fixture
def world(accounts, monkeypatch, tmp_path):  # noqa: F811
    """A = bob(일반 사용자, 자료 주인). B = carol(일반), alice(관리자)."""
    settings = get_settings()
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "trial_web_apply", True)  # 신청 주소의 주인 확인까지 가게
    before = set(_rows())
    alice, bob, (alice_id, bob_id) = accounts
    with SessionLocal() as session:
        carol_id = _make_user(session, "carol", "캐럴", PASSWORD_C, aside_profile="profile-c").id
        session.get(models.User, bob_id).aside_profile = "profile-b"  # 체험단 신청이 주인 확인까지 가게
        session.commit()
    carol = TestClient(app, raise_server_exceptions=False)
    assert carol.post("/api/login", json={"username": "carol", "password": PASSWORD_C}).status_code == 200
    clients = {}
    for name, password in (("bob", PASSWORD_B), ("alice", PASSWORD_A)):
        clients[name] = TestClient(app, raise_server_exceptions=False)
        assert clients[name].post("/api/login", json={"username": name, "password": password}).status_code == 200

    with SessionLocal() as session:  # 연결기가 켜져 있어야 체험단 신청의 주인 확인까지 간다
        session.merge(models.TrialAgentConnection(id=1, protocol_version=2, last_seen_at=now()))
        session.commit()
    start = set(_rows())
    owner = seed(bob_id, OWNER_MARK)
    owner_rows = set(_rows()) - start | {("users", (bob_id,))}
    owner_dirs = {str(Path(name).parent) for name in _files()} - {".", "music", "muse_results"}
    others = {"carol": seed(carol_id, OTHER_MARK + "c"), "alice": seed(alice_id, OTHER_MARK + "a")}
    tried = sweep.block_outside(monkeypatch)
    yield {"owner": owner, "others": others, "guard": Guard(owner_rows, owner_dirs),
           "clients": {"carol": carol, **clients}, "tried": tried}

    with SessionLocal() as session:  # 만든 행을 자식 표부터 지운다(시험 DB는 다른 시험과 같이 쓴다)
        added = set(_rows()) - before
        for table in reversed(Base.metadata.sorted_tables):
            columns = list(table.primary_key)
            for name, key in added:
                if name == table.name and name != "users":
                    session.execute(table.delete().where(*[c == v for c, v in zip(columns, key)]))
        session.commit()
    auth.reset_failures()


def test_others_cannot_reach_my_things(world):
    calls = Calls(sweep.schema(app))
    route_list = account_routes(sweep.routes(app))
    stale = (VIEW | set(ADMIN_ALLOWED) | set(OWNER_MISSING) | {k[:2] for k in MIXED_REJECTED}) - set(route_list)
    assert not stale, f"없어진 주소는 예외 목록에서 지워 주세요: {stale}"
    owner, clients = world["owner"], world["clients"]
    problems = []
    for name in ("carol", "alice"):
        problems += intrude(clients[name], calls, route_list, world["guard"], owner, world["others"][name],
                            admin=name == "alice")
        if problems:
            break
    if not problems:
        problems = owner_check(clients["bob"], calls, route_list, owner)
    assert not problems, "\n".join(problems[:40])
    assert not world["tried"], world["tried"]


def test_sweep_catches_a_route_without_owner_check(world):
    def leak(post_id: int) -> dict:
        with SessionLocal() as session:
            return {"title": session.get(models.Post, post_id).title}

    def overwrite(post_id: int) -> dict:
        with SessionLocal() as session:
            session.get(models.Post, post_id).title = "바꿈"
            session.commit()
        return {}

    def widget(widget_id: int) -> dict:
        return {}

    with fake_routes(("GET", "/api/fake/posts/{post_id}", leak), ("POST", "/api/fake/posts/{post_id}", overwrite)) as added:
        found = "\n".join(intrude(world["clients"]["carol"], Calls(sweep.schema(app)), added, world["guard"], world["owner"],
                                  world["others"]["carol"], admin=False))
        assert "GET /api/fake/posts/" in found and "A의 행이 바뀜" in found
    with fake_routes(("GET", "/api/fake/widgets/{widget_id}", widget)) as added:
        with pytest.raises(AssertionError, match="widget_id"):
            intrude(world["clients"]["carol"], Calls(sweep.schema(app)), added, world["guard"], world["owner"],
                    world["others"]["carol"], admin=False)
