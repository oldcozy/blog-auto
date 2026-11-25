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
    # 상태 충돌: 앱은 선정, history는 미당첨(신청함 → 결과만 따라간다)
    add("6003", "selected", "셔츠", "2026-11-13", options="L")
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


def test_dedupe_real_titles_status_follow_and_manual_pair(client, capsys, tmp_path):
    """2026-11-20 seul 실제 모양: 앱 카드는 '브랜드 + 상품명', 응모 내역은 무신사 상품명(영어·모델 번호·[+4cm])."""
    pairs = [  # (앱 키, 앱 상태, 앱 제목, history 상태, history 제목)
        ("49830", "not_selected", "기호 레이븐 윈터 폴더블 버클 부츠 브라운", "not_selected", "레이븐 윈터 폴더블 버클 부츠 브라운"),
        ("49696", "not_selected", "더콜디스트모먼트 스트라이프 니트 후드 집업 네이비블랙", "not_selected",
         "TCM stripe knit hooded zip-up (navy/black)"),
        ("49878", "not_selected", "비에스큐티바이클래시 더스티 스웨이드 더비 슈즈 카멜", "not_selected",
         "[+4.5cm] 더스티 스웨이드 더비 슈즈 카멜 GO127"),
        ("49890", "not_selected", "닥터엘시아 피디알엔 리쥬 2000 크림 2개 세트", "not_selected", "PDRN 리쥬 2000 크림 20g 2개 SET"),
        ("49819", "applied", "투쿨포스쿨 아트클래스 스머징 트임 라이너", "not_selected", "아트클래스 스머징 트임 라이너"),
    ]
    for n, (key, app_status, app_title, hist_status, hist_title) in enumerate(pairs):
        add(key, app_status, app_title, "2026-11-16", options="M/95, 없으면 L/100")
        add(f"history-7{n}", hist_status, hist_title, "2026-11-16", options="FREE")
    # 색만 다른 카드(차콜/아이보리)는 색으로 가른다
    add("49677", "not_selected", "로브로브 무디 투웨이 니트 아이보리", "2026-11-16")
    add("49678", "not_selected", "로브로브 무디 투웨이 니트 차콜", "2026-11-16")
    add("history-80", "not_selected", "[채정안PICK] 무디 투웨이 니트_IVORY", "2026-11-16")
    # 신청 진행 중에 멈춘 카드(신청일 없음): 날짜와 상관없이 후보, 비슷한 다른 카드보다 우먼이 맞다
    add("50155", "applied", "무신사 스탠다드 스포츠 알파테크 자켓 2컬러 체험단 5명 모집", "2026-11-19")
    with SessionLocal() as session:
        session.add(models.Trial(owner_id=_me(), source="musinsa", source_key="50156", status="applying",
                                 title="무신사 스탠다드 스포츠 알파테크 자켓 우먼 2컬러 체험단 5명 모집",
                                 url="https://www.musinsa.com/preuser/events/50156"))
        session.commit()
    add("history-81", "applied", "알파테크 자켓 우먼 (2color)", "2026-11-19")
    # 다른 날, 다른 상품, 자동으로는 못 찾는 영어 이름(사람이 --pair로)
    add("history-82", "not_selected", "레이븐 윈터 폴더블 버클 부츠 브라운", "2026-11-17")
    add("history-83", "applied", "6중날 무선 보풀제거기", "2026-11-16")
    versailles = add("49802", "not_selected", "하이버넷 베르사유 브이넥 니트 그레이", "2026-11-16")
    add("history-84", "not_selected", "Versailles V-neck knit - GRAY", "2026-11-16")

    assert dedupe.main(["--username", ME, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "합칠 쌍 7개" in out, out
    assert "history-84" in out and "참고" in out  # 자동 쌍은 아니지만 후보로 보여 준다
    hist84 = next(int(line.split("history #")[1].split("(")[0]) for line in out.splitlines()
                  if "참고" in line and "history-84" in line)
    # --pair: 형식 오류, 날짜 다름은 거절
    assert dedupe.main(["--username", ME, "--dry-run", "--pair", "x"]) == 1
    capsys.readouterr()
    assert dedupe.main(["--username", ME, "--apply", "--expect", "8", "--backup-dir", str(tmp_path),
                        "--pair", f"{hist84}:{versailles}"]) == 0
    assert "8쌍을 합쳤어요" in capsys.readouterr().out
    with SessionLocal() as session:
        left = set(session.scalars(select(models.Trial.source_key).where(models.Trial.source_key.like("history-%"))))
        status = dict(session.execute(select(models.Trial.source_key, models.Trial.status)).all())
        woman = session.scalar(select(models.Trial).where(models.Trial.source_key == "50156"))
    assert left == {"history-82", "history-83"}
    assert status["49819"] == "not_selected"  # 신청함 → 응모 내역 결과
    assert status["49677"] == "not_selected" and status["49678"] == "not_selected" and status["50155"] == "applied"
    assert woman.status == "applied" and woman.applied_at is not None  # 신청 진행 중 → 신청함, 신청일도 채움


def test_dedupe_manual_only_applies_only_pairs(client, capsys, tmp_path):
    """--manual-only: 자동 쌍(제목 닮음)은 찾지 않고 --pair만 합친다(11-25 seul: 자동 쌍이 다른 코트를 같이 잡음)."""
    add("7001", "not_selected", "[브랜드] 울 코트 블랙", "2026-11-16")
    add("history-7101", "not_selected", "울 코트 블랙", "2026-11-16")  # 자동이면 쌍이 되는 것
    manual_app = add("7002", "not_selected", "하이버넷 베르사유 브이넥 니트 그레이", "2026-11-16")
    add("history-7102", "not_selected", "Versailles V-neck knit - GRAY", "2026-11-16")
    with SessionLocal() as session:
        hist = session.scalar(select(models.Trial.id).where(models.Trial.source_key == "history-7102"))
    assert dedupe.main(["--username", ME, "--dry-run"]) == 0
    assert "합칠 쌍 1개" in capsys.readouterr().out  # 자동 쌍만
    # --pair 없이 --manual-only는 거절
    assert dedupe.main(["--username", ME, "--dry-run", "--manual-only"]) == 1
    capsys.readouterr()
    assert dedupe.main(["--username", ME, "--dry-run", "--manual-only", "--pair", f"{hist}:{manual_app}"]) == 0
    out = capsys.readouterr().out
    assert "합칠 쌍 1개" in out and "history-7102" in out and "history-7101" not in out
    assert dedupe.main(["--username", ME, "--apply", "--expect", "1", "--backup-dir", str(tmp_path), "--manual-only",
                        "--pair", f"{hist}:{manual_app}"]) == 0
    with SessionLocal() as session:
        left = set(session.scalars(select(models.Trial.source_key).where(models.Trial.source_key.like("history-%"))))
    assert left == {"history-7101"}


def test_norm_title_and_score():
    assert dedupe.norm_title("TCM stripe knit hooded zip-up (navy/black)") == "tcm스트라이프니트후드집업네이비블랙"
    assert dedupe.norm_title("[+4.5cm] 멜로우 숏 어그부츠 카멜 GO126") == "멜로우숏어그부츠카멜"
    assert dedupe.score("니트 1", "[브랜드1] 니트 15 (블랙)") == 0  # 숫자가 다르면 다른 상품
    assert dedupe.score("핀카 메리제인 베이지", "기호 핀카 메리제인 베이지") == 1
