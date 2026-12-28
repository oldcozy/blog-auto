"""대본 확인의 [이 장면 빼기](이슈 #167, app/shortform/cut.py): 번호에 묶인 것(그림·속 그림·사실·지적·직접 확인·강조 색)이 제 장면을
따라가는지, 되살리기와 [돌아가기 취소]가 그대로 되돌리는지, 막을 장면은 409인지. 만든 말만 쓴다."""

from pathlib import Path

from app import models
from app.ai import shortform as writer
from app.config import get_settings
from app.db import SessionLocal
from app.shortform import cut, factcheck, jobs, limits, rewrite
from tests.test_accounts import accounts  # noqa: F401
from tests.test_muse_feed import make_token, muse_env  # noqa: F401
from tests.test_muse_results import env, needs_ffmpeg  # noqa: F401
from tests.test_muse_shortform import row, set_sf, sf_env, view  # noqa: F401
from tests.test_shortform_narration import heard, make, post, recording, sf_row, take, upload  # noqa: F401
from tests.test_shortform_rewrite import FINAL, REVIEW, exists, live, snap
from tests.test_shortform_step_back import cancel_back, done, forward, png  # noqa: F401
from tests.test_shortform_voice_reuse import studio  # noqa: F401

pytestmark = needs_ffmpeg

PARTS = ["시작", "의문", "고비", "고비", "고비", "답", "지금", "맺음"]
SKIP3 = "장면 3: 넘기고 싶은 장면이에요 — 앞 말의 되풀이예요"


def arrange(sf_id: int) -> None:
    """8장면. 3번에만 붙은 사실 c2, 5번에 붙은 사실 c3(직접 확인함)·이름 지적, 3번을 넘기라는 검토 지적."""
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        base = sf.scenes[0]
        texts = ["바나나는 베리일까요.", "식물학의 말은 달라요.", "이 장면은 되풀이예요.", "씨방 하나가 자라요.", "딸기는 Zorbix 열매예요.",
                 "그래서 바나나는 베리예요.", "지금도 그렇게 불러요.", "이름과 분류는 달라요."]
        sf.scenes = [{**base, "n": n, "text": text, "part": PARTS[n - 1], "claim_ids": {3: ["c2"], 5: ["c3"], 6: ["c1"]}.get(n, []),
                      "names": [], "accent": "key" if n != 4 else "warn", "seconds": 3.0,
                      "visual": {"kind": "gen_image", "action": f"thing {n} moves", "shot": "wide", "prompt": f"p{n}"}}
                     for n, text in enumerate(texts, start=1)]
        source = {"url": "https://example.org/a", "title": "a", "kind": "public", "opened": True}
        claims = [{"id": cid, "text": text, "evidence": [{"source_id": "s1", "quote": text, "found": True}],
                   "model": {"verdict": "match", "note": "", "scenes": [{"n": n, "text": texts[n - 1]}]}}
                  for cid, text, n in (("c1", "바나나는 베리다", 6), ("c2", "되풀이 사실", 3), ("c3", "딸기 사실", 5))]
        research, scenes = factcheck.apply({"sources": [{"id": "s1", **source}], "claims": claims}, sf.scenes, None, sf.topic, sf.title)
        research["claims"][2]["confirmed"] = True
        warnings = [SKIP3, "장면 5이 버리기로 한 사실(c3)을 써요", "장면 3, 4: 순서를 바꿔도 말이 되는 나열이에요"]
        review = {"items": [{"kind": "skip", "scenes": [3], "text": SKIP3},
                            {"kind": "list", "scenes": [3, 4], "text": warnings[2]}], "checked": True, "rewritten": False}
        sf.research = {**research, "story": {"hooks": [], "hook": "", "drop": [], "warnings": warnings, "review": review}}
        sf.scenes = scenes
        session.commit()


def pictures(sf_id: int) -> dict[int, str]:
    """장면 글 → 붙어 있는 그림 파일."""
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        found = jobs.live_assets(sf)
        return {scene["text"]: found[scene["n"]].path for scene in sf.scenes if scene["n"] in found}


def test_everything_follows_its_scene(done):
    client, _, sf_id, calls = done
    post(client, sf_id, "back", to="script")
    arrange(sf_id)
    before, shown, video = snap(sf_id), pictures(sf_id), snap(sf_id)["video"]
    old = view(client, sf_id)
    yellow = next(c for c in old["research"]["claims"] if c["id"] == "c3")
    issue = next(i for i in old["research"]["script_issues"] if i["scene"] == 5)

    out = post(client, sf_id, "scenes/3/cut")

    scenes = out["scenes"]
    assert [s["n"] for s in scenes] == list(range(1, 8))
    assert [s["text"] for s in scenes] == [s["text"] for s in old["scenes"] if s["n"] != 3]
    assert [s["accent"] for s in scenes] == [s["accent"] for s in old["scenes"] if s["n"] != 3]
    assert {s["n"]: s["claim_ids"] for s in scenes if s["claim_ids"]} == {4: ["c3"], 5: ["c1"]}
    shown.pop("이 장면은 되풀이예요.", None)
    assert pictures(sf_id) == shown and shown and all(exists(path) for path in shown.values())
    claims = {c["id"]: c for c in out["research"]["claims"]}
    assert claims["c2"]["detached"] and not claims["c2"]["used"] and not claims["c3"].get("detached")
    assert claims["c3"]["model"]["scenes"][0]["n"] == 4
    assert claims["c3"]["color"] == yellow["color"] and claims["c3"]["confirmed"] == (yellow["color"] == "yellow")
    moved = [i for i in out["research"]["script_issues"] if i["text"] == issue["text"]]
    assert [(i["scene"], i["message"]) for i in moved] == [(4, issue["message"].replace("장면 5", "장면 4"))]
    story = out["research"]["story"]
    assert story["review"]["items"] == []
    assert "장면 4이 버리기로 한 사실(c3)을 써요" in story["warnings"] and not any("넘기고" in w or "나열" in w for w in story["warnings"])
    assert not out["has_voice"] and out["previous_script"]["cut"] == 3 and out["status"] == REVIEW
    assert out["has_video"] and exists(video) and (calls["claude"], calls["codex"]) == (0, 0)

    back = post(client, sf_id, "previous-script")  # [뺀 장면 되살리기]
    assert back["scenes"] == old["scenes"] and back["research"] == old["research"] and back["has_voice"]
    assert live(sf_id) == {a[1]: a[0] for a in before["assets"] if a[2] == "done"}


def test_cancel_back_returns_the_old_video_script_and_pictures(done, monkeypatch):
    client, _, sf_id, _ = done
    monkeypatch.setattr(limits, "SCENES_MIN", 3)  # 이 편은 장면이 최소 수뿐이다
    png(client, sf_id, 4)  # 올린 그림: 번호가 옮겨 가도 새로 올린 것으로 치지 않는다
    forward(client, sf_id)
    before = snap(sf_id)
    post(client, sf_id, "back", to="script")
    post(client, sf_id, "scenes/2/cut")
    out = cancel_back(client, sf_id)
    after = snap(sf_id)
    assert out["status"] == FINAL and out["previous_script"] is None
    assert [s["text"] for s in after["scenes"]] == [s["text"] for s in before["scenes"]]
    assert (after["video"], after["voice"]) == (before["video"], before["voice"]) and exists(before["video"]) and exists(before["voice"])
    assert {a[1]: a[0] for a in after["assets"] if a[2] == "done"} == {a[1]: a[0] for a in before["assets"] if a[2] == "done"}
    assert all(exists(a[3]) for a in before["assets"] if a[3])


def test_uploads_survive_two_cuts(done):
    client, _, sf_id, _ = done
    post(client, sf_id, "back", to="script")
    arrange(sf_id)
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        third = jobs.live_assets(sf)[3]
        third.kind, third.ai_generated, mine = models.SF_ASSET_UPLOAD, False, third.path
        session.commit()
    post(client, sf_id, "scenes/3/cut")
    post(client, sf_id, "scenes/3/cut")
    assert exists(mine) and view(client, sf_id)["older_scripts"]  # 올린 그림이 든 빼기 전 대본은 남는다


def test_refused_scenes(done):
    client, _, sf_id, _ = done
    post(client, sf_id, "scenes/3/cut", expect=409)  # 대본 확인이 아니다
    post(client, sf_id, "back", to="script")
    arrange(sf_id)
    out = view(client, sf_id)
    assert set(out["cut_refusals"]) == {"1", "2", "6", "7", "8"}
    for n, why in ((1, "첫 장면"), (8, "마지막 장면"), (6, "하나뿐")):
        assert why in post(client, sf_id, f"scenes/{n}/cut", expect=409)["detail"]
    post(client, sf_id, "scenes/99/cut", expect=422)
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        sf.scenes = [{**s, "part": "고비"} for s in sf.scenes[:6]]
        session.commit()
    assert "6개보다" in post(client, sf_id, "scenes/3/cut", expect=409)["detail"]


def test_editing_the_flagged_scene_drops_the_note(done):
    client, _, sf_id, _ = done
    post(client, sf_id, "back", to="script")
    arrange(sf_id)
    out = post(client, sf_id, "scenes/3/text", text="전혀 다른 새 이야기예요.")
    assert SKIP3 not in out["research"]["story"]["warnings"]


def picture(session, sf, n, kind=models.SF_ASSET_GEN_IMAGE):
    """arrange가 늘린 장면 n에 그림 줄 하나(파일 없이)."""
    row = models.ShortformAsset(scene_no=n, kind=kind, status=models.SF_ASSET_DONE, ai_generated=True,
                                path=f"shortforms/{sf.id}/scene-{n}-test.png")
    sf.assets.append(row)
    session.flush()
    (Path(get_settings().upload_dir) / row.path).write_bytes(b"front")
    return row


def test_inside_picture_file_survives_redraw_after_a_cut(done):
    """빼기 전 대본이 쥔 속 그림 파일은 새 대본에서 뒤 그림을 버려도 남는다(행이 복사돼 새 id는 아무도 쥐지 않는다)."""
    client, _, sf_id, _ = done
    post(client, sf_id, "back", to="script")
    arrange(sf_id)
    after_file = f"shortforms/{sf_id}/scene-5-after.png"
    path = Path(get_settings().upload_dir) / after_file
    path.write_bytes(b"after")
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        sf.scenes = [{**s, "visual": {**s["visual"], "reveal": "inside seeds"}} if s["n"] == 5 else s for s in sf.scenes]
        front = picture(session, sf, 5)
        jobs.put_asset_meta(sf, front.id, **{jobs.AFTER_REVEAL: writer.reveal_of(jobs.scene_by_no(sf, 5))})
        row = models.ShortformAsset(scene_no=5, kind=models.SF_ASSET_GEN_AFTER, status=models.SF_ASSET_DONE, path=after_file, ai_generated=True)
        sf.assets.append(row)
        session.flush()
        jobs.put_asset_meta(sf, row.id, **{jobs.AFTER_FRONT: front.id})
        session.commit()
    post(client, sf_id, "scenes/3/cut")
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        moved = jobs.live_afters(sf)[4]
        assert moved.path == after_file and jobs.after_fits(sf, moved)
        jobs.put_asset_meta(sf, moved.id, **{jobs.AFTER_FRONT: -1})  # 앞 그림이 새로 그려진 셈
        jobs.plan_afters(session, sf)
        session.commit()
    assert path.is_file()
    assert post(client, sf_id, "previous-script")["status"] == REVIEW and path.is_file()


def test_notes_that_mention_the_cut_scene_and_card_keep(done):
    client, _, sf_id, _ = done
    post(client, sf_id, "back", to="script")
    arrange(sf_id)
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        card = picture(session, sf, 5, models.SF_ASSET_CARD)
        jobs.put_asset_meta(sf, card.id, warnings=["자동 검수: 장면 3과 6장면이 비슷해요"])
        sf.scenes = [{**s, "visual": {**s["visual"], "kind": "card"}} if s["n"] == 5 else s for s in sf.scenes]
        sf.options = {**sf.options, jobs.CARD_KEEP: {"5": "keep-5", "3": "keep-3"}}
        research = dict(sf.research)
        message = "다른 모델: 장면 5 — 장면 3의 말과 어긋나요"
        research["script_issues"] = [{"id": "p1", "key": "5|model|장면 3의 말과 어긋나요", "scene": 5, "kind": "model", "text": "장면 3의 말과 어긋나요",
                                      "color": "yellow", "message": message, "scene_text": sf.scenes[4]["text"], "confirmed": True}]
        sf.research = research
        session.commit()
    with SessionLocal() as session:  # 목소리가 없으면 이전 대본에 사람이 올린 것이 없다
        sf = session.get(models.Shortform, sf_id)
        rewrite.clear_voice(sf)
        session.commit()
    assert view(client, sf_id)["cut_drop_note"] == ""  # 이전 대본이 아직 없다
    out = post(client, sf_id, "scenes/3/cut")
    issue = next(i for i in out["research"]["script_issues"] if i["kind"] == "model")
    assert issue["message"] == "다른 모델: 장면 4 — 뺀 장면의 말과 어긋나요" and issue["confirmed"]
    card = next(v for v in out["visuals"] if v["n"] == 4)
    assert "자동 검수: 뺀 장면과 5장면이 비슷해요" in card["quality_warnings"]
    assert sf_row(sf_id).options[jobs.CARD_KEEP] == {"4": "keep-5"}
    assert "사라져요" in out["cut_drop_note"]  # 지금 이전 대본에는 올린 파일이 없다


def test_renumber_text():
    assert cut.renumber("장면 3, 5에서 혼자 묻고 바로 답해요", 3) == "장면 4에서 혼자 묻고 바로 답해요"
    assert cut.renumber("장면 3이 버리기로 한 사실을 써요", 3) is None
    assert cut.renumber("장면이 11개예요(12~14개)", 3) == "장면이 11개예요(12~14개)"
    assert cut.renumber("2장면에서 6장면으로", 3) == "2장면에서 5장면으로"
    assert cut.renumber("장면 2~7의 말끝", 3) == "장면 2~6의 말끝"
    assert cut.renumber("넓은 장면 3개", 2) == "넓은 장면 3개"
    assert cut.shifted("3장면과 장면 4, 5", 3) == "뺀 장면과 장면 3, 4"


def test_title_can_be_edited_without_remaking(done):
    client, _, sf_id, calls = done
    before = snap(sf_id)
    out = post(client, sf_id, "title", title="  바나나는  왜 베리였을까?  ")  # 영상 확인
    after = snap(sf_id)
    assert out["title"] == "바나나는 왜 베리였을까?" and out["status"] == FINAL
    assert (after["scenes"], after["video"], after["voice"], after["approved"]) == (before["scenes"], before["video"], before["voice"], before["approved"])
    assert (calls["claude"], calls["codex"], calls["video"]()) == (0, 0, 0)
    assert out["title"] in client.get(f"/api/shortforms/{sf_id}/description").json()["youtube"]
    post(client, sf_id, "title", title=" ", expect=422)

    out = post(client, sf_id, "back", to="topic")  # 주제까지 가서 그대로 다시 시작해도 다른 주제가 아니다
    post(client, sf_id, "title", title="다른 제목", expect=409)
    out = post(client, sf_id, "approve-topic", topic=out["topic"], title=out["title"])
    assert out["status"] == REVIEW and calls["claude"] == 0

    post(client, sf_id, "title", title="새 제목")
    assert cancel_back(client, sf_id)["title"] == "새 제목"
    post(client, sf_id, "approve-final")
    post(client, sf_id, "title", title="완성 뒤", expect=409)
