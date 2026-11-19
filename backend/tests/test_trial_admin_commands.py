"""체험단 관리 명령(서버 Claude가 밤사이 검증에 쓴다): 결과 확인 시작, 중복 정리. 실제 Aside·무신사에 접근하지 않는다."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app import logins, models, users
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.main import app
from app.trials import checks, dedupe
from app.trials.schemas import parse_announce

TOKEN = "t" * 40
AUTH = {"Authorization": "Bearer " + TOKEN}
TABLES = (models.TrialCheck, models.TrialExecution, models.TrialAgentConnection, models.Trial, models.TrialPick,
          models.TrialSettings, models.ServiceLogin)
ME = users.LOCAL_USERNAME


def _wipe():
    with SessionLocal() as session:
        session.execute(delete(models.ProductReview).where(models.ProductReview.product_name == "dedupe-test"))
        for model in TABLES:
            session.execute(delete(model))
        session.commit()


@pytest.fixture(autouse=True)
def no_daily(monkeypatch):
    from app.trials import daily
    monkeypatch.setattr(daily, "ensure_daily_pick", lambda session: 0)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "trial_agent_token", TOKEN)
    init_db()
    _wipe()
    with TestClient(app) as client:
        yield client
    _wipe()


def _me() -> int:
    with SessionLocal() as session:
        return users.local_user(session).id


def online(client):
    assert client.post("/api/trials/agent/heartbeat", headers=AUTH, json={"protocol_version": 2}).status_code == 200


def add(key, status, title, day, options="", **values):
    with SessionLocal() as session:
        trial = models.Trial(owner_id=_me(), source="musinsa", source_key=key, title=title, status=status,
                             url=values.pop("url", f"https://www.musinsa.com/preuser/events/{key}"), options=options,
                             applied_at=parse_announce(day), **values)
        session.add(trial)
        session.commit()
        return trial.id


# ---------------------------------------------------------------- 결과 확인 시작

def test_check_start_command_creates_job_and_refuses_with_reason(client, capsys):
    add("100", "applied", "울 니트", "2026-11-18")
    # 실행기가 꺼져 있으면 화면과 같은 이유로 거절
    assert checks.main(["start", "--username", ME, "--mode", "full"]) == 1
    assert "PC 실행기" in capsys.readouterr().err
    online(client)
    assert checks.main(["start", "--username", ME, "--mode", "full"]) == 0
    out = capsys.readouterr().out
    check_id = int(out.strip().splitlines()[-1])
    with SessionLocal() as session:
        check = session.get(models.TrialCheck, check_id)
        assert check.status == "queued" and check.trigger == "manual" and check.result["mode"] == "full"
        assert check.owner_id == _me()
    # 이미 진행 중이면 거절
    assert checks.main(["start", "--username", ME, "--mode", "incremental"]) == 1
    assert "이미 결과를 확인하는 중" in capsys.readouterr().err
    client.post(f"/api/trials/checks/{check_id}/cancel")
    # 없는 계정
    assert checks.main(["start", "--username", "nobody-here", "--mode", "full"]) == 1
    assert "계정이 없어요" in capsys.readouterr().err
    # 무신사 로그인이 풀렸으면 거절
    with SessionLocal() as session:
        logins.report(session, _me(), logins.MUSINSA, False, "로그인 화면")
        session.commit()
        assert logins.is_lost(session, _me(), logins.MUSINSA)
    assert checks.main(["start", "--username", ME, "--mode", "full"]) == 1
    assert "로그인" in capsys.readouterr().err
    with SessionLocal() as session:
        session.execute(delete(models.ServiceLogin))
        users.local_user(session).aside_profile = None
        session.commit()
    try:
        assert checks.main(["start", "--username", ME, "--mode", "full"]) == 1
        assert "Aside 프로필" in capsys.readouterr().err
    finally:
        from tests.conftest import TEST_ASIDE_PROFILE
        with SessionLocal() as session:
            users.local_user(session).aside_profile = TEST_ASIDE_PROFILE
            session.commit()


# ---------------------------------------------------------------- 중복 정리

def seed_duplicates(count=26):
    """seul과 비슷하게: 앱으로 신청해 미당첨이 된 카드와 full 결과 확인이 다시 만든 history- 카드 쌍 count개,
    그리고 건너뛸 것(애매·상태 충돌)과 짝이 없는 history 카드."""
    for i in range(count):
        day = f"2026-11-{10 + i % 7:02d}"
        app_id = add(str(5000 + i), "not_selected", f"[브랜드{i}] 니트 {i} (블랙)", day, options="M")
        add(f"history-{900000 + i}", "not_selected", f"니트 {i}", day, options="m",
            announce_at=parse_announce("2026-11-20"), result_note="미당첨", url=f"https://www.musinsa.com/preuser/history/{900000 + i}")
        if i == 0:
            with SessionLocal() as session:
                session.add(models.ProductReview(owner_id=_me(), platform="coupang", product_name="dedupe-test", trial_id=session.scalar(select(models.Trial.id).where(
                    models.Trial.source_key == "history-900000"))))
                session.commit()
            first_app = app_id
    # 애매: 같은 날 같은 제목 앱 카드가 둘
    add("6001", "not_selected", "비니", "2026-11-12", options="")
    add("6002", "not_selected", "비니", "2026-11-12", options="")
    add("history-2026-11-12-abc", "not_selected", "비니", "2026-11-12")
    # 상태 충돌: 앱은 신청함, history는 미당첨
    add("6003", "applied", "셔츠", "2026-11-13", options="L")
    add("history-910000", "not_selected", "셔츠", "2026-11-13", options="L")
    # 짝 없는 앱 밖 신청
    add("history-920000", "applied", "코트", "2026-11-14")
    return first_app


def _count():
    with SessionLocal() as session:
        return session.scalar(select(func.count()).select_from(models.Trial).where(models.Trial.owner_id == _me()))


def test_dedupe_dry_run_apply_backup_and_idempotent(client, capsys, tmp_path):
    first_app = seed_duplicates(26)
    before = _count()
    assert dedupe.main(["--username", ME, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "합칠 쌍 26개 · 건너뜀 2개" in out
    assert out.count("쌍: ") == 26 and "애매" in out and "상태 충돌" in out
    assert _count() == before  # dry-run은 바꾸지 않는다
    # --expect 없으면 거절, 다르면 아무것도 하지 않고 1
    assert dedupe.main(["--username", ME, "--apply"]) == 1
    assert dedupe.main(["--username", ME, "--apply", "--expect", "25", "--backup-dir", str(tmp_path)]) == 1
    assert _count() == before and not list(tmp_path.iterdir())
    capsys.readouterr()
    assert dedupe.main(["--username", ME, "--apply", "--expect", "26", "--backup-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "26쌍을 합쳤어요" in out
    assert _count() == before - 26
    files = list(tmp_path.iterdir())
    assert len(files) == 1 and str(files[0]) in out
    record = json.loads(files[0].read_text(encoding="utf-8"))
    assert len(record["pairs"]) == 26
    assert all(p["deleted"]["source_key"].startswith("history-9") for p in record["pairs"])
    with SessionLocal() as session:
        kept = session.get(models.Trial, first_app)
        assert kept.source_key == "5000" and kept.announce_at is not None and kept.result_note == "미당첨"
        assert "preuser/history/900000" in kept.note
        # history 카드를 가리키던 상품 후기는 남긴 카드로 옮긴다
        assert session.scalar(select(models.ProductReview.trial_id).where(
            models.ProductReview.product_name == "dedupe-test")) == first_app
        left = set(session.scalars(select(models.Trial.source_key).where(models.Trial.source_key.like("history-%"))))
    assert left == {"history-2026-11-12-abc", "history-910000", "history-920000"}
    # 다시 돌려도 변화 없음
    assert dedupe.main(["--username", ME, "--dry-run"]) == 0
    assert "합칠 쌍 0개" in capsys.readouterr().out
    assert dedupe.main(["--username", ME, "--apply", "--expect", "0", "--backup-dir", str(tmp_path)]) == 0
    assert _count() == before - 26 and len(list(tmp_path.iterdir())) == 1


def test_dedupe_unknown_user(capsys):
    init_db()
    assert dedupe.main(["--username", "nobody-here", "--dry-run"]) == 1
