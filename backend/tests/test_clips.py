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
    good = {"scenes": _scenes(4), "caption": "설명", "hashtags": ["a"]}
    assert script.parse_answer("```json\n" + json.dumps(good, ensure_ascii=False) + "\n```")["caption"] == "설명"
    for bad in ("JSON 아님", json.dumps({"scenes": _scenes(2), "caption": "", "hashtags": []}),
                json.dumps({"scenes": [{"photo": "x", "text": "a", "seconds": 1}] * 4, "caption": "", "hashtags": []}),
                json.dumps({"scenes": _scenes(4), "caption": 3, "hashtags": []})):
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
    answers = ["형식 아님", json.dumps({"scenes": _scenes(5), "caption": "설명", "hashtags": ["#앙호두", "구미 맛집"]})]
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

def _fake_render(scenes, music, out, workdir):
    out.write_bytes(b"\x00\x00\x00\x18ftypmp42fake")
    return render.RenderResult(path=out, seconds=sum(s.seconds for s in scenes), bytes=out.stat().st_size,
                               elapsed=0.1, peak_mb=0)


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
