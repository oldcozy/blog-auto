"""결과 확인 sync(차이만 맞추기): 개수가 다를 때 다른 탭만 차이만큼 읽는다(2026-11-26 사용자 요청).

docs/tasks/trials-flow.md '결과 확인', docs/tasks/trials-agent.md."""

import json
from datetime import datetime, timezone

from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.trials import checks
from tests.test_trial_after import (  # noqa: F401  (픽스처 재사용)
    AUTH, add_trial, claim_check, client, no_daily_pick, online, trial_row,
)
from tests.test_trial_agent_bridge import ClientApi, aside_out, bridge, fake_aside

D18 = datetime(2026, 11, 18, 3, tzinfo=timezone.utc)  # 한국 11-18 12:00
D17 = datetime(2026, 11, 17, 3, tzinfo=timezone.utc)


def _start(client, mode="sync"):
    response = client.post("/api/trials/checks", json={"mode": mode})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _submit(client, check_id, owner, **body):
    response = client.post(f"/api/trials/agent/checks/{check_id}/result", headers=AUTH, json={**owner, **body})
    assert response.status_code == 200, response.text
    return response.json()["check"]


def test_sync_claim_sends_tab_counts_and_numbers(client):
    """claim 때 탭별 앱 개수와 탭별 신청 번호를 새로 계산해 넘긴다. 번호 없는 카드는 trial_id·신청일·상품명 줄로.
    예전 연결기가 full처럼 읽을 수 있게 trials·known도 full처럼 넘긴다."""
    applied = add_trial(70001, applied_at=D18, history_id="216000003")
    add_trial(70002, status="not_selected", applied_at=D17, history_id="216000002")
    add_trial(70003, status="selected", applied_at=D17, history_id="216000001")
    loose = add_trial(70004, applied_at=D17, title="번호 모르는 카드")
    online(client)
    _start(client)
    check, _, _ = claim_check(client)
    assert check["mode"] == "sync"
    assert check["app_counts"] == {"신청": 2, "당첨": 1, "종료": 1, "전체": 4}
    assert check["app_history"] == {"신청": ["216000003"], "당첨": ["216000001"], "종료": ["216000002"]}
    assert check["unlinked"] == [{"trial_id": loose, "tab": "신청", "title": "번호 모르는 카드", "applied_date": "2026-11-17"}]
    assert {t["id"] for t in check["trials"]} == {applied, loose} and len(check["known"]) == 2


def test_sync_prompt_opens_only_bigger_tabs_and_stops_at_difference():
    check = {"id": 1, "mode": "sync", "app_counts": {"전체": 4, "신청": 2, "당첨": 1, "종료": 1},
             "app_history": {"신청": ["216000003"], "당첨": ["216000001"], "종료": ["216000002"]},
             "unlinked": [{"trial_id": 9, "tab": "신청", "applied_date": "2026-11-17", "title": "번호 모르는 카드"}],
             "trials": [{"id": 99, "title": "넘겨도 안 씀"}], "known": []}
    text = bridge.check_prompt(check)
    block = text.split("[데이터 시작]")[1].split("[데이터 끝]")[0]
    assert "[앱 탭 개수] 전체 4 · 신청 2 · 당첨 1 · 종료 1" in block
    assert "[종료 탭 앱 신청 번호] 1개: 216000002" in block and "9 | 신청 | 2026-11-17 | 번호 모르는 카드" in block
    assert "넘겨도 안 씀" not in block  # trials·known은 예전 연결기용
    for required in ("차이만 맞추기", "무신사 숫자가 앱보다 **큰** 탭", "목록에 **없는** 카드만 items",
                     "차이 장수만큼 되면 그 탭은 거기서 멈추세요", "목록 끝에 닿아도 멈추세요",
                     "모두 같으면 \"당첨\" 탭만 빼고 어떤 탭도 열지 마세요", "숫자가 같아도 열어", "따로 읽지 마세요", "**전체** 숫자도 무신사 < 앱",
                     "not_seen", "상세는 열지 말고", "어떤 버튼도 누르지 마세요"):
        assert required in text, required
    assert "맨 아래까지 스크롤해 모든 카드" not in text  # full 지시문이 아님


def test_sync_prompt_fits_command_line_with_many_numbers():
    """admin 450장 정도: 번호는 빼지 않고 명령줄 한도 안에 든다. 번호 모르는 카드가 많으면 그쪽을 줄인다."""
    history = {"신청": [str(216000000 + i) for i in range(240)], "당첨": ["215999999"],
               "종료": [str(215000000 + i) for i in range(220)]}
    unlinked = [{"trial_id": i, "tab": "종료", "applied_date": "2026-11-10", "title": "아주 긴 상품 이름 " * 10} for i in range(900)]
    check = {"mode": "sync", "app_counts": {"전체": 461}, "app_history": history, "unlinked": unlinked}
    text = bridge.check_prompt(check)
    assert bridge.aside_common.command_line_length([text]) <= bridge.aside_common.PROMPT_BUDGET
    assert all(n in text for n in history["신청"] + history["종료"])
    assert "지시문 길이 한도 때문에 오래된" in text
    small = bridge.check_prompt({**check, "unlinked": []})
    assert bridge.aside_common.command_line_length([small]) < 12000


def test_sync_result_reports_tabs_and_does_not_pair_by_elimination(client):
    """차이만 읽은 결과: 신청 번호로 맞춰 상태를 바꾸고, 못 맞춘 줄은 그날 남은 카드가 있어도 '남은 것끼리 잇기'를 하지
    않는다(그날 줄을 다 읽지 않았으므로). 메시지는 '차이만 맞추기: 종료 탭 N장 읽음 …'."""
    moved = add_trial(70101, applied_at=D17, history_id="216100001")
    lone = add_trial(70102, status="not_selected", title="스루우 래치 트렌치 코트 베이지", applied_at=D18)
    online(client)
    check_id = _start(client)
    _, owner, _ = claim_check(client)
    items = [{"history_id": "216100001", "tab": "종료", "title": "Moved card", "applied_date": "2026-11-17", "result": "not_selected"},
             {"history_id": "216533004", "tab": "종료", "title": "Throat Latch Trench Coat _ Beige", "applied_date": "2026-11-18",
              "result": "not_selected"}]
    done = _submit(client, check_id, owner, items=items, read_mode="sync",
                   tab_counts={"전체": 2, "신청": 0, "당첨": 0, "종료": 2})
    message = done["message"]
    assert message.startswith("차이만 맞추기: 종료 탭 2장 읽음"), message
    assert "이어 맞춤" not in message and "새로 만들지 않은 줄 1개" in message, message
    assert trial_row(moved).status == "not_selected"
    assert trial_row(lone).history_id == ""  # full이었다면 그날 1줄·1장이라 이어졌다
    assert done["result"]["read_mode"] == "sync" and done["result"]["read_tabs"] == {"종료": 2}
    assert "무신사/앱 개수: 전체 2/2" in message and "(일치)" in message, message


def test_sync_counts_equal_reads_nothing(client):
    add_trial(70201, applied_at=D18, history_id="216200001")
    online(client)
    check_id = _start(client)
    _, owner, _ = claim_check(client)
    done = _submit(client, check_id, owner, items=[], read_mode="sync", tab_counts={"전체": 1, "신청": 1, "당첨": 0, "종료": 0})
    assert done["message"].startswith("차이만 맞추기: 다른 탭이 없어 읽지 않음"), done["message"]
    assert "(일치)" in done["message"]


def test_sync_not_seen_is_reported_not_changed(client, monkeypatch):
    """앱에만 있는 카드(전체도 무신사 < 앱): Aside가 끝까지 읽은 탭에서 못 본 번호를 not_seen으로 주면 상태는 그대로 두고
    메시지·메일에 번호로 보인다. 다른 탭에서 읽어 온 번호·앱에 없는 번호는 뺀다. 그래도 다르면 메일은 [전체 다시 맞추기]."""
    ghost = add_trial(70301, applied_at=D18, history_id="216300001")
    moved = add_trial(70302, applied_at=D17, history_id="216300002")
    online(client)
    mails = []
    monkeypatch.setattr(checks.logins, "notify_user", lambda session, owner_id, subject, body, **k: mails.append((subject, body)))
    check_id = _start(client)
    _, owner, _ = claim_check(client)
    items = [{"history_id": "216300002", "tab": "종료", "title": "옮긴 카드", "applied_date": "2026-11-17", "result": "not_selected"}]
    done = _submit(client, check_id, owner, items=items, read_mode="sync", not_seen=["216300001", "216300002", "999", "x"],
                   tab_counts={"전체": 1, "신청": 0, "당첨": 0, "종료": 1})
    assert done["result"]["not_seen"] == [{"id": ghost, "history_id": "216300001"}]
    assert f"무신사에서 못 본 앱 카드 1장(#{ghost}(216300001)" in done["message"], done["message"]
    assert trial_row(ghost).status == "applied" and trial_row(moved).status == "not_selected"
    assert len(mails) == 1 and "[전체 다시 맞추기]" in mails[0][1] and "216300001" in mails[0][1]


def test_mismatch_mail_after_incremental_points_to_sync(client, monkeypatch):
    add_trial(70401, applied_at=D18)
    online(client)
    mails = []
    monkeypatch.setattr(checks.logins, "notify_user", lambda session, owner_id, subject, body, **k: mails.append(body))
    check_id = _start(client, "full")
    _, owner, _ = claim_check(client)
    _submit(client, check_id, owner, items=[], tab_counts={"전체": 3, "신청": 3, "당첨": 0, "종료": 0})
    assert len(mails) == 1 and "[차이만 맞추기]" in mails[0], mails


def test_sync_result_from_old_connector_is_read_as_full(client):
    """예전 연결기는 모르는 mode를 full처럼 읽고 read_mode·not_seen 없이 보낸다. 서버는 받아들이고, 세 탭을 다 읽은
    결과이므로 full처럼 반영한다(그날 남은 줄·카드 잇기 포함)."""
    trench = add_trial(70501, status="not_selected", title="스루우 래치 트렌치 코트 베이지", applied_at=D18)
    online(client)
    check_id = _start(client)
    check, owner, _ = claim_check(client)
    assert "맨 아래까지 스크롤해 모든 카드" in bridge.check_prompt({**check, "mode": "weird"})  # 예전 연결기가 보는 지시문
    items = [{"history_id": "216533004", "title": "Throat Latch Trench Coat _ Beige", "applied_date": "2026-11-18",
              "result": "not_selected"}]
    done = _submit(client, check_id, owner, items=items, tab_counts={"전체": 1, "신청": 0, "당첨": 0, "종료": 1})
    assert done["status"] == "done"
    assert done["message"].startswith("차이만 맞추기(예전 연결기라 세 탭을 모두 읽음): 응모 내역 1줄 확인"), done["message"]
    assert "이어 맞춤 1개" in done["message"] and trial_row(trench).history_id == "216533004"
    assert done["result"]["read_mode"] == "full"


def test_connector_runs_sync_and_posts_read_mode(client, monkeypatch):
    """연결기: sync 작업이면 차이만 맞추기 지시문으로 Aside를 한 번 돌리고 read_mode·not_seen(숫자만)을 보낸다."""
    ghost = add_trial(70601, applied_at=D18, history_id="216600001")
    online(client)
    _start(client)
    data = client.post("/api/trials/agent/checks/claim", headers=AUTH).json()
    answer = {"status": "ok", "tab_counts": {"전체": 0, "신청": 0, "당첨": 0, "종료": 0}, "items": [],
              "not_seen": ["216600001", 12, True, "abc"], "note": "신청 탭 끝까지 읽음"}
    calls = fake_aside(monkeypatch, [aside_out(json.dumps(answer, ensure_ascii=False))])
    api = ClientApi(client)
    assert bridge.run_check_job(api, data["check"], data["claim_token"], "aside.exe", "test-profile") == "done"
    assert "차이만 맞추기" in calls[0][-1]
    body = next(b for path, b in api.calls if path.endswith("/result"))
    assert body["read_mode"] == "sync" and body["not_seen"] == ["216600001", "12"]
    current = client.get("/api/trials/checks/current").json()["check"]
    assert current["result"]["not_seen"] == [{"id": ghost, "history_id": "216600001"}]


def test_sync_mode_in_admin_command(client, capsys):
    """관리 명령 --mode에 sync가 있다(없는 계정이면 이유를 출력하고 1)."""
    assert checks.main(["start", "--username", "nobody-sync", "--mode", "sync"]) == 1
    assert "그 아이디의 계정이 없어요" in capsys.readouterr().err
    with SessionLocal() as session:
        assert session.scalar(select(func.count()).select_from(models.TrialCheck)) == 0
