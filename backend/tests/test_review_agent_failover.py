"""후기 줄 claim의 요청 번호(request_id)와 대답을 잃은 claim·결과 재전송(2026-12-03 infra 요청, app/agent_claims.py).

테스트 앱(TestClient)과 가짜 연결으로만 본다. 실제 서버·Aside·쿠팡은 부르지 않는다.
"""

import pytest
from sqlalchemy import select

from test_review_agent import (  # noqa: F401  (fixture client를 같이 쓴다)
    AUTH, ClientApi, _local_review, add_review, bridge, client, get, start_sync,
)
from app import models
from app.db import SessionLocal

common = bridge.aside_common
jobs = bridge.review_jobs


def _claim(client, path, request_id=None):
    body = {} if request_id is None else {"request_id": request_id}
    response = client.post(f"/api/reviews/agent/{path}", headers=AUTH, json=body)
    assert response.status_code == 200, response.text
    return response.json()


class LosingApi(ClientApi):
    """요청은 서버에 닿게 하고, 정한 경로의 처음 몇 번은 대답을 잃은 것처럼(연결 오류) 군다."""

    def __init__(self, client, lose):
        super().__init__(client)
        self.lose = dict(lose)

    def post(self, path, data=None):
        result = super().post(path, data)
        tail = path.split("/agent/", 1)[-1]
        if self.lose.get(tail, 0) > 0:
            self.lose[tail] -= 1
            raise common.ConnectionLostError("대답을 잃음")
        return result


@pytest.fixture(autouse=True)
def fresh_pending():
    common._pending_claims.clear()
    yield
    common._pending_claims.clear()


# ------------------------------------------------------------ 후기 등록 claim

def test_review_claim_resent_gets_same_job(client):
    review_id = add_review()
    add_review()
    first = _claim(client, "claim", "1" * 32)
    again = _claim(client, "claim", "1" * 32)
    assert first["review"]["id"] == again["review"]["id"] == review_id and first == again
    assert first["aside_profile"] != ""
    assert _claim(client, "claim", "2" * 32) == {"review": None}  # 다른 번호는 새 작업(줄에 하나라 없음)
    assert _claim(client, "claim") == {"review": None}  # 번호 없는 예전 연결기도 그대로
    # 작업이 끝났으면 같은 번호로도 다시 주지 않는다(다음 후기를 새로 맡는다)
    client.post(f"/api/reviews/agent/{review_id}/result", headers=AUTH,
                json={"claim_token": first["claim_token"], "status": "posted"})
    assert get(review_id).status == "posted"
    assert _claim(client, "claim", "1" * 32)["review"]["id"] != review_id


def test_old_connector_review_claim_gets_random_token(client):
    add_review()
    add_review()
    first = client.post("/api/reviews/agent/claim", headers=AUTH).json()  # 몸통 없는 예전 연결기
    assert first["review"] and len(first["claim_token"]) == 64
    client.post(f"/api/reviews/agent/{first['review']['id']}/fail", headers=AUTH,
                json={"claim_token": first["claim_token"], "message": "x"})
    second = client.post("/api/reviews/agent/claim", headers=AUTH, json={}).json()
    assert second["review"]["id"] != first["review"]["id"] and second["claim_token"] != first["claim_token"]


def test_review_claim_rejects_bad_request_id(client):
    add_review()
    assert client.post("/api/reviews/agent/claim", headers=AUTH, json={"request_id": "zz"}).status_code == 422
    assert client.post("/api/reviews/agent/syncs/claim", headers=AUTH, json={"request_id": "A" * 32}).status_code == 422


def test_lost_review_claim_response_is_recovered_by_connector(client):
    """claim이 닿아 후기를 맡겼는데 대답을 잃음 → 연결기가 같은 번호로 다시 보내 같은 후기를 받는다."""
    review_id = add_review()
    api = LosingApi(client, {"claim": 1})
    with pytest.raises(common.TransientApiError):
        common.claim(api, jobs.REVIEW_API + "claim")
    claimed = common.claim(api, jobs.REVIEW_API + "claim")
    assert claimed["review"]["id"] == review_id and get(review_id).status == "posting"
    assert api.calls[0][1] == api.calls[1][1] and len(api.calls[0][1]["request_id"]) == 32
    assert get(review_id).claim_token == claimed["claim_token"]


def test_serve_review_sends_request_id(client, monkeypatch):
    add_review()
    api = ClientApi(client)
    seen = []
    monkeypatch.setattr(jobs, "run_review_job", lambda api, review, token, *a, **k: seen.append((review["id"], token)))
    assert jobs.serve_review(api, "aside", "unused") is True
    assert api.calls[0][0] == jobs.REVIEW_API + "claim" and len(api.calls[0][1]["request_id"]) == 32
    assert seen and seen[0][1]


def test_review_report_twice_is_safe(client):
    review_id = add_review()
    token = _claim(client, "claim", "3" * 32)["claim_token"]
    body = {"claim_token": token, "message": "Aside 응답 시간 초과", "started": True}
    assert client.post(f"/api/reviews/agent/{review_id}/fail", headers=AUTH, json=body).json()["accepted"] is True
    assert client.post(f"/api/reviews/agent/{review_id}/fail", headers=AUTH, json=body).json() == {
        "accepted": False, "status": "needs_review"}
    assert client.post(f"/api/reviews/agent/{review_id}/result", headers=AUTH,
                       json={"claim_token": token, "status": "posted"}).json()["accepted"] is False
    assert get(review_id).status == "needs_review"
    # 끝난 뒤 같은 번호가 와도 그 후기를 다시 주지 않는다(다시 등록하지 않음)
    assert _claim(client, "claim", "3" * 32) == {"review": None}


# ------------------------------------------------------------ 가져오기 claim

def test_sync_claim_resent_gets_same_job(client):
    sync = start_sync(client)
    first = _claim(client, "syncs/claim", "4" * 32)
    again = _claim(client, "syncs/claim", "4" * 32)
    assert first["sync"]["id"] == again["sync"]["id"] == sync["id"] and first == again
    assert _claim(client, "syncs/claim", "5" * 32) == {"sync": None}
    assert _claim(client, "syncs/claim") == {"sync": None}
    client.post(f"/api/reviews/agent/syncs/{sync['id']}/result", headers=AUTH,
                json={"claim_token": first["claim_token"], "items": []})
    assert _claim(client, "syncs/claim", "4" * 32) == {"sync": None}  # 끝난 작업은 다시 주지 않는다


def test_lost_sync_claim_response_is_recovered_by_connector(client):
    sync = start_sync(client)
    api = LosingApi(client, {"syncs/claim": 1})
    with pytest.raises(common.TransientApiError):
        common.claim(api, jobs.REVIEW_API + "syncs/claim")
    claimed = common.claim(api, jobs.REVIEW_API + "syncs/claim")
    assert claimed["sync"]["id"] == sync["id"] and api.calls[0][1] == api.calls[1][1]


def test_login_check_claim_resent_gets_same_job(client):
    with SessionLocal() as session:
        owner = session.scalar(select(models.User.id).where(models.User.username == "_local"))
        session.add(models.ReviewSync(owner_id=owner, platform="coupang", status="queued", trigger="login_check",
                                      active_slot=1))
        session.commit()
    first = _claim(client, "syncs/claim", "6" * 32)
    assert first["sync"]["check"] is True and _claim(client, "syncs/claim", "6" * 32) == first


def test_sync_result_twice_is_safe_and_resends_peer_targets(client):
    rid = _local_review(status="todo", product_url="https://www.coupang.com/vp/products/111")
    sync = start_sync(client)
    token = _claim(client, "syncs/claim", "7" * 32)["claim_token"]
    body = {"claim_token": token, "items": [], "peers": True}
    first = client.post(f"/api/reviews/agent/syncs/{sync['id']}/result", headers=AUTH, json=body).json()
    assert first["accepted"] is True and [t["review_id"] for t in first["peer_targets"]] == [rid]
    # 대답을 잃고 같은 결과를 다시 보냄: 다시 반영하지 않고 같은 대상을 알려 준다
    again = client.post(f"/api/reviews/agent/syncs/{sync['id']}/result", headers=AUTH, json=body).json()
    assert again["accepted"] is True and again["resent"] is True and again["peer_targets"] == first["peer_targets"]
    # 다른 구매자 리뷰 단계 중에는 같은 번호의 claim도 다시 주지 않는다(결과는 이미 받음)
    assert _claim(client, "syncs/claim", "7" * 32) == {"sync": None}
    peers = {"claim_token": token, "products": [{"review_id": rid, "reviews": [{"text": "좋아요"}]}]}
    assert client.post(f"/api/reviews/agent/syncs/{sync['id']}/peers", headers=AUTH, json=peers).json()["accepted"] is True
    assert client.post(f"/api/reviews/agent/syncs/{sync['id']}/peers", headers=AUTH, json=peers).json() == {
        "accepted": False, "status": "done"}
    done = client.post(f"/api/reviews/agent/syncs/{sync['id']}/result", headers=AUTH, json=body).json()
    assert done["accepted"] is True and done["resent"] is True and done["peer_targets"] == []
    with SessionLocal() as session:
        row = session.get(models.ReviewSync, sync["id"])
        assert row.status == "done" and row.message.count("다른 구매자 리뷰") == 1
    assert client.post(f"/api/reviews/agent/syncs/{sync['id']}/fail", headers=AUTH,
                       json={"claim_token": token, "message": "x"}).json()["accepted"] is False


def test_login_report_twice_is_safe(client):
    with SessionLocal() as session:
        owner = session.scalar(select(models.User.id).where(models.User.username == "_local"))
        session.add(models.ReviewSync(owner_id=owner, platform="coupang", status="queued", trigger="login_check",
                                      active_slot=1))
        session.commit()
    claimed = _claim(client, "syncs/claim", "8" * 32)
    path = f"/api/reviews/agent/syncs/{claimed['sync']['id']}/login"
    body = {"claim_token": claimed["claim_token"], "logged_in": True}
    assert client.post(path, headers=AUTH, json=body).json()["accepted"] is True
    assert client.post(path, headers=AUTH, json=body).json() == {"accepted": False, "status": "done"}
    # 로그인 확인 작업에는 결과(result)를 받지 않는다(다시 보낸 결과로 잘못 받아들이지 않음)
    assert client.post(f"/api/reviews/agent/syncs/{claimed['sync']['id']}/result", headers=AUTH,
                       json={"claim_token": claimed["claim_token"], "items": []}).json()["accepted"] is False
