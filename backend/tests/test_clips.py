"""클립(docs/tasks/clips.md): Claude 실행, 대본 검사·맞추기, 권한, 덮어쓰기 방지, 음악 상한, 가짜 제공자로 대본 → 영상 흐름.

실제 `claude -p`는 부르지 않는다(가짜 제공자, subprocess 바꿔 끼우기). ffmpeg가 있으면(Docker 이미지) 실제로 짧은 영상을 만들어 본다.
"""

import io
import json
import shutil
import subprocess
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models, users, worker
from app.ai import claude_code
from app.ai.base import AIError
from app.clips import render, script
from app.clips import scenes as limits
from app.config import get_settings
from app.db import SessionLocal
from app.main import app

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _jpeg(color: str = "plum", size=(120, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


def _wav(seconds: float = 1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"\x00\x10" * int(8000 * seconds))
    return buf.getvalue()


def _set(model, row_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(model, row_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


def _post(client: TestClient, photos: int = 4, **data) -> dict:
    data = {"store_name": "앙호두", "store_address": "경북 구미시 송정동 12-3", **data}
    files = [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(photos)]
    response = client.post("/api/posts", files=files, data=data)
    assert response.status_code == 201, response.text
    post_id = response.json()["id"]
    # 대기 글을 남기면 worker.process_one()이 글을 먼저 집는다: 초안으로 둔다
    _set(models.Post, post_id, status=models.DRAFT, title="구미 송정동 빵집 앙호두 | 앙버터 맛집", body="## 맛\n버터가 듬뿍.\n[사진1]")
    return client.get(f"/api/posts/{post_id}").json()


@pytest.fixture(autouse=True)
def _clean_queue():
    """이 파일이 남긴 대기 클립을 끝에 실패로 돌려 다른 테스트의 워커가 집지 않게 한다."""
    yield
    with SessionLocal() as session:
        for clip in session.scalars(select(models.Clip).where(models.Clip.status.in_(models.CLIP_WORKING))):
            clip.status = models.CLIP_FAILED
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _other_user_id() -> int:
    with SessionLocal() as session:
        user = session.scalar(select(models.User).where(models.User.username == "clipother"))
        if user is None:
            user = models.User(username="clipother", display_name="다른 사람", password_hash="")
            session.add(user)
            session.commit()
        return user.id


def _scenes(n: int = 4) -> list[dict]:
    return [{"photo": (i % 4) + 1, "text": f"장면 {i}", "seconds": 4} for i in range(n)]


def _plan(n: int = 3, chosen: int = 1) -> dict:
    return {"understanding": "버터 좋아하는 사람에게", "chosen": chosen, "why": "가장 구체적이라서",
            "concepts": [{"title": f"기획{i}", "idea": f"흐름{i}", "hook": f"훅{i}"} for i in range(n)]}


def _ready_clip(client: TestClient) -> dict:
    post = _post(client)
    created = client.post("/api/clips", json={"post_id": post["id"], "make_script": False}).json()
    updated = client.patch(f"/api/clips/{created['id']}", json={"base_updated_at": created["updated_at"], "scenes": _scenes()})
    assert updated.status_code == 200, updated.text
    return updated.json()


# ---------- Claude 실행 ----------

def test_claude_without_token_fails_with_login_message(monkeypatch):
    monkeypatch.setattr(get_settings(), "claude_code_oauth_token", "")
    with pytest.raises(claude_code.ClaudeLoginError, match="서버의 Claude 로그인이 필요해요"):
        claude_code.run_text("안녕")


def test_claude_errors_do_not_pause_whole_queue():
    from app.ai import AIAuthError, AIQuotaError

    assert not issubclass(claude_code.ClaudeLoginError, (AIAuthError, AIQuotaError))
    assert not issubclass(claude_code.ClaudeLimitError, (AIAuthError, AIQuotaError))
    assert issubclass(claude_code.ClaudeError, AIError)


def test_claude_command_is_text_only():
    cmd = claude_code.command("/usr/bin/claude", "haiku")
    assert cmd[:2] == ["/usr/bin/claude", "-p"]
    assert cmd[cmd.index("--tools") + 1] == ""
    for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in cmd
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--model") + 1] == "haiku"
    assert "--bare" not in cmd  # --bare는 OAuth 토큰을 읽지 않는다


def _fake_run(monkeypatch, stdout: str, returncode: int = 0, stderr: str = ""):
    seen = {}

    def run(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)

    monkeypatch.setattr(get_settings(), "claude_code_oauth_token", "sk-ant-oat01-SECRETSECRETSECRET")
    monkeypatch.setattr(claude_code.shutil, "which", lambda name: "/usr/bin/claude")
    monkeypatch.setattr(claude_code.subprocess, "run", run)
    return seen


def test_claude_run_text_reads_result_and_isolates_env(monkeypatch):
    seen = _fake_run(monkeypatch, json.dumps({"type": "result", "is_error": False, "result": "답이에요"}))
    monkeypatch.setenv("SESSION_SECRET", "다른 비밀값")
    assert claude_code.run_text("물음") == "답이에요"
    env = seen["env"]
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "sk-ant-oat01-SECRETSECRETSECRET"
    assert env["DISABLE_AUTOUPDATER"] == "1" and env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert "SESSION_SECRET" not in env  # 서버의 다른 비밀값은 넘기지 않는다
    assert env["HOME"] == seen["cwd"]  # 빈 임시 폴더(설정·기억을 읽지 않음)
    assert seen["input"] == "물음"


@pytest.mark.parametrize(
    ("result", "error"),
    [
        ("Invalid API key · Please run /login", claude_code.ClaudeLoginError),
        ("OAuth token has expired. Please obtain a new token", claude_code.ClaudeLoginError),
        ("Claude AI usage limit reached|1764000000", claude_code.ClaudeLimitError),
        ("API Error: 500 something odd", claude_code.ClaudeError),
    ],
)
def test_claude_failures_are_classified_and_token_hidden(monkeypatch, result, error):
    _fake_run(monkeypatch, json.dumps({"type": "result", "is_error": True, "result": result}), returncode=1,
              stderr="token sk-ant-oat01-SECRETSECRETSECRET")
    with pytest.raises(error) as caught:
        claude_code.run_text("물음")
    assert "SECRET" not in str(caught.value)


def test_settings_repr_hides_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "claude_code_oauth_token", "sk-ant-oat01-HIDDEN")
    assert "HIDDEN" not in repr(get_settings())


# ---------- 대본 검사·맞추기 ----------

def _request(photos: int = 4) -> script.ScriptRequest:
    return script.ScriptRequest(
        title="제목", store_name="앙호두", area="구미시 송정동", store_info=(("주소", "경북 구미시 송정동 12-3"),),
        body="버터가 듬뿍", photos=tuple(script.PhotoInfo(position=i) for i in range(1, photos + 1)),
    )


def test_prompt_has_rules_and_only_given_facts():
    prompt = script.build_prompt(_request())
    assert "사진1" in prompt and "사진4" in prompt
    assert "지어내지 않습니다" in prompt
    assert "경북 구미시 송정동 12-3" in prompt
    assert '"scenes"' in prompt


def test_parse_answer_accepts_code_fence_and_rejects_bad_shapes():
    good = {"plan": _plan(), "scenes": _scenes(4), "caption": "설명", "hashtags": ["a"]}
    assert script.parse_answer("```json\n" + json.dumps(good, ensure_ascii=False) + "\n```")["caption"] == "설명"
    for bad in ("JSON 아님", json.dumps({"plan": _plan(), "scenes": _scenes(2), "caption": "", "hashtags": []}),
                json.dumps({"plan": _plan(), "scenes": [{"photo": "x", "text": "a", "seconds": 1}] * 4,
                            "caption": "", "hashtags": []}),
                json.dumps({"plan": _plan(), "scenes": _scenes(4), "caption": 3, "hashtags": []}),
                json.dumps({"scenes": _scenes(4), "caption": "", "hashtags": []}),  # plan 없음
                json.dumps({"plan": _plan(n=0), "scenes": _scenes(4), "caption": "", "hashtags": []}),
                json.dumps({"plan": _plan(n=4), "scenes": _scenes(4), "caption": "", "hashtags": []}),
                json.dumps({"plan": _plan(chosen=3), "scenes": _scenes(4), "caption": "", "hashtags": []}),
                json.dumps({"plan": {**_plan(), "chosen": "1"}, "scenes": _scenes(4), "caption": "", "hashtags": []})):
        with pytest.raises(script.ScriptShapeError):
            script.parse_answer(bad)


def test_normalize_fixes_photos_counts_lengths_and_outro():
    raw = [{"photo": 9, "text": "아주 긴 자막 " * 10, "seconds": 20}] + _scenes(9) + [{"photo": 2, "text": "끝", "seconds": 1}]
    result = limits.normalize_ai_scenes(raw, 3, "앙호두 · 구미시 송정동")
    assert len(result) == limits.AI_SCENES_MAX
    assert all(1 <= s["photo"] <= 3 for s in result)
    assert all(len(s["text"]) <= limits.TEXT_MAX for s in result)
    assert all(limits.SECONDS_MIN <= s["seconds"] <= limits.SECONDS_MAX for s in result)
    assert limits.AI_TOTAL_MIN - 0.5 <= limits.total_seconds(result) <= limits.AI_TOTAL_MAX + 0.5
    assert result[-1]["text"] == "앙호두 · 구미시 송정동"  # 마지막 장면에 가게 이름이 없어서 바꿈


def test_short_script_is_stretched_to_twenty_seconds():
    result = limits.normalize_ai_scenes([{"photo": 1, "text": "a", "seconds": 2}] * 4, 1)
    assert limits.total_seconds(result) >= limits.AI_TOTAL_MIN - 0.5


def test_write_script_retries_once_then_fails():
    answers = ["형식 아님", json.dumps({"plan": _plan(), "scenes": _scenes(5), "caption": "설명",
                                       "hashtags": ["#앙호두", "구미 맛집"]})]
    prompts = []

    def ask(prompt, request):
        prompts.append(prompt)
        return answers.pop(0)

    result = script.write_script(_request(), ask)
    assert len(prompts) == 2 and "다시 요청" in prompts[1]
    assert result.hashtags == ["앙호두", "구미맛집"]

    with pytest.raises(AIError, match="두 번 시도"):
        script.write_script(_request(), lambda prompt, request: "여전히 아님")


# ---------- API: 권한·덮어쓰기 방지·검사 ----------

def test_cannot_make_clip_from_others_post(client):
    post = _post(client)
    _set(models.Post, post["id"], owner_id=_other_user_id())
    response = client.post("/api/clips", json={"post_id": post["id"]})
    assert response.status_code == 403


def test_cannot_edit_others_clip_but_can_view(client):
    clip = _ready_clip(client)
    _set(models.Clip, clip["id"], owner_id=_other_user_id())
    assert client.get(f"/api/clips/{clip['id']}").json()["can_edit"] is False
    assert client.patch(f"/api/clips/{clip['id']}", json={"caption": "x"}).status_code == 403
    assert client.post(f"/api/clips/{clip['id']}/render", json={}).status_code == 403
    assert client.delete(f"/api/clips/{clip['id']}").status_code == 403
    others = client.get("/api/clips?scope=others").json()
    assert clip["id"] in [c["id"] for c in others]


def test_stale_edit_is_rejected(client):
    clip = _ready_clip(client)
    first = client.patch(f"/api/clips/{clip['id']}", json={"base_updated_at": clip["updated_at"], "caption": "처음"})
    assert first.status_code == 200
    second = client.patch(f"/api/clips/{clip['id']}", json={"base_updated_at": clip["updated_at"], "caption": "늦은 수정"})
    assert second.status_code == 409


def test_scene_edits_are_checked(client):
    clip = _ready_clip(client)
    bad_photo = client.patch(f"/api/clips/{clip['id']}", json={"scenes": [{"photo": 9, "text": "a", "seconds": 3}]})
    assert bad_photo.status_code == 422 and "사진 번호" in bad_photo.json()["detail"]
    too_long = client.patch(f"/api/clips/{clip['id']}", json={"scenes": [{"photo": 1, "text": "a", "seconds": 7}] * 9})
    assert too_long.status_code == 422 and "60초" in too_long.json()["detail"]
    too_short = client.patch(f"/api/clips/{clip['id']}", json={"scenes": [{"photo": 1, "text": "a", "seconds": 0.5}]})
    assert too_short.status_code == 422


def test_candidates_are_my_posts_with_photos(client):
    mine = _post(client)
    other = _post(client)
    _set(models.Post, other["id"], owner_id=_other_user_id())
    ids = [c["id"] for c in client.get("/api/clips/candidates").json()]
    assert mine["id"] in ids and other["id"] not in ids


def test_cannot_edit_while_working_and_cancel(client):
    clip = _ready_clip(client)
    queued = client.post(f"/api/clips/{clip['id']}/render", json={"base_updated_at": clip["updated_at"]}).json()
    assert queued["status"] == models.CLIP_RENDER_QUEUED
    assert client.patch(f"/api/clips/{clip['id']}", json={"caption": "x"}).status_code == 409
    cancelled = client.post(f"/api/clips/{clip['id']}/cancel").json()
    assert cancelled["status"] == models.CLIP_READY


# ---------- 음악 ----------

def test_music_upload_limits_and_ownership(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "clip_music_max_files", 2)
    monkeypatch.setattr(get_settings(), "clip_music_max_mb", 1)
    with SessionLocal() as session:
        for track in session.scalars(select(models.ClipMusic)):
            session.delete(track)
        session.commit()
    up = lambda name, data: client.post("/api/clips/music", files={"file": (name, data, "audio/wav")}, data={"title": name})
    assert up("song.txt", b"hello").status_code == 415
    assert up("fake.wav", b"not a wav file at all").status_code == 415
    assert up("big.wav", _wav(70)).status_code == 413  # 8000Hz·16bit·70초 ≈ 1.1MB
    first = up("one.wav", _wav())
    assert first.status_code == 201, first.text
    assert up("two.wav", _wav()).status_code == 201
    assert up("three.wav", _wav()).status_code == 409  # 개수 상한
    listing = client.get("/api/clips/music").json()
    assert len(listing["items"]) == 2 and listing["max_files"] == 2

    clip = _ready_clip(client)
    music_id = first.json()["id"]
    chosen = client.patch(f"/api/clips/{clip['id']}", json={"music_id": music_id}).json()
    assert chosen["music_id"] == music_id and chosen["music_title"] == "one.wav"

    # 남의 음악은 고를 수 없다
    _set(models.ClipMusic, music_id, owner_id=_other_user_id())
    assert client.patch(f"/api/clips/{clip['id']}", json={"music_id": music_id}).status_code == 422
    assert client.delete(f"/api/clips/music/{music_id}").status_code == 404
    _set(models.ClipMusic, music_id, owner_id=users.local_user(SessionLocal()).id)

    # 지우면 고른 클립은 '음악 없음'
    assert client.delete(f"/api/clips/music/{music_id}").status_code == 204
    assert client.get(f"/api/clips/{clip['id']}").json()["music_id"] is None


# ---------- 가짜 제공자로 대본 → 영상 ----------

def _fake_render(scenes, music, out, workdir, look=None, sound="music", voice=None):
    _fake_render.looks.append(look)
    out.write_bytes(b"\x00\x00\x00\x18ftypmp42fake")
    return render.RenderResult(path=out, seconds=sum(s.seconds for s in scenes), bytes=out.stat().st_size,
                               elapsed=0.1, peak_mb=0)


_fake_render.looks = []


def test_flow_script_then_video(client, monkeypatch):
    if not HAS_FFMPEG:
        monkeypatch.setattr(render, "render", _fake_render)
    post = _post(client, photos=3)
    created = client.post("/api/clips", json={"post_id": post["id"]})
    assert created.status_code == 201
    clip = created.json()
    assert clip["status"] == models.CLIP_SCRIPT_QUEUED

    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    assert clip["status"] == models.CLIP_READY, clip["error"]
    assert limits.AI_SCENES_MIN <= len(clip["scenes"]) <= limits.AI_SCENES_MAX
    assert all(1 <= s["photo"] <= 3 for s in clip["scenes"])
    assert clip["caption"] and clip["hashtags"]

    rendered = client.post(f"/api/clips/{clip['id']}/render", json={"base_updated_at": clip["updated_at"]})
    assert rendered.status_code == 200
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    assert clip["status"] == models.CLIP_DONE, clip["error"]
    assert clip["video_url"] and clip["video_stale"] is False
    video = client.get(clip["video_url"])
    assert video.status_code == 200 and video.headers["content-type"] == "video/mp4"
    download = client.get(f"/api/clips/{clip['id']}/video?download=1")
    assert "attachment" in download.headers["content-disposition"]

    # 장면을 고치면 예전 영상, 다시 만들면 파일은 하나만 남는다
    edited = client.patch(f"/api/clips/{clip['id']}", json={"base_updated_at": clip["updated_at"], "scenes": clip["scenes"][:-1]})
    assert edited.json()["video_stale"] is True
    client.post(f"/api/clips/{clip['id']}/render", json={})
    assert worker.process_one()
    folder = Path(get_settings().upload_dir) / "clips" / str(clip["id"])
    assert len(list(folder.glob("clip-*.mp4"))) == 1

    assert client.delete(f"/api/clips/{clip['id']}").status_code == 204
    assert not folder.exists()


def test_claude_login_failure_closes_only_that_clip(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_provider", "codex")  # 가짜가 아니면 Claude를 부른다
    monkeypatch.setattr(get_settings(), "claude_code_oauth_token", "")
    post = _post(client)
    clip = client.post("/api/clips", json={"post_id": post["id"]}).json()
    paused = []
    monkeypatch.setattr(worker, "_pause", lambda *a: paused.append(a))
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    assert clip["status"] == models.CLIP_FAILED
    assert "서버의 Claude 로그인이 필요해요" in clip["error"]
    assert paused == []  # 블로그 글 대기열은 쉬지 않는다


def test_deleted_post_keeps_clip_but_blocks_new_work(client):
    clip = _ready_clip(client)
    assert client.delete(f"/api/posts/{clip['post_id']}").status_code == 204
    _set(models.Clip, clip["id"], post_id=None)  # SQLite는 외래 키 SET NULL을 강제하지 않는다
    current = client.get(f"/api/clips/{clip['id']}").json()
    assert current["post"] is None
    assert client.post(f"/api/clips/{clip['id']}/render", json={}).status_code == 409


# ---------- 실제 ffmpeg(이미지 안에서만) ----------

@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
def test_real_render_makes_vertical_h264_aac(tmp_path):
    photos = []
    for i, size in enumerate([(300, 400), (400, 300)]):
        path = tmp_path / f"p{i}.jpg"
        Image.new("RGB", size, ["tomato", "teal"][i]).save(path)
        photos.append(path)
    scenes = [render.SceneInput(photo=photos[0], text="첫 장면 · 크게", seconds=1.5),
              render.SceneInput(photo=photos[1], text="가운데\n두 줄 자막", seconds=1.5),
              render.SceneInput(photo=photos[0], text="앙호두 · 구미", seconds=1.5)]
    music = tmp_path / "m.wav"
    music.write_bytes(_wav(1.0))  # 영상보다 짧은 음악: 그대로 끝난다
    result = render.render(scenes, music, tmp_path / "out.mp4", tmp_path / "work")
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height:format=duration", "-of", "json",
         str(result.path)], capture_output=True, text=True, check=True).stdout)
    codecs = {s["codec_name"]: s for s in probe["streams"]}
    assert codecs["h264"]["width"] == 1080 and codecs["h264"]["height"] == 1920
    assert "aac" in codecs
    assert abs(float(probe["format"]["duration"]) - 4.5) < 0.2


def test_caption_png_stays_in_safe_area(tmp_path):
    out = tmp_path / "c.png"
    try:
        render.draw_caption("가운데 자막이 꽤 길어도 두 줄 안에", "body", out)
    except render.drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")
    box = Image.open(out).getbbox()
    assert box is not None
    left, top, right, bottom = box
    assert top >= render.SAFE_TOP and bottom <= render.HEIGHT - render.SAFE_BOTTOM
    assert right <= render.WIDTH - render.SAFE_RIGHT


# ---------- 스타일(기본·숏폼 자막형·정보형) ----------

def test_old_and_default_clips_are_basic(client):
    from sqlalchemy import text

    clip = _ready_clip(client)
    assert clip["style"] == "basic" and clip["style_label"] == "기본" and clip["headline"] == ""
    with SessionLocal() as session:  # 스타일 칸 없이 넣은 줄(0036 전에 만든 클립)도 basic
        session.execute(text(
            "INSERT INTO clips (owner_id, post_id, status, scenes, caption, hashtags, video_path, video_seconds,"
            " video_bytes, error, created_at, updated_at)"
            " SELECT owner_id, post_id, 'ready', scenes, '', hashtags, '', 0, 0, '', created_at, updated_at FROM clips"
            " WHERE id = :id"), {"id": clip["id"]})
        session.commit()
        old = session.scalars(select(models.Clip).order_by(models.Clip.id.desc())).first()
        assert old.style == "basic" and old.headline == ""


def test_create_with_style_and_patch_style_headline(client):
    post = _post(client)
    created = client.post("/api/clips", json={"post_id": post["id"], "make_script": False, "style": "shorts"}).json()
    assert created["style"] == "shorts" and created["style_label"] == "쇼츠 자막형"
    assert client.post("/api/clips", json={"post_id": post["id"], "style": "fancy"}).status_code == 422

    clip = client.patch(f"/api/clips/{created['id']}", json={"scenes": _scenes(), "style": "basic"}).json()
    _set(models.Clip, clip["id"], status=models.CLIP_DONE, video_path="clips/x/clip-1.mp4")
    clip = client.get(f"/api/clips/{clip['id']}").json()
    # 정보형이 아닐 때 위 제목만 고치면 영상은 그대로
    same = client.patch(f"/api/clips/{clip['id']}", json={"base_updated_at": clip["updated_at"], "headline": "구미 빵집"}).json()
    assert same["status"] == models.CLIP_DONE and same["headline"] == "구미 빵집"
    # 스타일을 바꾸면 예전 영상
    changed = client.patch(f"/api/clips/{clip['id']}", json={"base_updated_at": same["updated_at"], "style": "info"}).json()
    assert changed["style"] == "info" and changed["status"] == models.CLIP_READY and changed["video_stale"] is True
    # 정보형에서 위 제목을 바꿔도 예전 영상, 길면 20자로 맞춘다
    _set(models.Clip, clip["id"], status=models.CLIP_DONE)
    long = client.patch(f"/api/clips/{clip['id']}", json={"headline": "아주 " * 15 + "==맛집=="}).json()
    assert long["status"] == models.CLIP_READY and limits.visible_len(long["headline"]) <= limits.HEADLINE_MAX
    # 덮어쓰기 방지·만드는 중 409는 그대로
    assert client.patch(f"/api/clips/{clip['id']}", json={"base_updated_at": clip["updated_at"], "style": "basic"}).status_code == 409
    client.post(f"/api/clips/{clip['id']}/render", json={})
    assert client.patch(f"/api/clips/{clip['id']}", json={"style": "basic"}).status_code == 409


def test_marks_are_kept_tidied_and_not_counted():
    text = limits.clean_scene_text("==이 가격== ==실화?==\n==진짜== 감", 26, 3, True)
    assert text.count("==") == 4  # 강조는 두 개만
    assert limits.clean_scene_text("짝 안 맞는 ==표시", marks=True) == "짝 안 맞는 표시"
    assert limits.clean_scene_text("==강조== 지움", marks=False) == "강조 지움"
    assert limits.visible_len("==가나다라마바사아자==") == 9
    assert limits.clean_scene_text("가\n나\n다\n라", lines_max=3) == "가\n나\n다 라"


def test_top_title_shape():
    assert limits.clean_top_title("") == ""
    assert limits.clean_top_title("큰 줄만") == "\n큰 줄만"  # 줄 바꿈이 없으면 큰 줄(정보형에서 쓰던 값)
    assert limits.clean_top_title("작은 줄\n") == "작은 줄\n"  # 작은 줄만이어도 큰 줄로 바뀌지 않게
    assert limits.top_title_parts("작은 ==줄==\n큰 첫 줄\n둘째\n셋째") == ("작은 줄", ["큰 첫 줄", "둘째 셋째"])
    long = limits.clean_top_title("가" * 40 + "\n" + "나다 " * 20)
    small, big = limits.top_title_parts(long)
    assert len(small) <= limits.TOP_SMALL_MAX and sum(map(len, big)) <= limits.TOP_BIG_MAX
    # 정보형은 한 줄(쇼츠 모양이면 큰 줄만)
    assert limits.headline_for_style("작은 줄\n청주 카페", "info") == "청주 카페"
    assert limits.headline_for_style("구미 ==빵집==", "info") == "구미 ==빵집=="


@pytest.mark.parametrize("style", ["basic", "shorts", "info"])
def test_normalize_follows_style_limits(style):
    rules = limits.spec(style)
    raw = [{"photo": 1, "text": "==아주== 긴 자막 " * 6, "seconds": 9}] * 14
    result = limits.normalize_ai_scenes(raw, 2, "앙호두 · 구미시", style)
    assert len(result) == rules.scenes_max
    assert all(rules.seconds_min <= s["seconds"] <= rules.seconds_max for s in result)
    assert rules.total_min - 0.5 <= limits.total_seconds(result) <= rules.total_max + 0.5
    assert all(limits.visible_len(s["text"]) <= rules.text_max for s in result)
    assert all("==" not in s["text"] for s in result) if not rules.marks else True
    short = limits.normalize_ai_scenes([{"photo": 1, "text": "a", "seconds": 1}] * rules.scenes_min, 1, "", style)
    assert limits.total_seconds(short) >= min(rules.total_min, rules.seconds_max * rules.scenes_min) - 0.5


def test_prompts_differ_by_style():
    import dataclasses

    base = _request()
    shorts = script.build_prompt(dataclasses.replace(base, style="shorts"))
    info = script.build_prompt(dataclasses.replace(base, style="info"))
    basic = script.build_prompt(base)
    assert "강조 표시(==낱말==)나 색은 쓰지 않습니다" in shorts and "top_title" in shorts and "6~10개" in shorts
    assert '"headline"' in info and "14자" in info and "5~8개" in info
    assert "headline" not in basic and "top_title" not in basic and "top_title" not in info and "4~8개" in basic
    for prompt in (shorts, info, basic):
        assert "지어내지 않습니다" in prompt


def test_info_headline_is_read_or_falls_back():
    import dataclasses

    request = dataclasses.replace(_request(), style="info")
    answer = {"plan": _plan(), "scenes": _scenes(5), "caption": "설명", "hashtags": [], "headline": "구미 ==앙버터== 맛집"}
    assert script.write_script(request, lambda p, r: json.dumps(answer)).headline == "구미 ==앙버터== 맛집"
    answer.pop("headline")
    assert script.write_script(request, lambda p, r: json.dumps(answer)).headline == "앙호두"
    assert script.write_script(_request(), lambda p, r: json.dumps(answer)).headline == ""  # 기본은 위 제목 없음


@pytest.mark.parametrize("style", ["shorts", "info"])
def test_fake_provider_writes_style_script_and_render_gets_look(client, monkeypatch, style):
    monkeypatch.setattr(render, "render", _fake_render)
    post = _post(client, photos=3, store_hours="매일 10:00~20:00")
    clip = client.post("/api/clips", json={"post_id": post["id"], "style": style}).json()
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    rules = limits.spec(style)
    assert clip["status"] == models.CLIP_READY, clip["error"]
    assert rules.scenes_min <= len(clip["scenes"]) <= rules.scenes_max
    if style == "shorts":  # 쇼츠는 강조 표시를 쓰지 않는다(4단계)
        assert not any("==" in s["text"] for s in clip["scenes"])
        assert "\n" in clip["headline"]  # 작은 줄\n큰 줄
    assert clip["headline"]
    client.post(f"/api/clips/{clip['id']}/render", json={})
    _fake_render.looks.clear()
    assert worker.process_one()
    look = _fake_render.looks[-1]
    assert look.style == style and look.store_name == "앙호두"
    if style == "shorts":
        assert look.headline == clip["headline"]
    if style == "info":
        assert look.subline == "구미 송정동 빵집"  # 제목의 장소에서 가게 이름을 뺀 것
        assert ("영업시간", "매일 10:00~20:00") in look.store_info


def test_render_log_has_style():
    job = worker._ClipRenderJob(1)
    job.look = render.Look(style="info")
    message = job.finished_message(12, render.RenderResult(Path("x"), 30.0, 2048, 12.0, 300.0))
    assert "style info" in message and "ffmpeg peak 300MB" in message


def _font_or_skip():
    try:
        render.drawing.find_font()
    except render.drawing.CoverFontError:
        pytest.skip("한글 글꼴이 없는 PC")


def _inside_safe(path: Path, *, allow_full: bool = False):
    box = Image.open(path).getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    assert box is not None
    left, top, right, bottom = box
    assert top >= render.SAFE_TOP and bottom <= render.HEIGHT - render.SAFE_BOTTOM
    if not allow_full:
        assert left >= render.SAFE_LEFT - 2 and right <= render.WIDTH - render.SAFE_RIGHT + 2


@pytest.mark.parametrize("look", ["band", "outline", "hand", "box", "round", "serif"])
def test_shorts_captions_stay_in_safe_area(tmp_path, look):
    _font_or_skip()
    from app.clips import effects
    from app.clips.style_shorts import CENTER_Y, ShortsStyle

    style = ShortsStyle(render.Look(style="shorts", effects=effects.resolve({"caption": look}, "shorts")))
    style.caption_png("겉은 바삭하고 속은 ==촉촉한== 앙버터가 있어서", "body", tmp_path / "p.png")
    _inside_safe(tmp_path / "p.png")
    box = Image.open(tmp_path / "p.png").getchannel("A").getbbox()
    assert box[1] > 960 - 100 and box[3] < CENTER_Y + 200  # 가운데~가운데 아래, 작은 자막
    assert box[3] - box[1] < 220  # 두 줄이어도 작다
    # 강조 표시는 지우고 그린다: 표시가 있든 없든 같은 그림
    style.caption_png("겉은 바삭하고 속은 촉촉한 앙버터가 있어서", "body", tmp_path / "q.png")
    assert Image.open(tmp_path / "p.png").tobytes() == Image.open(tmp_path / "q.png").tobytes()
    style.caption_png("앙호두 · 구미시 송정동", "outro", tmp_path / "o.png")
    alpha = Image.open(tmp_path / "o.png").getchannel("A")
    assert alpha.getpixel((540, 100)) > 0  # 마지막 장면은 사진 전체를 공통 세기(185)로 어둡게
    assert alpha.crop((0, 0, render.WIDTH, render.SAFE_TOP + 300)).getextrema()[1] <= 185  # 위 제목 없음(어둡게 까는 것뿐)


def test_shorts_top_title_drawn_only_when_given(tmp_path):
    _font_or_skip()
    from app.clips.style_shorts import ShortsStyle

    titled = ShortsStyle(render.Look(style="shorts", headline="산타도 놀러 올 것 같은\n트리가 네 군데 있는\n청주 대형 카페"))
    titled.caption_png("입구부터 트리가 있어서", "body", tmp_path / "t.png")
    band = Image.open(tmp_path / "t.png").getchannel("A").crop((0, 0, render.WIDTH, 900)).getbbox()
    assert band is not None and band[1] >= render.SAFE_TOP and band[3] < 800
    plain = ShortsStyle(render.Look(style="shorts", headline=""))
    plain.caption_png("입구부터 트리가 있어서", "body", tmp_path / "n.png")
    assert Image.open(tmp_path / "n.png").getchannel("A").crop((0, 0, render.WIDTH, 900)).getbbox() is None


def _prepared(tmp_path, size, name):
    source = tmp_path / f"{name}.jpg"
    Image.new("RGB", size, "teal").save(source)
    out = tmp_path / f"{name}-ready.jpg"
    render.prepare_photo(source, out)
    return out


def test_square_and_wide_photos_fill_and_pan(tmp_path):
    tall = _prepared(tmp_path, (300, 400), "tall")
    square = _prepared(tmp_path, (1600, 1600), "square")
    wide = _prepared(tmp_path, (1600, 900), "wide")
    flat = _prepared(tmp_path, (2000, 900), "flat")  # 가로/세로 2.2: 예전처럼 흐린 배경
    assert Image.open(tall).size == (1620, 2880) and not render.is_pan_photo(tall)
    assert Image.open(square).size == (2880, 2880) and render.is_pan_photo(square)
    assert Image.open(wide).size[1] == 2880 and render.is_pan_photo(wide)
    assert Image.open(flat).size == (1620, 2880) and not render.is_pan_photo(flat)
    motion = ("1", "0", "0")
    first, second = render.photo_filter(square, 0, 60, motion), render.photo_filter(square, 1, 60, motion)
    assert "crop=w=1620:h=2880" in first and "zoompan" not in first
    assert f"({render.PAN_FROM}+(+" in first and f"({render.PAN_TO}+(-" in second  # 장면마다 방향을 번갈아
    assert "zoompan" in render.photo_filter(tall, 0, 60, motion) and "zoompan" in render.photo_filter(flat, 0, 60, motion)


def test_shorts_segment_has_no_flash_pop_or_punch(tmp_path):
    _font_or_skip()
    from app.clips.style_shorts import ShortsStyle

    photo = _prepared(tmp_path, (300, 400), "tall")
    style = ShortsStyle(render.Look(style="shorts"))
    for index in range(4):
        job = render.SceneJob(index=index, count=4, scene=render.SceneInput(photo, "자막", 2.0), photo=photo,
                              start=index * 2.0, total=8.0, workdir=tmp_path)
        joined = " ".join(style.segment("ffmpeg", job))
        assert "color=white" not in joined and "if(lt(on" not in joined and "concat" not in joined
        assert ("fade=t=out" in joined) is (index == 3)  # 바로 바뀌는 컷, 끝만 어두워진다


def test_info_frame_caption_and_card_layout(tmp_path):
    _font_or_skip()
    from app.clips.style_info import CAPTION_BOTTOM, PHOTO_Y, InfoStyle

    look = render.Look(style="info", headline="구미 ==앙버터== 맛집", subline="구미 송정동 빵집", store_name="앙호두",
                       area="구미시 송정동", store_info=(("주소", "경북 구미시 송정동 12-3"), ("영업시간", "매일 " * 30)))
    style = InfoStyle(look)
    style.draw_frame(tmp_path / "f.png")
    band = Image.open(tmp_path / "f.png").getchannel("A").crop((0, 0, render.WIDTH, PHOTO_Y)).getbbox()
    assert band is not None and band[1] >= render.SAFE_TOP and band[3] <= PHOTO_Y
    style.caption_png("바삭한 ==소금빵==이 제일 맛있어요 두 줄로 넘어가요", tmp_path / "c.png")
    _inside_safe(tmp_path / "c.png")
    assert Image.open(tmp_path / "c.png").getchannel("A").getbbox()[3] <= CAPTION_BOTTOM + 20  # 테두리만큼
    style._card("앙호두 · 구미시 송정동", tmp_path / "card.png")  # 영업시간이 길어도 넘치지 않게 줄여 그린다
    box = Image.open(tmp_path / "card.png").getchannel("A").point(lambda a: 255 if a > 200 else 0).getbbox()
    assert box[3] <= render.HEIGHT - render.SAFE_BOTTOM


def test_glyph_fallback_for_missing_middle_dot():
    from app.clips import richtext

    path = richtext.display_font()
    if "BlackHanSans" not in path:
        pytest.skip("검은고딕이 없는 PC")
    assert richtext.has_glyph(path, "가") and not richtext.has_glyph(path, "·")


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
@pytest.mark.parametrize("style", ["shorts", "info"])
def test_real_render_each_style(tmp_path, style):
    photos = []
    for i, size in enumerate([(300, 400), (400, 300), (300, 300)]):
        path = tmp_path / f"p{i}.jpg"
        Image.new("RGB", size, ["tomato", "teal", "gold"][i]).save(path)
        photos.append(path)
    scenes = [render.SceneInput(photo=photos[0], text="이 가격\n==실화?==", seconds=1.5),
              render.SceneInput(photo=photos[1], text="겉바속촉\n==앙버터==\n또 감", seconds=2.0),
              render.SceneInput(photo=photos[2], text="앙호두 · 구미", seconds=1.5)]
    look = render.Look(style=style, headline="구미 ==빵집==", subline="구미 송정동 빵집", store_name="앙호두", area="구미",
                       store_info=(("주소", "경북 구미시 송정동 12-3"),))
    result = render.render(scenes, None, tmp_path / "out.mp4", tmp_path / "work", look)
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height:format=duration", "-of", "json",
         str(result.path)], capture_output=True, text=True, check=True).stdout)
    codecs = {s["codec_name"]: s for s in probe["streams"]}
    assert codecs["h264"]["width"] == 1080 and codecs["h264"]["height"] == 1920 and "aac" in codecs
    assert abs(float(probe["format"]["duration"]) - 5.0) < 0.2


# ---------- 3단계: 기획(docs/tasks/clips.md '기획') ----------

@pytest.mark.parametrize("style", ["basic", "shorts", "info"])
def test_prompt_plans_first_and_does_not_ask_for_summary(style):
    import dataclasses

    prompt = script.build_prompt(dataclasses.replace(_request(), style=style))
    for step in ("[생각하는 순서]", "plan.understanding", "기획안 3개", "plan.concepts", "plan.chosen", "plan.why"):
        assert step in prompt
    assert "글 순서를 따르지 않아도 됩니다" in prompt and "당신의 말로" in prompt
    assert "다른 가게에 그대로 붙여도" in prompt
    assert "없는 메뉴·가격·순위·숫자를 지어내지 않습니다" in prompt and "가게 정보 블록" in prompt
    assert '"plan"' in prompt and '"understanding"' in prompt and '"chosen"' in prompt
    for summary in ("말투는 글과 같게", "글 내용만", "가장 좋았던 점", "후기 글로"):
        assert summary not in prompt
    assert "[이번에 쓸 기획" not in prompt and "[이미 본 기획" not in prompt


def test_style_tones_differ():
    import dataclasses

    shorts = script.build_prompt(dataclasses.replace(_request(), style="shorts"))
    info = script.build_prompt(dataclasses.replace(_request(), style="info"))
    basic = script.build_prompt(_request())
    assert "가볍게 둘러보는 흐름" in shorts and "이어 말합니다" in shorts
    assert "큰 제목 첫 줄\\n둘째 줄" in shorts  # JSON 줄 바꿈 표시는 글자 그대로(진짜 줄 바꿈 아님)
    assert "정보를 기획으로 묶는" in info and "headline" in info and "고른 기획" in info
    assert "차분한 흐름" in basic


def test_clip_asker_uses_planner_system_prompt(monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_provider", "codex")
    calls = []
    monkeypatch.setattr(claude_code, "run_text", lambda prompt, **kw: calls.append(kw) or "답")
    assert script.get_asker()("지시문", _request()) == "답"
    assert calls == [{"system_prompt": script.SYSTEM_PROMPT}]
    assert "기획" in script.SYSTEM_PROMPT and "요약하지 않고" in script.SYSTEM_PROMPT
    # 다른 호출자는 기본 시스템 지시문 그대로
    assert claude_code.SYSTEM_PROMPT in claude_code.command("/usr/bin/claude", "opus")
    assert script.SYSTEM_PROMPT in claude_code.command("/usr/bin/claude", "opus", script.SYSTEM_PROMPT)


def test_clip_model_default_is_opus():
    from app.config import Settings

    fields = Settings.model_fields
    assert fields["clip_claude_model"].default == "opus"
    assert fields["clip_claude_timeout_seconds"].default >= 300


def test_bad_plan_is_asked_again_then_fails():
    good = {"plan": _plan(), "scenes": _scenes(5), "caption": "설명", "hashtags": []}
    answers = [json.dumps({**good, "plan": _plan(n=4)}), json.dumps(good)]
    prompts = []

    def ask(prompt, request):
        prompts.append(prompt)
        return answers.pop(0)

    result = script.write_script(_request(), ask)
    assert "plan.concepts" in prompts[1] and "다시 요청" in prompts[1]
    assert result.plan["chosen"] == 1 and len(result.plan["concepts"]) == 3
    with pytest.raises(AIError, match="plan.chosen"):
        script.write_script(_request(), lambda p, r: json.dumps({**good, "plan": _plan(chosen=5)}))


def test_plan_text_is_trimmed_and_seen_is_kept():
    long_plan = {**_plan(), "understanding": "가" * 500,
                 "concepts": [{"title": "제" * 100, "idea": "흐" * 500, "hook": "훅" * 200}]}
    long_plan["chosen"] = 0
    plan = script.parse_plan(long_plan)
    assert len(plan["understanding"]) == script.PLAN_UNDERSTANDING_MAX
    concept = plan["concepts"][0]
    assert len(concept["title"]) == script.PLAN_TITLE_MAX and len(concept["idea"]) == script.PLAN_IDEA_MAX
    assert len(concept["hook"]) == script.PLAN_HOOK_MAX
    result = script.finish_plan(script.parse_plan(_plan()), _request())
    assert result["seen"] == ["기획0", "기획1", "기획2"]


def test_chosen_concept_goes_into_prompt_and_stays_chosen():
    import dataclasses

    req = dataclasses.replace(_request(), concept=("트리 모아 보기", "트리를 하나씩", "트리만 4개"), seen=("예전 기획",))
    prompt = script.build_prompt(req)
    assert "[이번에 쓸 기획: 사용자가 골랐습니다]" in prompt
    assert "트리 모아 보기" in prompt and "트리를 하나씩" in prompt and "트리만 4개" in prompt
    # Claude가 고른 기획을 다른 번호에 두거나 바꿔 써도 0번·chosen으로 박는다
    answer = {"plan": {**_plan(), "concepts": [{"title": "새 기획", "idea": "", "hook": ""},
                                               {"title": "트리 모아 보기", "idea": "바꿔 씀", "hook": "바꿔 씀"}],
                       "chosen": 0},
              "scenes": _scenes(5), "caption": "설명", "hashtags": []}
    plan = script.write_script(req, lambda p, r: json.dumps(answer)).plan
    assert plan["chosen"] == 0
    assert plan["concepts"][0] == {"title": "트리 모아 보기", "idea": "트리를 하나씩", "hook": "트리만 4개"}
    assert [c["title"] for c in plan["concepts"]] == ["트리 모아 보기", "새 기획"]
    assert plan["seen"] == ["예전 기획", "트리 모아 보기", "새 기획"]


def test_avoid_list_goes_into_prompt():
    req = script.request_for(_PostLike(), "shorts", {"avoid": ["기획0", "기획1", "기획0"]})
    assert req.avoid == ("기획0", "기획1")
    prompt = script.build_prompt(req)
    assert "[이미 본 기획" in prompt and "- 기획0" in prompt and "- 기획1" in prompt
    plan = json.loads(script.fake_answer(prompt, req))["plan"]
    assert not {c["title"] for c in plan["concepts"]} & {"기획0", "기획1"}


class _PostLike:
    title = "구미 송정동 빵집 앙호두 | 앙버터 맛집"
    store_name, place, store_address = "앙호두", "", "경북 구미시 송정동 12-3"
    store_hours = store_phone = store_transit = store_parking = ""
    body, tags = "버터가 듬뿍", []
    photos = [type("P", (), {"position": i, "note": f"메모{i}", "caption": ""})() for i in (1, 2, 3)]


def _order(scenes: list[dict]) -> list[int]:
    return [s["photo"] for s in scenes[:-1]]


@pytest.mark.parametrize("style", ["basic", "shorts", "info"])
def test_fake_script_has_plan_and_not_post_order(client, style):
    post = _post(client, photos=4)
    clip = client.post("/api/clips", json={"post_id": post["id"], "style": style}).json()
    assert clip["plan"] == {}
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    assert clip["status"] == models.CLIP_READY, clip["error"]
    plan = clip["plan"]
    assert len(plan["concepts"]) == 3 and 0 <= plan["chosen"] <= 2 and plan["understanding"] and plan["why"]
    assert "request" not in plan
    order = _order(clip["scenes"])
    assert order != sorted(order)  # 글 순서 그대로가 아님


def test_old_clip_plan_is_empty(client):
    clip = _ready_clip(client)
    _set(models.Clip, clip["id"], plan=None)
    assert client.get(f"/api/clips/{clip['id']}").json()["plan"] == {}
    assert all(c["plan"] == {} for c in client.get("/api/clips?scope=mine").json() if c["id"] == clip["id"])


def test_rescript_with_chosen_concept_and_more_concepts(client, monkeypatch):
    prompts = []
    real = script.fake_answer
    monkeypatch.setattr(script, "fake_answer", lambda p, r: prompts.append(p) or real(p, r))
    post = _post(client, photos=3)
    clip = client.post("/api/clips", json={"post_id": post["id"], "style": "shorts"}).json()
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    first = clip["plan"]
    other = first["concepts"][2]

    # 고르지 않은 기획으로 다시 만들기
    response = client.post(f"/api/clips/{clip['id']}/script", json={"base_updated_at": clip["updated_at"], "concept": other})
    assert response.status_code == 200 and response.json()["status"] == models.CLIP_SCRIPT_QUEUED
    assert "request" not in response.json()["plan"]  # 워커에게 넘기는 값은 화면에 안 나감
    with SessionLocal() as session:
        assert session.get(models.Clip, clip["id"]).plan["request"]["concept"]["title"] == other["title"]
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    assert "[이번에 쓸 기획" in prompts[-1] and other["hook"] in prompts[-1]
    assert clip["plan"]["concepts"][clip["plan"]["chosen"]]["title"] == other["title"]
    with SessionLocal() as session:
        assert "request" not in session.get(models.Clip, clip["id"]).plan

    # 다른 기획 3개 더 보기: 지금까지 본 이름을 모두 피한다
    seen = clip["plan"]["seen"]
    assert set(c["title"] for c in first["concepts"]) <= set(seen)
    response = client.post(f"/api/clips/{clip['id']}/script", json={"base_updated_at": clip["updated_at"], "avoid": []})
    assert response.status_code == 200
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    assert "[이미 본 기획" in prompts[-1] and all(f"- {title}" in prompts[-1] for title in seen)
    assert not {c["title"] for c in clip["plan"]["concepts"]} & set(seen)

    # 둘 다 보내면 422, 만드는 중이면 409
    both = client.post(f"/api/clips/{clip['id']}/script", json={"concept": other, "avoid": []})
    assert both.status_code == 422
    client.post(f"/api/clips/{clip['id']}/script", json={})
    assert client.post(f"/api/clips/{clip['id']}/script", json={"concept": other}).status_code == 409


def test_failed_rescript_keeps_plan_and_drops_request(client, monkeypatch):
    post = _post(client, photos=3)
    clip = client.post("/api/clips", json={"post_id": post["id"]}).json()
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    plan = clip["plan"]
    client.post(f"/api/clips/{clip['id']}/script", json={"concept": plan["concepts"][1]})
    monkeypatch.setattr(script, "fake_answer", lambda p, r: "형식 아님")
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    assert clip["status"] == models.CLIP_READY and "다시 만들지 못했어요" in clip["error"]
    assert clip["plan"] == plan
    with SessionLocal() as session:
        assert "request" not in session.get(models.Clip, clip["id"]).plan


# ---------- 4단계: 담백하게(docs/tasks/clips.md '담백하게') ----------

@pytest.mark.parametrize("style", ["basic", "shorts", "info"])
def test_prompt_tone_is_calm(style):
    import dataclasses

    prompt = script.build_prompt(dataclasses.replace(_request(), style=style))
    assert "[말투]" in prompt and "담백하게" in prompt
    for word in script.BANNED_WORDS:  # 쓰지 않는 말 목록이 지시문에 있다
        assert word in prompt
    assert "의문형 낚시 훅" in prompt and "숫자를 세며" in prompt and "느낌표" in prompt
    assert "평서문" in prompt and "이어 말하듯" in prompt and "설명글(caption)도 같은 말투" in prompt
    for angle in script.ANGLE_EXAMPLES:
        assert angle in prompt
    assert "상황(POV)" not in prompt and "비교·반전" not in prompt and "재미와 속도" not in prompt
    assert "저장해 두세요" not in prompt and "마지막 한 방" not in prompt


def test_shorts_marks_are_dropped_and_top_title_read():
    import dataclasses

    request = dataclasses.replace(_request(), style="shorts")
    answer = {"plan": _plan(), "caption": "설명", "hashtags": [],
              "scenes": [{"photo": 1, "text": "트리가 ==네 군데== 있는 카페", "seconds": 2.5}] * 7,
              "top_title": {"small": "연말에 가기 좋은 곳", "big": "트리가 네 군데 있는\n구미 카페"}}
    result = script.write_script(request, lambda p, r: json.dumps(answer))
    assert all("==" not in s["text"] for s in result.scenes)
    assert result.headline == "연말에 가기 좋은 곳\n트리가 네 군데 있는\n구미 카페"
    answer.pop("top_title")
    assert script.write_script(request, lambda p, r: json.dumps(answer)).headline == ""  # 빠지면 위 제목 없음


def test_patch_shorts_top_title_marks_video_stale(client):
    post = _post(client)
    clip = client.post("/api/clips", json={"post_id": post["id"], "style": "shorts", "make_script": False}).json()
    clip = client.patch(f"/api/clips/{clip['id']}", json={"scenes": _scenes()}).json()
    _set(models.Clip, clip["id"], status=models.CLIP_DONE, video_path="clips/x/clip-1.mp4")
    changed = client.patch(f"/api/clips/{clip['id']}", json={"headline": "작은 줄\n큰 줄 하나\n큰 줄 둘"}).json()
    assert changed["headline"] == "작은 줄\n큰 줄 하나\n큰 줄 둘" and changed["status"] == models.CLIP_READY
    cleared = client.patch(f"/api/clips/{clip['id']}", json={"headline": "\n"}).json()
    assert cleared["headline"] == ""


# ---------- 해설형도 위 고정 제목(12-12) ----------

def test_story_prompt_asks_top_title_and_reads_it():
    import dataclasses

    request = dataclasses.replace(_request(), style="story")
    prompt = script.build_prompt(request)
    assert "top_title" in prompt and '"top_title": {"small"' in prompt
    shorts = script.build_prompt(dataclasses.replace(request, style="shorts"))
    sentence = "영상 내내 위에 고정되는 제목. small은 작은 한 줄(16자 안팎, 기획의 느낌을 담은 말), big은 큰 제목(두 줄까지, 줄마다 12자 안팎"
    assert sentence in prompt and sentence in shorts  # 쇼츠와 같은 문장
    answer = {"plan": _plan(), "caption": "설명", "hashtags": [],
              "scenes": [{"photo": 1, "text": "트리가 / ==네 군데== 있어요", "seconds": 2.5}] * 7,
              "top_title": {"small": "연말에 가기 좋은 곳", "big": "트리가 네 군데 있는\n구미 카페"}}
    result = script.write_script(request, lambda p, r: json.dumps(answer))
    assert result.headline == "연말에 가기 좋은 곳\n트리가 네 군데 있는\n구미 카페"
    answer["top_title"] = "문자열이라 모양이 틀림"
    assert script.write_script(request, lambda p, r: json.dumps(answer)).headline == ""  # 틀리면 위 제목 없음(다시 묻지 않는다)
    answer.pop("top_title")
    assert script.write_script(request, lambda p, r: json.dumps(answer)).headline == ""


def test_story_look_draws_top_title_only_when_saved(client):
    post = _post(client)
    with SessionLocal() as session:
        row = session.get(models.Post, post["id"])
        assert script.look_for(row, "story", "").headline == ""  # 비면 가게 이름으로 채우지 않는다(예전 클립 그대로)
        assert script.look_for(row, "story", "작은 줄\n큰 줄").headline == "작은 줄\n큰 줄"


def test_patch_story_top_title_marks_video_stale(client):
    post = _post(client)
    clip = client.post("/api/clips", json={"post_id": post["id"], "style": "story", "make_script": False}).json()
    clip = client.patch(f"/api/clips/{clip['id']}", json={"scenes": _scenes()}).json()
    _set(models.Clip, clip["id"], status=models.CLIP_DONE, video_path="clips/x/clip-1.mp4")
    changed = client.patch(f"/api/clips/{clip['id']}", json={"headline": "작은 줄\n큰 줄 하나\n큰 줄 둘"}).json()
    assert changed["headline"] == "작은 줄\n큰 줄 하나\n큰 줄 둘" and changed["status"] == models.CLIP_READY
