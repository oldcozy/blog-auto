"""연결기가 고르기·결과 확인·로그인 확인 도중 꺼졌다가 다시 켜지면, 남겨 둔 맡은 표시로 그 작업을 실패로 닫는다.

닫지 않으면 서버의 시간 초과(고르기 70분·확인 50분)까지 화면이 '진행 중'으로 남고 체험단 줄이 막힌다.
"""

import json
from types import SimpleNamespace

import pytest

from tests.test_trial_after import AUTH, add_trial, client, no_daily_pick, online  # noqa: F401  (픽스처 재사용)
from tests.test_trial_agent_bridge import ClientApi, aside_out, bridge, fake_aside, no_real_pid_file  # noqa: F401


def _claims(folder):
    return sorted(p.name for p in folder.glob("read-*.json"))


def _killed(monkeypatch):
    """Aside 실행 도중 연결기가 꺼진 것처럼(Ctrl+C·프로세스 종료)."""
    return fake_aside(monkeypatch, [KeyboardInterrupt()])


def _pick(client):
    return client.get("/api/trials/picks/current").json()["pick"]


def _check(client):
    return client.get("/api/trials/checks/current").json()["check"]


def test_pick_killed_midway_is_closed_on_restart(client, tmp_path, monkeypatch):
    online(client)
    assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201
    api = ClientApi(client)
    _killed(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        bridge.serve_pick(api, "aside.exe", None, tmp_path)
    pick = _pick(client)
    assert pick["status"] == "running"  # 꺼진 연결기는 아무것도 알리지 못했다
    assert _claims(tmp_path) == [f"read-pick-{pick['id']}.json"]

    bridge.recover_reads(api, tmp_path)
    pick = _pick(client)
    assert pick["status"] == "failed" and bridge.READ_RESTARTED in pick["message"]
    assert _claims(tmp_path) == []
    # 줄이 풀려 바로 다시 고를 수 있다
    assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201


def test_check_killed_midway_is_closed_on_restart(client, tmp_path, monkeypatch):
    add_trial(7)
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    api = ClientApi(client)
    _killed(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        bridge.serve_check(api, "aside.exe", tmp_path)
    assert _check(client)["status"] == "running"
    assert _claims(tmp_path) == [f"read-check-{check_id}.json"]

    bridge.recover_reads(api, tmp_path)
    check = _check(client)
    assert check["status"] == "failed" and bridge.READ_RESTARTED in check["message"]
    assert _claims(tmp_path) == []
    assert client.post("/api/trials/checks").status_code == 201


def test_login_check_killed_midway_is_closed_without_changing_login(client, tmp_path, monkeypatch):
    online(client)
    assert client.post("/api/trials/checks/login").status_code == 201
    api = ClientApi(client)
    _killed(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        bridge.serve_check(api, "aside.exe", tmp_path)
    assert client.get("/api/trials/checks/login").json()["check"]["status"] == "running"
    assert len(_claims(tmp_path)) == 1

    bridge.recover_reads(api, tmp_path)
    check = client.get("/api/trials/checks/login").json()["check"]
    assert check["status"] == "failed" and bridge.READ_RESTARTED in check["message"]
    from app import logins, models
    from app.db import SessionLocal
    with SessionLocal() as session:
        owner = session.get(models.TrialCheck, check["id"]).owner_id
        assert not logins.is_lost(session, owner, logins.MUSINSA)  # 로그인 풀림으로 보지 않는다


def test_finished_or_handled_jobs_leave_no_claim(client, tmp_path, monkeypatch):
    add_trial(7)
    online(client)
    client.post("/api/trials/checks")
    api = ClientApi(client)
    fake_aside(monkeypatch, [aside_out({"status": "ok", "items": [], "note": "1쪽"})])
    assert bridge.serve_check(api, "aside.exe", tmp_path) is True
    assert _check(client)["status"] in ("done", "failed") and _claims(tmp_path) == []
    # Aside 실행 오류는 그 자리에서 실패로 알리고 표시를 지운다
    assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201
    fake_aside(monkeypatch, [OSError("aside 없음")])
    assert bridge.serve_pick(api, "aside.exe", None, tmp_path) is True
    assert _pick(client)["status"] == "failed" and bridge.READ_RESTARTED not in _pick(client)["message"]
    assert _claims(tmp_path) == []


def test_recover_reads_leaves_finished_jobs_alone_and_cleans_bad_files(client, tmp_path, monkeypatch):
    add_trial(7)
    online(client)
    check_id = client.post("/api/trials/checks").json()["id"]
    claimed = client.post("/api/trials/agent/checks/claim", headers=AUTH).json()
    owner = {"claim_token": claimed["claim_token"]}
    assert client.post(f"/api/trials/agent/checks/{check_id}/fail", headers=AUTH,
                       json={**owner, "message": "먼저 난 오류"}).status_code == 200
    bridge.save_read_claim(tmp_path, "check", check_id, claimed["claim_token"])  # 지우지 못하고 남은 표시
    bridge.save_read_claim(tmp_path, "pick", 999999, "x" * 64)  # 없는 작업
    bridge.save_read_claim(tmp_path, "check", check_id + 1000, "y" * 64)
    (tmp_path / "read-pick-12.json").write_text("{깨진", encoding="utf-8")
    (tmp_path / "read-other-1.json").write_text("{}", encoding="utf-8")  # 모르는 이름은 건드리지 않는다
    job_file = tmp_path / ("a" * 32 + ".json")  # 신청 작업 파일은 recover_orphans 몫
    job_file.write_text(json.dumps({"claim_token": "z" * 64}), encoding="utf-8")

    bridge.recover_reads(ClientApi(client), tmp_path)
    check = _check(client)
    assert check["status"] == "failed" and "먼저 난 오류" in check["message"]  # 이미 끝난 작업의 문구를 바꾸지 않는다
    assert _claims(tmp_path) == ["read-other-1.json"] and job_file.exists()


def test_recover_reads_keeps_claim_while_app_is_unreachable(tmp_path, monkeypatch):
    bridge.save_read_claim(tmp_path, "pick", 3, "x" * 64)
    monkeypatch.setattr(bridge.time, "sleep", lambda _: None)

    def down(path, data=None):
        raise bridge.aside_common.TransientApiError("API 연결 오류")
    with pytest.raises(bridge.aside_common.TransientApiError):
        bridge.recover_reads(SimpleNamespace(post=down, token=""), tmp_path)
    assert _claims(tmp_path) == ["read-pick-3.json"]  # 연결이 돌아오면 다시 알린다


def test_claim_write_failure_does_not_stop_the_job(client, tmp_path, monkeypatch):
    add_trial(7)
    online(client)
    client.post("/api/trials/checks")
    fake_aside(monkeypatch, [aside_out({"status": "ok", "items": [], "note": "1쪽"})])
    missing = tmp_path / "없는 폴더"
    assert bridge.serve_check(ClientApi(client), "aside.exe", missing) is True
    assert _check(client)["status"] in ("done", "failed")


def test_serve_closes_leftover_reads_on_start(client, tmp_path, monkeypatch):
    online(client)
    assert client.post("/api/trials/picks", json={"prompt": "니트"}).status_code == 201
    api = ClientApi(client)
    _killed(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        bridge.serve_pick(api, "aside.exe", None, tmp_path)
    executable = tmp_path / "aside.exe"
    executable.write_text("", encoding="utf-8")
    calls = fake_aside(monkeypatch, [])
    monkeypatch.setattr(bridge.time, "sleep", lambda _: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        bridge.serve(api, SimpleNamespace(lane="trials", aside=str(executable), pick_timeout=""), tmp_path)
    assert calls == []  # 다시 실행하지 않는다
    pick = _pick(client)
    assert pick["status"] == "failed" and bridge.READ_RESTARTED in pick["message"]
    assert _claims(tmp_path) == []


# ---------------------------------------------------------------- 자동 결과 확인이 이렇게 닫혔을 때

def _daily_checks():
    from sqlalchemy import select

    from app import models
    from app.db import SessionLocal
    with SessionLocal() as session:
        rows = session.scalars(select(models.TrialCheck).where(models.TrialCheck.trigger == "daily")
                               .order_by(models.TrialCheck.id)).all()
        return [(row.id, row.status) for row in rows]


def test_daily_check_closed_by_restart_is_made_again_once(client, tmp_path, monkeypatch):
    add_trial(7)  # 발표일 모름: 자동 확인 대상
    online(client)
    api = ClientApi(client)
    _killed(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        bridge.serve_check(api, "aside.exe", tmp_path)  # claim 때 자동 확인이 만들어져 바로 맡는다
    assert [status for _, status in _daily_checks()] == ["running"]
    bridge.recover_reads(api, tmp_path)
    assert [status for _, status in _daily_checks()] == ["failed"]
    assert client.get("/api/trials/checks/current").json()["next_daily_at"] is not None

    # 다음 claim에서 24시간을 기다리지 않고 한 번 다시 만든다
    _killed(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        bridge.serve_check(api, "aside.exe", tmp_path)
    assert [status for _, status in _daily_checks()] == ["failed", "running"]
    # 다시 만든 것도 같은 이유로 닫히면 그날은 더 만들지 않는다(연결기가 계속 죽는 동안 되풀이하지 않게)
    bridge.recover_reads(api, tmp_path)
    fake_aside(monkeypatch, [])
    assert bridge.serve_check(api, "aside.exe", tmp_path) is False
    assert [status for _, status in _daily_checks()] == ["failed", "failed"]


def test_other_failures_and_manual_checks_still_wait_a_day(client, tmp_path, monkeypatch):
    add_trial(7)
    online(client)
    api = ClientApi(client)
    # 자동 확인이 다른 이유(Aside 실행 실패)로 실패하면 예전처럼 24시간 뒤
    fake_aside(monkeypatch, [OSError("aside 없음")])
    assert bridge.serve_check(api, "aside.exe", tmp_path) is True
    assert [status for _, status in _daily_checks()] == ["failed"]
    assert bridge.serve_check(api, "aside.exe", tmp_path) is False
    # 수동 확인이 연결기가 다시 켜져 닫혀도 자동 확인을 대신 만들지 않는다(사용자가 다시 누른다)
    assert client.post("/api/trials/checks").status_code == 201
    _killed(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        bridge.serve_check(api, "aside.exe", tmp_path)
    bridge.recover_reads(api, tmp_path)
    assert _check(client)["status"] == "failed" and bridge.READ_RESTARTED in _check(client)["message"]
    fake_aside(monkeypatch, [])
    assert bridge.serve_check(api, "aside.exe", tmp_path) is False
    assert len(_daily_checks()) == 1
