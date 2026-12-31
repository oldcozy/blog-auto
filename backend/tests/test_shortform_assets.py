"""숏폼 장면 그림·영상 조각 올리기·바꾸기·빼기, 경고, 글자 카드, [지시문 복사], 영상 조각 길이 계획(이슈 #75).

바깥 AI·그림·영상 API는 부르지 않는다(AI_PROVIDER=fake, 그림·음성 제공자 none). 진짜 영상 시험은 ffmpeg가 있을 때만 돈다.
"""

import io
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, select

from app import models, worker
from app.clips import media as clip_media
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import assets, cards, jobs, states

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg·ffprobe가 없는 환경")
HUMAN_OR_END = set(states.HUMAN) | {models.SF_APPROVED, models.SF_CANCELLED}


@pytest.fixture(autouse=True)
def _shortform_env(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "shortform_image_provider", "none")
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    _wipe()
    yield
    _wipe()


def _wipe() -> None:
    with SessionLocal() as session:
        session.execute(delete(models.ShortformAsset))
        session.execute(delete(models.Shortform))
        session.execute(delete(models.AiUsage))
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _set(shortform_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


def _status(shortform_id: int) -> str:
    with SessionLocal() as session:
        return session.get(models.Shortform, shortform_id).status


def _run(shortform_id: int, limit: int = 40) -> str:
    for _ in range(limit):
        status = _status(shortform_id)
        if status in HUMAN_OR_END:
            return status
        assert worker.process_shortform() is True
    raise AssertionError("워커 걸음이 끝나지 않음")


def _get(client: TestClient, shortform_id: int) -> dict:
    response = client.get(f"/api/shortforms/{shortform_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _act(client: TestClient, sf: dict, action: str, expect: int = 200, **data) -> dict:
    response = client.post(f"/api/shortforms/{sf['id']}/{action}", json={"base_updated_at": sf["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _upload(client: TestClient, sf: dict, n: int, name: str, data: bytes, expect: int = 200, base: str | None = "") -> dict:
    form = {"base_updated_at": sf["updated_at"] if base == "" else base} if base is not None else {}
    response = client.post(f"/api/shortforms/{sf['id']}/scenes/{n}/upload", files={"file": (name, data)}, data=form)
    assert response.status_code == expect, response.text
    return response.json()


def _image(size=(1080, 1920), fmt="PNG", color="plum", exif=None) -> bytes:
    out = io.BytesIO()
    image = Image.new("RGB", size, color)
    if exif is not None:
        image.save(out, fmt, exif=exif)
    else:
        image.save(out, fmt)
    return out.getvalue()


def _video(path: Path, size: str, seconds: float, codec: tuple = ("-c:v", "libx264", "-preset", "ultrafast",
                                                                     "-pix_fmt", "yuv420p")) -> bytes:
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                    "-i", f"color=c=plum:size={size}:rate=10:duration={seconds}", *codec, str(path)],
                   check=True, timeout=120)
    return path.read_bytes()


def _voice_wait(client: TestClient, kinds: dict[int, str] | None = None) -> dict:
    """대본 확인까지 가서 장면 종류를 바꾸고(기본: 모두 글자 카드) 승인 ② → 그림·목소리 고르기."""
    response = client.post("/api/shortforms", json={"seed": "육교"})
    assert response.status_code == 201, response.text
    sf = response.json()
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    sf = _get(client, sf["id"])
    scenes = [dict(scene) for scene in sf["scenes"]]
    for n, kind in (kinds or {}).items():
        scenes[n - 1]["visual"] = {"kind": kind, "prompt": f"장면 {n} 지시문: 육교 위를 걷는 사람"}
    _set(sf["id"], scenes=scenes)
    sf = _act(client, _get(client, sf["id"]), "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    return _get(client, sf["id"])


def _visual(sf: dict, n: int) -> dict:
    return next(v for v in sf["visuals"] if v["n"] == n)


def _live(sf: dict, n: int) -> dict:
    return next(a for a in sf["assets"] if a["scene_no"] == n and a["status"] != models.SF_ASSET_REJECTED)


def _file(asset_path: str) -> Path:
    return Path(get_settings().upload_dir) / asset_path


def _asset_row(asset_id: int) -> models.ShortformAsset:
    with SessionLocal() as session:
        row = session.get(models.ShortformAsset, asset_id)
        session.expunge(row)
        return row


def _files(shortform_id: int) -> set[str]:
    """숏폼 폴더의 파일 이름(SQLite는 지운 id를 다시 쓰므로 앞 시험의 파일이 남아 있을 수 있어 전후를 비교한다)."""
    folder = jobs.shortform_dir(shortform_id)
    return {p.name for p in folder.iterdir()} if folder.is_dir() else set()


def _other_user_id() -> int:
    with SessionLocal() as session:
        user = session.scalar(select(models.User).where(models.User.username == "sfother"))
        if user is None:
            user = models.User(username="sfother", display_name="다른 사람", password_hash="")
            session.add(user)
            session.commit()
        return user.id


# ---------- 그림 올리기·바꾸기·빼기 ----------

def test_upload_image_replace_and_remove(client):
    sf = _voice_wait(client, {2: models.SF_ASSET_UPLOAD, 3: models.SF_ASSET_UPLOAD_VIDEO})
    assert sf["missing_pictures"] == [2, 3]
    assert _visual(sf, 2)["asset_id"] is None and not _visual(sf, 2)["ready"]

    # 세로 1080×1920 PNG: 경고 없음, JPEG로 저장(촬영 정보 지움)
    exif = Image.Exif()
    exif[0x8825] = {2: (37, 30, 0)}  # GPS
    sf = _upload(client, sf, 2, "flow.png", _image(exif=exif))
    first = _live(sf, 2)
    assert first["kind"] == models.SF_ASSET_UPLOAD and first["status"] == models.SF_ASSET_DONE and first["has_file"]
    assert (first["width"], first["height"]) == (1080, 1920) and first["quality_warnings"] == []
    assert sf["missing_pictures"] == [3] and _visual(sf, 2)["ready"] and _visual(sf, 2)["quality_warnings"] == []
    first_path = _file(_asset_row(first["id"]).path)
    assert first_path.is_file() and first_path.suffix == ".jpg"
    assert not Image.open(first_path).getexif()

    # 바꾸기: 작은 가로 webp → 받되 경고 둘, 예전 줄은 rejected·파일 지움
    sf = _upload(client, sf, 2, "small.webp", _image((640, 480), "WEBP"))
    second = _live(sf, 2)
    assert second["id"] != first["id"]
    assert any("세로" in w for w in second["quality_warnings"])
    assert any("흐릴 수 있어요" in w for w in second["quality_warnings"])
    assert _visual(sf, 2)["quality_warnings"] == second["quality_warnings"]
    rejected = next(a for a in sf["assets"] if a["id"] == first["id"])
    assert rejected["status"] == models.SF_ASSET_REJECTED and not rejected["has_file"]  # 파일을 지웠으니 없음으로
    assert not first_path.exists()

    # 세로지만 작은 그림: 흐림 경고만
    sf = _upload(client, sf, 2, "half.jpg", _image((540, 960), "JPEG"))
    warnings = _live(sf, 2)["quality_warnings"]
    assert len(warnings) == 1 and "540×960" in warnings[0] and "흐릴 수 있어요" in warnings[0]

    # 빼기 → 그 장면은 다시 빈 칸, [영상 만들기] 409, 또 빼면 409
    second_path = _file(_asset_row(_live(sf, 2)["id"]).path)
    sf = _act(client, sf, "scenes/2/remove")
    assert 2 in sf["missing_pictures"] and _visual(sf, 2)["asset_id"] is None
    assert not second_path.exists()
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    assert "2" in _act(client, _get(client, sf["id"]), "render", 409)["detail"]
    _act(client, _get(client, sf["id"]), "scenes/2/remove", 409)


def test_upload_rejects_bad_files(client, monkeypatch):
    sf = _voice_wait(client)
    files_before = _files(sf["id"])
    assert "jpg·png·webp" in _upload(client, sf, 1, "anim.gif", b"GIF89a....", 415)["detail"]
    assert _upload(client, sf, 1, "noext", b"abc", 415)
    assert _upload(client, sf, 1, "broken.png", b"not an image", 415)
    assert _upload(client, sf, 1, "empty.jpg", b"", 400)
    assert _upload(client, sf, 1, "text.mp4", b"hello this is text, not a video at all", 415)
    assert _upload(client, sf, 1, "text.webm", b"\x00" * 64, 415)
    monkeypatch.setattr(clip_media, "PHOTO_MAX_MB", 0)
    assert "MB" in _upload(client, sf, 1, "big.png", _image(), 413)["detail"]
    monkeypatch.setattr(clip_media, "MEDIA_MAX_MB", 0)
    assert "MB" in _upload(client, sf, 1, "big.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64, 413)["detail"]
    assert _upload(client, sf, 99, "a.png", _image(), 404)
    sf = _get(client, sf["id"])
    assert all(a["kind"] == models.SF_ASSET_CARD for a in sf["assets"])  # 바뀐 것 없음
    assert _files(sf["id"]) == files_before  # 받다 실패한 파일(.part·.jpg)은 남지 않는다


def test_upload_rules_owner_stale_and_state(client):
    sf = _voice_wait(client)
    # 덮어쓰기 방지: 예전 시각이면 409(파일도 남기지 않음)
    stale = "2000-01-01T00:00:00+00:00"
    _upload(client, sf, 1, "a.png", _image(), 409, base=stale)
    _act(client, {**sf, "updated_at": stale}, "scenes/1/card", 409, main="1973")
    _act(client, {**sf, "updated_at": stale}, "scenes/1/remove", 409)
    _act(client, {**sf, "updated_at": stale}, "visual-style", 409, text="수채")
    # 올리면 updated_at이 바뀌어 예전 화면의 요청은 409
    after = _upload(client, sf, 1, "a.png", _image())
    assert after["updated_at"] != sf["updated_at"]
    _act(client, sf, "scenes/1/remove", 409)

    # 남의 것은 403
    _set(sf["id"], owner_id=_other_user_id())
    sf = _get(client, sf["id"])
    assert not sf["can_edit"]
    _upload(client, sf, 1, "a.png", _image(), 403)
    _act(client, sf, "scenes/1/card", 403)
    _act(client, sf, "scenes/1/remove", 403)
    _act(client, sf, "visual-style", 403, text="수채")


def test_upload_only_after_script_approval(client):
    response = client.post("/api/shortforms", json={"seed": "육교"})
    sf = response.json()
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    sf = _get(client, sf["id"])
    assert "승인한 뒤" in _upload(client, sf, 1, "a.png", _image(), 409)["detail"]
    assert "승인한 뒤" in _act(client, sf, "scenes/1/card", 409)["detail"]
    for status in (models.SF_ASSETS_QUEUED, models.SF_VOICE_QUEUED, models.SF_RENDERING):
        _set(sf["id"], status=status)
        assert "바꿀 수 없어요" in _upload(client, _get(client, sf["id"]), 1, "a.png", _image(), 409)["detail"]
    _set(sf["id"], status=models.SF_CANCELLED)
    assert "그만둔" in _upload(client, _get(client, sf["id"]), 1, "a.png", _image(), 409)["detail"]
    assert "그만둔" in _act(client, _get(client, sf["id"]), "visual-style", 409, text="수채")["detail"]


def test_changing_picture_in_final_review_goes_back_and_keeps_old_video(client, monkeypatch):
    """영상 확인에서 그림을 바꾸거나 카드로 바꾸거나 빼면 '그림·목소리 고르기'로 돌아가 승인 ③만 풀리고(①② 그대로),
    오류를 비운다. 만든 영상은 새 영상이 나올 때까지 예전 영상으로 둔다(이슈 #75 [메인] PR #82 검토 3번, #145)."""
    sf = _voice_wait(client)
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    video = Path(get_settings().upload_dir) / "shortforms/x/video.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"mp4")
    monkeypatch.setattr(jobs, "render_video", lambda data: ("shortforms/x/video.mp4", 30.0))
    for action in ("upload", "card", "remove"):
        sf = _act(client, _get(client, sf["id"]), "render")
        assert _run(sf["id"]) == models.SF_FINAL_REVIEW
        _set(sf["id"], error="예전 오류", final_approved_at=None)
        sf = _get(client, sf["id"])
        assert sf["has_video"] and sf["video_seconds"] == 30.0
        if action == "upload":
            sf = _upload(client, sf, 1, "a.png", _image())
        elif action == "card":
            sf = _act(client, sf, "scenes/1/card", main="1973년")
        else:
            sf = _act(client, sf, "scenes/2/remove")
        assert sf["status"] == models.SF_VOICE_WAIT and sf["final_approved_at"] is None
        assert sf["script_approved_at"] and sf["topic_approved_at"]  # ①②는 그대로
        assert sf["has_video"] and sf["old_video"] and sf["undo"] and sf["error"] == ""
        if action == "remove":
            sf = _act(client, sf, "scenes/2/card")  # 다시 채워 다음 차례로


def test_approved_shortform_pictures_are_locked(client, monkeypatch):
    """완성(approved)된 편은 그림·영상을 바꿀 수 없다(409, 목소리 #80과 같은 정책). 상태·승인 ③·영상은 그대로."""
    sf = _voice_wait(client)
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    monkeypatch.setattr(jobs, "render_video", lambda data: ("shortforms/x/video.mp4", 30.0))
    sf = _act(client, _get(client, sf["id"]), "render")
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    sf = _act(client, _get(client, sf["id"]), "approve-final")
    assert sf["status"] == models.SF_APPROVED
    files_before = _files(sf["id"])
    assert "완성된" in _upload(client, sf, 1, "a.png", _image(), 409)["detail"]
    assert "완성된" in _act(client, sf, "scenes/1/card", 409, main="1973년")["detail"]
    assert "완성된" in _act(client, sf, "scenes/1/remove", 409)["detail"]
    after = _get(client, sf["id"])
    assert after["status"] == models.SF_APPROVED and after["final_approved_at"] and after["has_video"]
    assert after["updated_at"] == sf["updated_at"] and after["assets"] == sf["assets"]
    assert _files(sf["id"]) == files_before  # 받은 파일도 남지 않음


def test_style_does_not_change_approvals(client, monkeypatch):
    sf = _voice_wait(client)
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    monkeypatch.setattr(jobs, "render_video", lambda data: ("shortforms/x/video.mp4", 30.0))
    sf = _act(client, _get(client, sf["id"]), "render")
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    sf = _act(client, _get(client, sf["id"]), "approve-final")
    sf = _act(client, sf, "visual-style", text="  부드러운   수채 삽화  ")
    assert sf["status"] == models.SF_APPROVED and sf["final_approved_at"] and sf["visual_style"] == "부드러운 수채 삽화"


# ---------- 영상 조각 ----------

@needs_ffmpeg
def test_upload_video_reads_seconds_and_resolution(client, tmp_path, monkeypatch):
    sf = _voice_wait(client, {2: models.SF_ASSET_UPLOAD_VIDEO, 3: models.SF_ASSET_UPLOAD_VIDEO})
    scene_seconds = _visual(sf, 2)["scene_seconds"]
    assert scene_seconds == 4.0  # 가짜 대본의 장면 길이

    # 세로 1080×1920 mp4, 장면보다 짧음 → 마지막 프레임 멈춤 계획과 경고
    sf = _upload(client, sf, 2, "flow.mp4", _video(tmp_path / "v.mp4", "1080x1920", 2.0))
    asset = _live(sf, 2)
    assert asset["kind"] == models.SF_ASSET_UPLOAD_VIDEO and abs(asset["seconds"] - 2.0) < 0.2
    assert (asset["width"], asset["height"]) == (1080, 1920) and asset["quality_warnings"] == []
    plan = _visual(sf, 2)["video_plan"]
    assert plan["scene_seconds"] == 4.0 and abs(plan["freeze_seconds"] - (4.0 - 2.0 / 0.85)) < 0.2 and plan["trimmed_seconds"] == 0
    assert any("멈춰" in w for w in _visual(sf, 2)["quality_warnings"])
    assert sf["missing_pictures"] == [3]

    # 가로·작은 webm, 장면보다 김 → 앞부분만(자르기), 경고 둘
    webm = _video(tmp_path / "v.webm", "320x180", 6.0, ("-c:v", "libvpx", "-b:v", "200k", "-deadline", "realtime"))
    sf = _upload(client, sf, 3, "flow.webm", webm)
    asset = _live(sf, 3)
    assert (asset["width"], asset["height"]) == (320, 180) and abs(asset["seconds"] - 6.0) < 0.3
    assert any("세로" in w for w in asset["quality_warnings"]) and any("흐릴" in w for w in asset["quality_warnings"])
    plan = _visual(sf, 3)["video_plan"]
    assert plan["take_seconds"] == 5.0 and plan["freeze_seconds"] == 0 and plan["trimmed_seconds"] > 0.7  # 1.25배까지
    assert not any("멈춰" in w for w in _visual(sf, 3)["quality_warnings"])
    assert sf["missing_pictures"] == []

    # 렌더(이슈 #5)로 넘어가는 계획
    seen = {}

    def fake_render(data):
        seen["data"] = data
        return "shortforms/x/video.mp4", 30.0

    monkeypatch.setattr(jobs, "render_video", fake_render)
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    _act(client, _get(client, sf["id"]), "render")
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    data = seen["data"]
    assert set(data.plans) == {2, 3}
    # 목소리 걸음(#80)이 장면 길이(scenes[].seconds)를 목소리에 맞춰 다시 적는다. 계획은 그 길이를 따른다
    lengths = {int(scene["n"]): float(scene["seconds"]) for scene in data.scenes}
    for n, clip in ((2, 2.0), (3, 6.0)):
        plan = data.plans[n]
        assert plan.scene_seconds == pytest.approx(lengths[n], abs=0.01)
        assert plan.take_seconds == pytest.approx(min(lengths[n], clip), abs=0.3)
        assert plan.freeze_seconds == pytest.approx(max(0.0, lengths[n] - clip), abs=0.3)
        assert plan.trimmed_seconds == pytest.approx(max(0.0, clip - lengths[n]), abs=0.3)
    assert data.visuals[2].is_video and data.visuals[2].plan(5.0).freeze_seconds > 2.5
    assert data.visuals[1].plan(5.0) is None  # 그림·카드는 계획 없음
    assert _file(data.visuals[2].path).is_file()


@needs_ffmpeg
def test_video_without_frames_or_too_long_is_rejected(client, tmp_path, monkeypatch):
    sf = _voice_wait(client)
    audio = tmp_path / "a.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                    "-c:a", "aac", str(audio)], check=True, timeout=120)
    assert "영상이 들어 있지 않은" in _upload(client, sf, 1, "sound.mp4", audio.read_bytes(), 415)["detail"]
    monkeypatch.setattr(assets, "VIDEO_MAX_SECONDS", 1.0)
    assert "초까지" in _upload(client, sf, 1, "long.mp4", _video(tmp_path / "l.mp4", "108x192", 2.0), 413)["detail"]
    sf = _get(client, sf["id"])
    assert all(a["kind"] == models.SF_ASSET_CARD for a in sf["assets"])


def test_plan_video_freeze_and_trim():
    short = assets.plan_video(2.5, 4.0)
    assert (short.speed, short.take_seconds, short.freeze_seconds, short.trimmed_seconds) == (0.85, 2.5, pytest.approx(1.059), 0.0)
    assert "멈춰요" in assets.plan_warnings(short, 2)[0]
    long = assets.plan_video(8.0, 4.0)
    assert (long.speed, long.take_seconds, long.freeze_seconds, long.trimmed_seconds) == (1.25, 5.0, 0.0, 3.0)
    assert "장면 2" in assets.plan_warnings(long, 2)[0] and "잘려요" in assets.plan_warnings(long, 2)[0]
    exact = assets.plan_video(4.0, 4.0)
    assert (exact.freeze_seconds, exact.trimmed_seconds) == (0.0, 0.0)
    assert assets.plan_warnings(assets.plan_video(3.5, 4.0), 2) == []  # 속도로 다 맞으면 알리지 않는다


def test_quality_warnings_rules():
    assert assets.quality_warnings(models.SF_ASSET_UPLOAD, 1080, 1920) == []
    assert assets.quality_warnings(models.SF_ASSET_UPLOAD_VIDEO, 1440, 2560) == []
    assert len(assets.quality_warnings(models.SF_ASSET_UPLOAD_VIDEO, 720, 1280)) == 1
    both = assets.quality_warnings(models.SF_ASSET_UPLOAD_VIDEO, 1920, 1080)
    assert len(both) == 1 and "세로(9:16) 영상" in both[0]  # 가로 1920×1080은 크기는 충분, 세로가 아님
    assert len(assets.quality_warnings(models.SF_ASSET_UPLOAD, 800, 800)) == 2


# ---------- 글자 카드 ----------

def test_cards_are_drawn_on_plan_and_on_switch(client):
    sf = _voice_wait(client)
    for asset in sf["assets"]:  # 승인 ② 뒤 그림 걸음이 카드를 바로 그린다
        assert asset["kind"] == models.SF_ASSET_CARD and asset["has_file"]
        image = Image.open(_file(_asset_row(asset["id"]).path))
        assert image.size == (cards.WIDTH, cards.HEIGHT) == (1080, 1920)
    # 가짜 조사의 사실 c1(연도 1973)이 이어진 장면 2는 숫자 카드가 기본
    assert _visual(sf, 2)["card"]["main"] == "1973년"
    assert _visual(sf, 1)["card"]["main"]  # 이어진 사실이 없으면 장면 글

    old_path = _file(_asset_row(_live(sf, 1)["id"]).path)
    sf = _act(client, sf, "scenes/1/card", main="40m", sub="육교 길이")
    card = _live(sf, 1)
    assert card["kind"] == models.SF_ASSET_CARD and card["prompt"] == "40m\n육교 길이" and card["ai_generated"] is False
    assert _visual(sf, 1)["card"] == {"main": "40m", "sub": "육교 길이"}
    assert _file(_asset_row(card["id"]).path).is_file() and not old_path.exists()
    assert sf["missing_pictures"] == []


def test_card_text_defaults():
    research = {"claims": [{"id": "c1", "kind": "number", "value": "1,200", "unit": "개"},
                           {"id": "c2", "kind": "name", "value": "세종"}]}
    assert cards.card_text({"text": "전국에 / 육교가 많다", "claim_ids": ["c1"]}, research).main == "1,200개"
    marked = cards.card_text({"text": "이건 ==착시== 때문이에요", "claim_ids": ["c2"]}, research)
    assert marked.main == "착시" and marked.sub == ""  # 자막 문장을 카드에 다시 적지 않는다(이슈 #137)
    plain = cards.card_text({"text": "육교는 / 왜 사라질까"}, research)
    assert plain.main == "육교는 왜 사라질까" and plain.sub == ""
    assert cards.card_text({"text": "아무거나"}, research, "100년\n오래됨").main == "100년"
    assert cards.card_text({"text": ""}, None).main == "…"


def test_card_render_size_and_long_text():
    image = cards.render(cards.CardText("가나다라마바사아자차카타파하" * 2, "아주 긴 설명 " * 10))
    assert image.size == (1080, 1920) and image.mode == "RGB"
    assert cards.render(cards.CardText("1973·2024")).size == (1080, 1920)  # 검은고딕에 없는 글자는 본문 글꼴로


# ---------- [지시문 복사] ----------

def test_full_prompt_has_scene_style_and_fixed_rules(client):
    sf = _voice_wait(client, {2: models.SF_ASSET_UPLOAD_VIDEO, 3: models.SF_ASSET_UPLOAD})
    video = _visual(sf, 2)
    assert video["kind"] == models.SF_ASSET_UPLOAD_VIDEO and video["prompt"].startswith("장면 2 지시문")
    assert video["full_prompt"].startswith(video["prompt"])
    assert "9:16" in video["full_prompt"] and "기준 그림" in video["full_prompt"] and "글자" in video["full_prompt"]
    assert "약 4초" in video["full_prompt"] and "화풍:" not in video["full_prompt"]
    assert _visual(sf, 3)["full_prompt"].split("\n")[-1].startswith("세로 9:16(1080×1920) 그림")
    assert _visual(sf, 1)["full_prompt"] == ""  # 글자 카드는 지시문이 없다

    sf = _act(client, sf, "visual-style", text="단순한 3D, 파스텔 색")
    assert sf["visual_style"] == "단순한 3D, 파스텔 색"
    lines = _visual(sf, 2)["full_prompt"].split("\n")
    assert lines[0] == _visual(sf, 2)["prompt"] and lines[1] == "화풍: 단순한 3D, 파스텔 색" and "9:16" in lines[2]
    assert "화풍: 단순한 3D, 파스텔 색" in _visual(sf, 3)["full_prompt"]


def test_others_can_read_visuals(client):
    sf = _voice_wait(client, {2: models.SF_ASSET_UPLOAD_VIDEO})
    _set(sf["id"], owner_id=_other_user_id())
    listed = client.get("/api/shortforms", params={"scope": "others"}).json()
    assert [(item["id"], item["can_edit"]) for item in listed] == [(sf["id"], False)]
    seen = _get(client, sf["id"])
    assert _visual(seen, 2)["full_prompt"] and not seen["can_edit"]


def test_state_change_while_receiving_drops_the_file(client, monkeypatch):
    """파일을 받는 사이 상태가 바뀌면(영상 만들기 시작 등) 409이고 받은 파일은 남기지 않는다."""
    sf = _voice_wait(client)
    real = assets.save_upload

    def save_then_change(*args, **kwargs):
        saved = real(*args, **kwargs)
        seen["path"] = saved.path
        _set(sf["id"], status=models.SF_VOICE_QUEUED)
        return saved

    seen = {}
    monkeypatch.setattr(assets, "save_upload", save_then_change)
    assert "바꿀 수 없어요" in _upload(client, sf, 1, "a.png", _image(), 409, base=None)["detail"]
    assert not seen["path"].exists()
    assert all(a["kind"] == models.SF_ASSET_CARD for a in _get(client, sf["id"])["assets"])


def test_card_text_rules_via_api(client):
    sf = _voice_wait(client)
    # 작은 글자만 적으면 큰 글자는 장면에서 고르고 작은 글자는 적은 것
    sf = _act(client, sf, "scenes/2/card", sub="처음 생긴 해")
    assert _visual(sf, 2)["card"] == {"main": "1973년", "sub": "처음 생긴 해"}
    # 큰 글자 안의 줄바꿈은 한 줄로, 너무 길면 422(말없이 자르지 않는다)
    sf = _act(client, sf, "scenes/2/card", main="40\nm", sub="")
    assert _visual(sf, 2)["card"]["main"] == "40 m"
    _act(client, sf, "scenes/2/card", 422, main="가" * (cards.MAIN_MAX + 1))
    _act(client, sf, "scenes/2/card", 422, sub="가" * (cards.SUB_MAX + 1))


def test_card_draw_failure_is_redrawn_before_render(client, monkeypatch):
    """승인 ② 때 카드를 못 그리면(글꼴 없음 등) path가 비고, 영상 만들기 걸음이 한 번 더 그린다. 그래도 안 되면 영상을 만들지 않는다."""
    real = cards.save

    def broken(*args, **kwargs):
        raise OSError("글꼴 없음")

    monkeypatch.setattr(cards, "save", broken)
    sf = _voice_wait(client)
    assert sf["assets"] and not any(a["has_file"] for a in sf["assets"])
    _set(sf["id"], voice_path="shortforms/x/voice.m4a")
    seen = {}

    def fake_render(data):
        seen["data"] = data
        return "shortforms/x/video.mp4", 30.0

    monkeypatch.setattr(jobs, "render_video", fake_render)
    _act(client, _get(client, sf["id"]), "render")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT  # 여전히 못 그림 → 영상 안 만듦, 까닭을 남김
    assert "글자 카드" in _get(client, sf["id"])["error"] and "data" not in seen

    monkeypatch.setattr(cards, "save", real)
    _act(client, _get(client, sf["id"]), "render")
    assert _run(sf["id"]) == models.SF_FINAL_REVIEW
    assert all(_file(v.path).is_file() for v in seen["data"].visuals.values())
    assert all(a["has_file"] for a in _get(client, sf["id"])["assets"])


@needs_ffmpeg
def test_rotated_phone_video_counts_as_vertical(tmp_path):
    """휴대폰 세로 영상(가로로 저장 + 회전 정보)은 세로로 읽는다."""
    out = tmp_path / "rot.mp4"
    made = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-display_rotation", "90", "-f", "lavfi",
                           "-i", "color=c=plum:size=320x180:rate=10:duration=1", "-c:v", "libx264", "-preset",
                           "ultrafast", "-pix_fmt", "yuv420p", str(out)], capture_output=True, timeout=120)
    if made.returncode != 0:
        pytest.skip("이 ffmpeg는 -display_rotation을 모름")
    info = assets.probe_video(out)
    assert (info["width"], info["height"]) == (180, 320)
