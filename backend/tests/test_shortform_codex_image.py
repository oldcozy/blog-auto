"""숏폼 장면 그림을 Codex CLI 그림 만들기로(이슈 #90). 실제 Codex는 부르지 않는다.

가짜 `codex` 실행 파일(셸 스크립트)이 작업 폴더에 PNG를 쓰고, 받은 인자·지시문을 기록한다. 그것으로 제공자(명령 모양·
1080×1920 맞추기·오류 문구), auto 기본값, 승인 ② 뒤 자동 채우기·기준 그림(-i), [AI 그림 모두 만들기]·[다시 그리기],
설명란 AI 표시를 본다.
"""

import io
import os
import shlex
import stat
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import delete, select

from app import logins, models, worker
from app.ai import shortform as writer
from app.ai.base import AIAuthError, AIError, AIQuotaError
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import description, jobs, providers, states
from app.timeutil import now as _now

HUMAN_OR_END = set(states.HUMAN) | {models.SF_APPROVED, models.SF_CANCELLED}
SECRET_OUTPUT = "TOKEN-sk-should-not-leak"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "shortform_image_provider", "codex")
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    monkeypatch.setattr(settings, "shortform_image_timeout_seconds", 60)
    monkeypatch.setattr(settings, "codex_model", "")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    _wipe()
    yield
    _wipe()


def _wipe() -> None:
    with SessionLocal() as session:
        session.execute(delete(models.ShortformAsset))
        session.execute(delete(models.Shortform))
        session.execute(delete(models.AiUsage))
        session.execute(delete(models.ServiceLogin))
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


# ---------- 가짜 codex ----------

def _png(path: Path, size=(936, 1664), color="steelblue") -> Path:
    Image.new("RGB", size, color).save(path, "PNG")
    return path


class FakeCodex:
    """가짜 codex 실행 파일. calls()는 부를 때마다 남긴 (인자 목록, 지시문)."""

    def __init__(self, folder: Path, body: str):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.log = folder / "calls"
        self.log.mkdir(exist_ok=True)
        self.source = _png(folder / "source.png")
        self.bin = folder / "codex"
        log = shlex.quote(str(self.log))
        self.bin.write_text(
            "#!/bin/sh\n"
            f"n=$(ls {log} | wc -l); d={log}/$n; mkdir -p \"$d\"\n"
            "for a in \"$@\"; do printf '%s\\n' \"$a\"; done > \"$d/args\"\n"
            "cat > \"$d/prompt\"\n"
            "pwd > \"$d/cwd\"\n"
            + body.replace("$SOURCE", shlex.quote(str(self.source))) + "\n"
        )
        self.bin.chmod(self.bin.stat().st_mode | stat.S_IEXEC)

    def calls(self) -> list[tuple[list[str], str]]:
        out = []
        for d in sorted(self.log.iterdir(), key=lambda p: int(p.name)):
            out.append(((d / "args").read_text().splitlines(), (d / "prompt").read_text()))
        return out


# 진짜 Codex처럼 그림을 기본 자리($CODEX_HOME/generated_images/<세션>/exec-<n>.png)에만 둔다(작업 폴더에는 쓰지 않는다)
GEN = 'g="$CODEX_HOME/generated_images/sess-$n"; mkdir -p "$g"; cp $SOURCE "$g/exec-$n.png"'
WRITES_GENERATED = GEN


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    def make(body: str = WRITES_GENERATED) -> FakeCodex:
        fake = FakeCodex(tmp_path / f"fake-{len(list(tmp_path.glob('fake-*')))}", body)
        monkeypatch.setattr(get_settings(), "codex_bin", str(fake.bin))
        return fake
    return make


def _size(data: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(data)).size


def _generated(tmp_path) -> Path:
    return tmp_path / "codex-home" / "generated_images"


# ---------- 제공자 ----------

def test_codex_image_makes_vertical_png_and_zero_cost(fake_codex, tmp_path):
    fake = fake_codex()
    result = providers.make_image("육교 위에서 내려다본 도시", style="")
    assert result.provider == "codex" and result.cost_usd == 0.0 and result.ext == "png" and result.unit == "image"
    assert _size(result.data) == (1080, 1920)  # 936×1664를 lanczos로 키움
    [(args, prompt)] = fake.calls()
    assert args[:2] == ["exec", "--skip-git-repo-check"]
    # 셸 끔·읽기 전용·남기지 않는 세션(PR #92 [메인] 검토)
    assert args[args.index("-s") + 1] == "read-only" and "--ephemeral" in args and "--json" in args
    assert "features.shell_tool=false" in args and "features.unified_exec=false" in args
    assert "workspace-write" not in args and "features.image_generation=true" in args
    assert 'web_search="disabled"' in args
    assert "-i" not in args and args[-1] == "-"
    assert "육교 위에서 내려다본 도시" in prompt and providers.DEFAULT_STYLE in prompt
    assert "no text" in prompt and "9:16" in prompt and "Do not run any commands." in prompt
    assert "save" not in prompt.lower()  # 파일 저장은 시키지 않는다
    assert providers.REFERENCE_RULE not in prompt  # 기준 그림이 없으면 색감 맞추기 문구도 없다
    # 받은 원본과 빈 하위 폴더는 지우고 기본 자리 폴더는 둔다
    assert _generated(tmp_path).is_dir() and list(_generated(tmp_path).iterdir()) == []


def test_codex_image_crops_other_ratio_and_uses_reference(fake_codex, tmp_path):
    fake = fake_codex()
    _png(fake.source, size=(1200, 1200))
    reference = _png(tmp_path / "ref.png")
    result = providers.make_image("다리", style="수채 삽화", reference=reference)
    assert _size(result.data) == (1080, 1920)
    [(args, prompt)] = fake.calls()
    at = args.index("-i")
    assert args[at + 1] == str(reference.resolve()) and args[at + 2].startswith("--") and args[-1] == "-"
    assert "Style: 수채 삽화" in prompt and providers.DEFAULT_STYLE not in prompt
    assert providers.REFERENCE_RULE in prompt
    # 기준 그림은 색감만(이슈 #105): 예전 "같은 화풍·같은 색" 문구는 없고, 물건·배경·구도는 따라 그리지 말라고 한다
    assert "same style, same colors" not in prompt and "ONLY its color palette" in prompt
    assert "Do NOT copy its objects, props, background, place, composition or camera angle" in prompt


def test_reference_failure_retries_without_reference(fake_codex, tmp_path):
    """기준 그림을 넣은 호출이 실패하면 기준 그림 없이(고정 문구만) 한 번 더 한다(이슈 #90 ②)."""
    fake = fake_codex('for a in "$@"; do [ "$a" = "-i" ] && exit 2; done; ' + GEN)
    result = providers.make_image("다리", reference=_png(tmp_path / "ref.png"))
    assert _size(result.data) == (1080, 1920)
    (first, first_prompt), (second, second_prompt) = fake.calls()
    assert "-i" in first and providers.REFERENCE_RULE in first_prompt
    assert "-i" not in second and providers.REFERENCE_RULE not in second_prompt


def test_reference_auth_failure_does_not_retry(fake_codex, tmp_path):
    fake = fake_codex('echo "Error: not logged in" >&2; exit 1')
    with pytest.raises(AIAuthError):
        providers.make_image("다리", reference=_png(tmp_path / "ref.png"))
    assert len(fake.calls()) == 1


def test_takes_only_new_image_and_keeps_old_ones(fake_codex, tmp_path):
    """작업 폴더에 파일이 없어도 기본 자리에 이번에 새로 생긴 그림을 받는다. 호출 전부터 있던 그림은 고르지도 지우지도 않는다."""
    fake_codex(GEN)
    old = _generated(tmp_path) / "older-session" / "exec-old.png"
    old.parent.mkdir(parents=True)
    _png(old, color="red")
    os.utime(old, (4_000_000_000, 4_000_000_000))  # 미래 시각이라도 호출 전 목록에 있으면 고르지 않는다
    result = providers.make_image("탑")
    assert Image.open(io.BytesIO(result.data)).getpixel((540, 960))[2] > 100  # steelblue(파랑), 예전 빨강이 아님
    assert old.is_file()  # 예전 그림은 그대로
    assert sorted(p.name for p in _generated(tmp_path).iterdir()) == ["older-session"]  # 이번 세션 폴더는 지움


def test_json_saved_path_comes_first(fake_codex, tmp_path):
    """--json 이벤트에 saved_path가 있으면 그것을 받는다(같이 생긴 다른 그림보다 먼저). 둘 다 지운다."""
    body = (GEN + '; other="$g/zz-later.png"; cp $SOURCE "$other"; touch -d "2099-01-01" "$other"; '
            'convert_red="$g/exec-chosen.png"; cp ' + "{red}" + ' "$convert_red"; '
            'printf \'{"type":"item.completed","item":{"type":"image_generation","saved_path":"%s"}}\\n\' "$convert_red"')
    red = _png(tmp_path / "red.png", color="red")
    fake_codex(body.replace("{red}", str(red)))
    result = providers.make_image("탑")
    assert Image.open(io.BytesIO(result.data)).getpixel((540, 960))[0] > 200  # saved_path의 빨강
    assert list(_generated(tmp_path).iterdir()) == []


def test_saved_path_outside_generated_is_ignored(fake_codex, tmp_path):
    secret = _png(tmp_path / "someone-upload.png", color="red")
    fake_codex('printf \'{"item":{"saved_path":"%s"}}\\n\' ' + f'"{secret}"')
    with pytest.raises(AIError) as caught:
        providers.make_image("탑")
    assert "남기지 않았어요" in str(caught.value)
    assert secret.is_file()  # 기본 자리 밖 파일은 받지도 지우지도 않는다


@pytest.mark.parametrize("body, error, words", [
    (f'echo "{SECRET_OUTPUT}" ; echo "Error: not logged in. Please run codex login" >&2; exit 1', AIAuthError, "로그인"),
    (f'echo "{SECRET_OUTPUT}" ; echo "You have hit your usage limit." >&2; exit 1', AIQuotaError, "한도"),
    (f'echo "{SECRET_OUTPUT}" >&2; exit 3', AIError, "코드 3"),
    ("exit 0", AIError, "남기지 않았어요"),
    ("cp $SOURCE scene.png", AIError, "남기지 않았어요"),  # 작업 폴더의 파일은 받지 않는다(기본 자리만)
    ('g="$CODEX_HOME/generated_images/s"; mkdir -p "$g"; echo hello > "$g/exec.png"', AIError, "열 수 없어요"),
])
def test_codex_image_errors_are_plain(fake_codex, tmp_path, body, error, words):
    fake_codex(body)
    with pytest.raises(error) as caught:
        providers.make_image("탑")
    message = str(caught.value)
    assert words in message and SECRET_OUTPUT not in message and "원문" not in message
    gen = _generated(tmp_path)
    assert not gen.exists() or list(gen.iterdir()) == []  # 실패해도 이번에 생긴 파일은 지운다


def test_codex_auth_failure_marks_login_lost_and_blocks(fake_codex):
    fake_codex('echo "401 Unauthorized: please sign in again" >&2; exit 1')
    with pytest.raises(AIAuthError):
        providers.make_image("탑")
    with SessionLocal() as session:
        assert logins.is_lost(session, None, logins.CODEX)
    assert providers.image_off_reason() == providers.CODEX_LOGIN_LOST
    assert not providers.auto_fill()


def test_codex_image_timeout_kills_whole_group(fake_codex, monkeypatch, tmp_path):
    """시간이 넘으면 Codex가 띄운 자식까지 묶음 전체를 끝낸다."""
    marker = tmp_path / "child-alive"
    fake_codex(f'(sleep 3; touch "{marker}") & sleep 30')
    monkeypatch.setattr(get_settings(), "shortform_image_timeout_seconds", 1)
    started = time.monotonic()
    with pytest.raises(AIError) as caught:
        providers.make_image("탑")
    assert "1초 안에 끝나지 않았어요" in str(caught.value)
    assert time.monotonic() - started < 10
    time.sleep(3.5)
    assert not marker.exists()  # 자식도 죽었다


def test_auto_provider_picks_codex_only_when_set_up(fake_codex, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "shortform_image_provider", "auto")
    monkeypatch.setattr(settings, "ai_provider", "fake")
    fake_codex()
    assert providers.image_provider() == "none" and providers.image_off_reason() == providers.CODEX_NOT_SET
    monkeypatch.setattr(settings, "ai_provider", "codex")
    assert providers.image_provider() == "codex" and providers.image_off_reason() == ""
    assert providers.auto_fill() and providers.image_estimate_usd() == 0.0
    monkeypatch.setattr(settings, "codex_bin", "/nowhere/codex")
    assert providers.image_provider() == "none" and providers.image_off_reason() == providers.CODEX_MISSING
    monkeypatch.setattr(settings, "shortform_image_provider", "none")
    assert providers.image_off_reason() == providers.IMAGE_OFF
    monkeypatch.setattr(settings, "shortform_image_provider", "fake")
    assert not providers.auto_fill()  # 시험용·돈 드는 제공자는 대본의 gen_image 장면만


# ---------- 흐름: 승인 ② 뒤 자동 채우기, 기준 그림 ----------

def _set(shortform_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


def _status(shortform_id: int) -> str:
    with SessionLocal() as session:
        return session.get(models.Shortform, shortform_id).status


def _run(shortform_id: int, limit: int = 60) -> str:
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


def _script_review(client: TestClient, kinds: dict[int, str], shots: dict[int, tuple[str, str]] | None = None) -> dict:
    """대본 확인까지 가서 장면 종류를 바꾼다(적지 않은 장면은 글자 카드). shots를 주면 그 장면에 샷 계획(shot, setting)을 단다."""
    response = client.post("/api/shortforms", json={"seed": "육교"})
    assert response.status_code == 201, response.text
    sf = response.json()
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    sf = _get(client, sf["id"])
    scenes = [dict(scene) for scene in sf["scenes"]]
    for index, scene in enumerate(scenes, start=1):
        kind = kinds.get(index, models.SF_ASSET_CARD)
        scene["visual"] = {"kind": kind, "prompt": f"장면 {index} 지시문: 육교 항공 시점" if kind != "card" else ""}
        if shots and index in shots:
            scene["visual"]["shot"], scene["visual"]["setting"] = shots[index]
    _set(sf["id"], scenes=scenes)
    return _get(client, sf["id"])


def _live(sf: dict) -> dict[int, dict]:
    return {a["scene_no"]: a for a in sf["assets"] if a["status"] != models.SF_ASSET_REJECTED}


def _asset_path(asset_id: int) -> Path:
    with SessionLocal() as session:
        return Path(get_settings().upload_dir) / session.get(models.ShortformAsset, asset_id).path


def test_approval_fills_empty_scenes_with_codex_and_matches_style(client, fake_codex):
    fake = fake_codex()
    sf = _script_review(client, {1: models.SF_ASSET_UPLOAD_VIDEO, 2: models.SF_ASSET_UPLOAD, 3: models.SF_ASSET_GEN_IMAGE})
    count = len(sf["scenes"])
    assert count >= 4  # 4번부터는 글자 카드
    assert sf["script_blockers"] == [] and sf["cost_estimate_krw"] == 0
    sf = _act(client, sf, "approve-script")
    assert sf["status"] == models.SF_ASSETS_QUEUED
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    live = _live(sf)
    for n in (1, 2, 3):
        asset = live[n]
        assert asset["kind"] == models.SF_ASSET_GEN_IMAGE and asset["status"] == models.SF_ASSET_DONE
        assert asset["provider"] == "codex" and asset["ai_generated"] and asset["cost_usd"] == 0.0
        assert Image.open(_asset_path(asset["id"])).size == (1080, 1920)
    for n in range(4, count + 1):  # 글자 카드 장면도 카드 그대로 배경 그림을 그린다(이슈 #114)
        card = live[n]
        assert card["kind"] == models.SF_ASSET_CARD and card["status"] == models.SF_ASSET_DONE
        assert card["provider"] == "codex" and card["ai_generated"] and card["has_file"] and not card["error"]
    assert sf["missing_pictures"] == []

    calls = fake.calls()
    assert len(calls) == count  # 한 장씩(AI 그림 3 + 카드 배경)
    first_args, first_prompt = calls[0]
    assert "-i" not in first_args and "장면 1 지시문" in first_prompt
    reference = str(_asset_path(live[1]["id"]).resolve())
    for args, prompt in calls[1:]:
        assert args[args.index("-i") + 1] == reference and providers.REFERENCE_RULE in prompt  # 첫 장면 그림이 기준(색감만)

    with SessionLocal() as session:
        usage = session.scalars(select(models.AiUsage).where(models.AiUsage.ref_id == sf["id"])).all()
    images = [u for u in usage if u.unit == "image"]
    assert len(images) == count and all(u.provider == "codex" and u.cost_usd == 0.0 for u in images)

    # 설명란 AI 표시(설명란 코드는 그대로, gen_image 장면이 있으면 들어간다)
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf["id"])
        assert description.ai_notice_needed(row)
        assert description.AI_NOTICE in description.build(row)["youtube"]


def test_failed_scene_stays_failed_and_others_continue(client, fake_codex):
    fake_codex('if grep -q "장면 2" "$d/prompt"; then exit 3; fi; ' + GEN)
    sf = _script_review(client, {1: models.SF_ASSET_UPLOAD, 2: models.SF_ASSET_UPLOAD})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    live = _live(sf)
    assert live[1]["status"] == models.SF_ASSET_DONE
    assert live[2]["status"] == models.SF_ASSET_FAILED and "코드 3" in live[2]["error"]
    assert 2 in sf["missing_pictures"]


def test_provider_none_keeps_old_behaviour(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "shortform_image_provider", "none")
    sf = _script_review(client, {1: models.SF_ASSET_UPLOAD_VIDEO})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert 1 not in _live(sf) and sf["missing_pictures"] == [1]  # 올릴 차례로 남는다(AI 그림 없음)
    _act(client, sf, "images", expect=409)
    _act(client, sf, "scenes/1/redraw", expect=409)


# ---------- [AI 그림 모두 만들기]·[다시 그리기] ----------

def test_make_missing_and_redraw(client, fake_codex):
    fake = fake_codex()
    sf = _script_review(client, {1: models.SF_ASSET_UPLOAD, 2: models.SF_ASSET_UPLOAD, 3: models.SF_ASSET_UPLOAD})
    count = len(sf["scenes"])  # 4번부터는 글자 카드(배경 그림도 한 장씩, 이슈 #114)
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    first_ids = {n: a["id"] for n, a in _live(sf).items()}

    # 빼기 → 다시 그리기(다른 장면) 해도 뺀 장면은 채우지 않는다
    sf = _act(client, sf, "scenes/3/remove")
    sf = _act(client, sf, "scenes/2/redraw")
    assert sf["status"] == models.SF_ASSETS_QUEUED
    assert _live(sf)[2]["status"] == models.SF_ASSET_QUEUED
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    live = _live(sf)
    assert live[2]["id"] != first_ids[2] and live[2]["status"] == models.SF_ASSET_DONE
    assert 3 not in live and sf["missing_pictures"] == [3]
    assert len(fake.calls()) == count + 1
    old = next(a for a in sf["assets"] if a["id"] == first_ids[2])
    assert old["status"] == models.SF_ASSET_REJECTED and _asset_path(old["id"]).is_file()  # AI 그림 파일은 둔다

    # [AI 그림 모두 만들기]: 빠진 장면(3)만
    sf = _act(client, sf, "images")
    assert sf["status"] == models.SF_ASSETS_QUEUED
    assert [a["scene_no"] for a in sf["assets"] if a["status"] == models.SF_ASSET_QUEUED] == [3]
    _act(client, sf, "images", expect=409)  # 그림 대기 중에는 바꿀 수 없다
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert sf["missing_pictures"] == []
    _act(client, sf, "images", expect=409)  # 빈 장면 없음
    assert len(fake.calls()) == count + 2


def test_make_missing_never_drops_user_uploads(client, fake_codex):
    """[AI 그림 모두 만들기]는 사용자가 올린 영상 조각(길이를 모르는 것 포함)·그림을 버리지 않는다(PR #92 [메인] 검토)."""
    fake = fake_codex()
    sf = _script_review(client, {1: models.SF_ASSET_UPLOAD, 2: models.SF_ASSET_UPLOAD, 3: models.SF_ASSET_UPLOAD})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    calls = len(fake.calls())
    with SessionLocal() as session:  # 1: 길이 모르는 영상 조각(준비 안 됨), 2: 올린 그림, 3: 빈 장면
        row = session.get(models.Shortform, sf["id"])
        for asset in row.assets:
            if asset.scene_no in (1, 2, 3):
                asset.status = models.SF_ASSET_REJECTED
        row.assets.append(models.ShortformAsset(scene_no=1, kind=models.SF_ASSET_UPLOAD_VIDEO, status=models.SF_ASSET_DONE,
                                                provider="upload", path="", seconds=0.0))
        row.assets.append(models.ShortformAsset(scene_no=2, kind=models.SF_ASSET_UPLOAD, status=models.SF_ASSET_DONE,
                                                provider="upload", path="x.jpg"))
        session.commit()
    sf = _get(client, sf["id"])
    assert 1 in sf["missing_pictures"] and 3 in sf["missing_pictures"]
    upload_ids = {_live(sf)[1]["id"], _live(sf)[2]["id"]}
    sf = _act(client, sf, "images")
    assert [a["scene_no"] for a in sf["assets"] if a["status"] == models.SF_ASSET_QUEUED] == [3]
    assert {_live(sf)[1]["id"], _live(sf)[2]["id"]} == upload_ids  # 올린 것은 그대로 살아 있다
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    assert len(fake.calls()) == calls + 1
    sf = _get(client, sf["id"])
    _act(client, sf, "images", expect=409)  # 남은 빈 칸은 올린 영상 조각뿐: AI로 채우지 않는다


def test_redraw_from_final_review_only_releases_final_approval(client, fake_codex, monkeypatch):
    fake_codex()
    sf = _script_review(client, {1: models.SF_ASSET_UPLOAD})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    _set(sf["id"], status=models.SF_FINAL_REVIEW, video_path=f"shortforms/{sf['id']}/video-old.mp4", video_seconds=12.0, final_approved_at=_now())
    sf = _get(client, sf["id"])
    sf = _act(client, sf, "scenes/1/redraw")
    # 만든 영상은 새 영상이 나올 때까지 예전 영상으로 남는다(#145)
    assert sf["status"] == models.SF_ASSETS_QUEUED and sf["has_video"] and sf["old_video"] and sf["video_seconds"] == 12.0
    assert sf["topic_approved_at"] and sf["script_approved_at"] and not sf["final_approved_at"]

    # 완성된 편은 409
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    _set(sf["id"], status=models.SF_APPROVED)
    sf = _get(client, sf["id"])
    _act(client, sf, "scenes/1/redraw", expect=409)
    _act(client, sf, "images", expect=409)


def test_redraw_others_forbidden_and_stale(client, fake_codex):
    fake_codex()
    sf = _script_review(client, {1: models.SF_ASSET_UPLOAD})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    stale = dict(sf, updated_at="2000-01-01T00:00:00")
    _act(client, stale, "scenes/1/redraw", expect=409)
    _act(client, sf, "scenes/99/redraw", expect=404)
    with SessionLocal() as session:
        other = session.scalar(select(models.User).where(models.User.username == "sfcodexother"))
        if other is None:
            other = models.User(username="sfcodexother", display_name="다른 사람", password_hash="")
            session.add(other)
            session.commit()
        other_id = other.id
    _set(sf["id"], owner_id=other_id)
    _act(client, sf, "scenes/1/redraw", expect=403)
    _act(client, sf, "images", expect=403)


def test_wanted_images_and_estimate(client, fake_codex, monkeypatch):
    fake_codex()
    sf = _script_review(client, {1: models.SF_ASSET_UPLOAD_VIDEO, 2: models.SF_ASSET_GEN_IMAGE})
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf["id"])
        cards = list(range(3, len(row.scenes) + 1))  # 3번부터 글자 카드: 배경 그림을 그린다(이슈 #114)
        assert jobs.wanted_gen_images(row) == [1, 2] + cards
        monkeypatch.setattr(get_settings(), "shortform_image_provider", "fake")
        assert jobs.wanted_gen_images(row) == [2] + cards  # 돈 드는·시험용 제공자는 gen_image·글자 카드 장면만
        monkeypatch.setattr(get_settings(), "shortform_image_provider", "none")
        assert jobs.wanted_gen_images(row) == [2]  # 그림 제공자가 꺼지면 카드는 검은 바탕 그대로(gen_image는 막힘 까닭)


def test_image_prompt_puts_scene_shot_first(client, fake_codex):
    """장면별 샷 계획(이슈 #105): 워커가 장면의 shot·setting을 그림 지시문 맨 앞에 넣고, 예전 대본(샷 없음)은 그대로."""
    fake = fake_codex()
    sf = _script_review(client, {1: models.SF_ASSET_GEN_IMAGE, 2: models.SF_ASSET_GEN_IMAGE},
                        shots={1: ("aerial", "a pedestrian overpass over a busy eight-lane road")})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    first, second = [prompt for _, prompt in fake.calls()][:2]  # 3번부터는 글자 카드 배경(이슈 #114)
    lines = first.splitlines()
    assert lines[0].startswith("Shot: " + writer.SHOT_PHRASES["aerial"])
    assert "Setting: a pedestrian overpass over a busy eight-lane road" in lines[0]
    assert lines[1].startswith("Use your built-in image generation tool")
    assert "Shot:" not in second and "Setting:" not in second  # 샷 계획이 없는 장면은 예전 지시문 그대로
    assert providers.REFERENCE_RULE in second  # 둘째 장면은 첫 그림을 색감 기준으로


# ---------- 그림 카드(이슈 #114) ----------

def _card_meta(shortform_id: int, asset_id: int) -> str:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        return jobs.card_background(row, session.get(models.ShortformAsset, asset_id))


def test_card_background_failure_falls_back_to_plain_card(client, fake_codex):
    """카드 배경 그림이 실패하면 검은 바탕 카드로 done(영상 만들기를 막지 않는다), 까닭은 남긴다. 다른 장면은 이어 그린다."""
    fake_codex('if grep -q "오래됐고" "$d/prompt"; then exit 3; fi; ' + GEN)  # 4번 카드 장면 글
    sf = _script_review(client, {1: models.SF_ASSET_GEN_IMAGE})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    live = _live(sf)
    failed = live[4]
    assert failed["kind"] == models.SF_ASSET_CARD and failed["status"] == models.SF_ASSET_DONE
    assert failed["has_file"] and "코드 3" in failed["error"] and not failed["ai_generated"]
    assert _card_meta(sf["id"], failed["id"]) == ""  # 배경 없음: 검은 바탕 카드
    drawn = live[5]
    assert drawn["status"] == models.SF_ASSET_DONE and drawn["ai_generated"] and not drawn["error"]
    assert _card_meta(sf["id"], drawn["id"])
    assert sf["missing_pictures"] == []


def test_card_text_edit_keeps_background_and_redraw_keeps_card(client, fake_codex):
    """카드 문구만 고치면 배경 그림을 이어 쓰고(새 그림 0장), 카드 장면 [다시 그리기]는 카드 문구 그대로 배경만 새로."""
    fake = fake_codex()
    sf = _script_review(client, {1: models.SF_ASSET_GEN_IMAGE})
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    first = _live(sf)[2]
    background = _card_meta(sf["id"], first["id"])
    assert background and (Path(get_settings().upload_dir) / background).is_file()
    calls = len(fake.calls())

    sf = _act(client, sf, "scenes/2/card", main="1973년", sub="육교가 처음 생긴 해")
    edited = _live(sf)[2]
    assert edited["id"] != first["id"] and edited["status"] == models.SF_ASSET_DONE and edited["ai_generated"]
    assert _card_meta(sf["id"], edited["id"]) == background and len(fake.calls()) == calls
    assert (Path(get_settings().upload_dir) / background).is_file()
    with Image.open(_asset_path(edited["id"])) as card:
        assert card.size == (1080, 1920)

    sf = _act(client, sf, "scenes/2/redraw")
    queued = _live(sf)[2]
    assert queued["kind"] == models.SF_ASSET_CARD and queued["status"] == models.SF_ASSET_QUEUED
    assert queued["prompt"] == "1973년\n육교가 처음 생긴 해"  # 카드 문구는 이어 쓴다
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    redrawn = _live(sf)[2]
    assert redrawn["status"] == models.SF_ASSET_DONE and len(fake.calls()) == calls + 1
    assert _card_meta(sf["id"], redrawn["id"]) not in ("", background)
    visual = next(v for v in sf["visuals"] if v["n"] == 2)
    assert visual["card"] == {"main": "1973년", "sub": "육교가 처음 생긴 해"}
    assert (Path(get_settings().upload_dir) / background).is_file()  # 예전 AI 배경 그림 파일은 둔다(돈 든 결과)
