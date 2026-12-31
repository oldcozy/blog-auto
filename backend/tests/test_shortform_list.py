"""숏폼 목록 응답(GET /api/shortforms, 이슈 #223): 목록 화면이 읽는 칸만 보낸다.

한 편 보기의 값(목록이 예전에 보내던 것과 같은 함수가 만든다)에서 화면이 뽑던 것을 expected가 그대로 뽑아 견준다.
"""

import json

from app import models
from app.db import SessionLocal
from app.shortform import doll
from tests.test_shortform import (  # noqa: F401  (fixture: client, _shortform_env는 autouse)
    _create,
    _get,
    _other_user_id,
    _set,
    _shortform_env,
    _to_script_review,
    client,
)

SAME = ("id", "status", "status_label", "next_action", "working", "queue_ahead", "seed", "topic", "title", "mood",
        "video_seconds", "has_video", "owner", "can_edit", "created_at")


def expected(sf: dict) -> dict:
    """예전 목록 화면(page.tsx·shortformText.ts)이 한 편에서 읽던 값."""
    thumb = next((v for v in sf["visuals"] if v["has_file"] and v["asset_kind"] != "upload_video"), None)
    motion = sf["motion"] if sf["working"] else None
    motion = motion if motion and motion["doll"] else None
    stage = (sf["finish"] or {}).get("stage")
    return {
        **{key: sf[key] for key in SAME},
        "error": sf["error"][:300], "rewriting": sf["rewriting"],
        "pasted": {"filling": True} if (sf["pasted"] or {}).get("filling") else None,
        "scene_count": len(sf["scenes"]), "scene_texts": [scene["text"] for scene in sf["scenes"][:2]],
        "thumb": {"n": thumb["n"], "file_v": thumb["file_v"]} if thumb else None,
        "motion": {**{k: motion[k] for k in ("working", "waiting_turn", "eta_seconds", "agent_state")},
                   "doll": {"waiting": motion["doll"]["waiting"]}} if motion else None,
        "finish": {"stage": stage} if stage else None,
    }


def _listed(client, scope: str = "all") -> dict[int, dict]:
    return {item["id"]: item for item in client.get("/api/shortforms", params={"scope": scope}).json()}


def _check(client, *ids: int) -> dict[int, dict]:
    listed = _listed(client)
    for shortform_id in ids:
        assert listed[shortform_id] == expected(_get(client, shortform_id))
    return listed


def _asset(sf_id: int, n: int, kind: str, path: str) -> None:
    with SessionLocal() as session:
        session.add(models.ShortformAsset(shortform_id=sf_id, scene_no=n, kind=kind, status=models.SF_ASSET_DONE, path=path))
        session.commit()


def test_list_shows_the_same_as_before_in_each_state(client):
    reviewed = _to_script_review(client)["id"]
    queued = _create(client, seed="줄 선 편")["id"]
    failed = _create(client, suggest=False)["id"]
    _set(failed, status=models.SF_SCRIPT_REVIEW, error="Codex가 답하지 않았어요 (코드 3)\n" + "긴 설명 " * 200)
    theirs = _create(client, seed="남의 편")["id"]
    _set(theirs, owner_id=_other_user_id())
    listed = _check(client, reviewed, queued, failed, theirs)
    assert listed[queued]["working"] and listed[queued]["queue_ahead"] is not None
    assert len(listed[failed]["error"]) == 300
    assert not listed[theirs]["can_edit"] and listed[theirs]["owner"]["display_name"] == "다른 사람"
    assert listed[reviewed]["scene_count"] > 2 and len(listed[reviewed]["scene_texts"]) == 2
    assert set(_listed(client, "others")) == {theirs}


def test_list_thumb_skips_uploaded_video_and_keeps_finish_stage(client):
    sf = _to_script_review(client)
    first, second = sf["scenes"][0]["n"], sf["scenes"][1]["n"]
    _asset(sf["id"], first, models.SF_ASSET_UPLOAD_VIDEO, "shortforms/a.mp4")
    assert _check(client, sf["id"])[sf["id"]]["thumb"] is None
    _asset(sf["id"], second, models.SF_ASSET_UPLOAD, "shortforms/b.jpg")
    with SessionLocal() as session:
        options = dict(session.get(models.Shortform, sf["id"]).options or {})
    _set(sf["id"], status=models.SF_RENDER_QUEUED, options={**options, "finish": {"stage": "draft"}})
    item = _check(client, sf["id"])[sf["id"]]
    assert item["thumb"]["n"] == second and item["finish"] == {"stage": "draft"}


def test_list_says_why_a_working_doll_episode_waits(client):
    sf = _to_script_review(client)
    _asset(sf["id"], sf["scenes"][0]["n"], models.SF_ASSET_DOLL, "")
    _set(sf["id"], status=models.SF_ASSETS_QUEUED)
    item = _check(client, sf["id"])[sf["id"]]
    assert item["motion"]["doll"]["waiting"] == doll.OFF_NOTE


def test_one_heavy_episode_is_under_5kb_in_the_list(client):
    long = "아주 긴 그림 주문문이에요. " * 200
    sf_id = _create(client, seed="가" * 200)["id"]
    scenes = [{"n": n, "text": "나" * 48, "claim_ids": ["c1"], "visual": {"kind": "gen_image", "prompt": long, "action": long}}
              for n in range(1, 16)]
    _set(sf_id, status=models.SF_SCRIPT_REVIEW, scenes=scenes, title="다" * 100, topic="라" * 200, error="마" * 5000,
         research={"claims": [{"id": "c1", "text": long}], "notes": long}, candidates=[{"title": long}])
    for n in range(1, 16):
        _asset(sf_id, n, models.SF_ASSET_GEN_IMAGE, f"shortforms/{sf_id}/scene-{n}.jpg")
    item = _check(client, sf_id)[sf_id]
    size = len(json.dumps(item, ensure_ascii=False).encode())
    full = len(json.dumps(_get(client, sf_id), ensure_ascii=False).encode())
    print(f"list={size} detail={full}")
    assert size < 5 * 1024, size
