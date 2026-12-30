"""블로그 초안 구성(이슈 #157): 맨 앞 요약 → [가게정보], 구획·비교·끝맺음 규칙, 새 메모 칸(방문·아쉬운 점·주차·결제)."""
import io

import pytest
from alembic import command
from alembic.config import Config
from PIL import Image
from sqlalchemy import create_engine, inspect, text

from app import models, worker
from app.ai.base import Draft, Memo, Revision, build_prompt, build_revise_prompt
from app.db import ALEMBIC_INI, SessionLocal
from app.trials.post_link import SPONSOR_NOTICE_KEY, TRIAL_NOTICE_KEY

SKELETON = "[사진] ← 첫 사진(대표 이미지일 수 있음)\n[가운데] 2줄 (줄당 약 15자)\n[지도]"
STYLES = {
    "plain": Memo("라멘집", "진했다", "", ""),
    "naver": Memo("라멘집", "진했다", "", "", decor_style="naver"),
    "review": Memo("라멘집", "진했다", "", "", decor_style="review"),
    "ref": Memo("라멘집", "진했다", "", "", decor_style="ref:1", reference_skeleton=SKELETON),
}


def _photos():
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), "skyblue").save(buf, "JPEG")
    return [("photos", ("1.jpg", buf.getvalue(), "image/jpeg"))]


def _drain():
    while worker.process_one():
        pass


@pytest.mark.parametrize("style", STYLES)
def test_summary_comes_before_store_box_in_every_style(style):
    prompt = build_prompt(STYLES[style], 2)
    assert "`[가게정보]`는 그 요약 바로 뒤에 넣어" in prompt
    assert "맨 앞 요약 바로 뒤(첫 사진과 첫 소제목보다 앞)에 딱 한 번" in prompt
    assert "첫 사진 바로 뒤" not in prompt  # 예전 자리 규칙이 남아 서로 어긋나지 않게
    assert "도입, 요약, 총평에서 같은 말을 다시 하지 마" not in prompt and "맨 앞 요약만 예외" in prompt


@pytest.mark.parametrize("style", STYLES)
def test_post_ends_with_impression_not_a_fact_list(style):
    prompt = build_prompt(STYLES[style], 2)
    assert "한눈에 정리" not in prompt  # 2026-12-31 사용자 결정으로 뺌
    assert "마지막 감상 한두 문장으로 자연스럽게 끝내" in prompt and "정리 구획은 만들지 마" in prompt
    assert "비교를 한곳에 모아" in prompt


def test_section_titles_follow_each_style():
    prompts = {style: build_prompt(memo, 2) for style, memo in STYLES.items()}
    for style in ("plain", "naver"):
        assert "구획 제목은 `## 소제목`으로 써." in prompts[style] and "정보가 많은 글이면 3~4개" in prompts[style]
    assert "구획 제목은 `##` 대신 `{파랑:짧은 강조 줄}`" in prompts["review"]
    review = prompts["review"]
    assert review.index("1. 맨 앞 요약") < review.index("2. `[가게정보]`") < review.index("3. `---` → `:::title`")
    assert "없으면 그 구성의 강조 줄" in prompts["ref"] and "뼈대에 없거나 자리가 달라도 [글 구성]을 따라" in prompts["ref"]
    for prompt in prompts.values():
        assert "{section_rule}" not in prompt


def test_new_memo_fields_reach_prompt_only_when_filled():
    empty = build_prompt(Memo("라멘집", "진했다", "", ""), 1)
    for line in ("- 방문 시간·인원:", "- 아쉬운 점:", "- 주차:", "- 결제:", "[메모]의 아쉬운 점은", "직접 결제한 후기예요", "제공받아 쓴 글"):
        assert line not in empty
    full = build_prompt(
        Memo("라멘집", "진했다", "", "", visit="평일 12시, 2명", downside="자리가 좁다", parking="지하 1시간 무료", payment="own"), 1
    )
    for line in ("- 방문 시간·인원: 평일 12시, 2명", "- 아쉬운 점: 자리가 좁다", "- 주차: 지하 1시간 무료", "- 결제: 내돈내산",
                 "[메모]의 아쉬운 점은 본문에 한 줄로", "`직접 결제한 후기예요` 한 줄을 딱 한 번"):
        assert line in full


def test_payment_alone_keeps_no_memo_guidance():
    prompt = build_prompt(Memo("", "", "", "", payment="own"), 1)
    assert "메모 없음. 사진에서 보이는 것만으로" in prompt and "- 결제: 내돈내산" in prompt


def _title_rule(prompt: str) -> str:
    return next(line for line in prompt.splitlines() if line.startswith("- title: `장소"))


def test_title_own_money_rule_follows_payment():
    rules = {payment: _title_rule(build_prompt(Memo("라멘집", "", "", "", payment=payment), 1)) for payment in ("", "own", "sponsored")}
    assert "내돈내산 솔직후기" in rules["own"]  # 예시는 내돈내산일 때만
    assert "내돈내산 솔직후기" not in rules[""] and "내돈내산 솔직후기" not in rules["sponsored"]
    assert "새로 넣지는 마" in rules[""] and "'내돈내산'은 쓰지 마" not in rules[""]
    assert "'내돈내산'은 쓰지 마" in rules["sponsored"] and "그대로 둬" not in rules["sponsored"]


def test_revise_keeps_own_money_title_when_payment_is_blank():
    current = Draft("청주 카페 공간 | 내돈내산 솔직후기", "예전 글 문단", [], [])
    prompt = build_revise_prompt(Memo("카페", "", "", ""), 1, [], Revision("더 짧게", current), True)
    assert "지금 제목에 이미 있으면 그대로 둬" in _title_rule(prompt) and "title: 청주 카페 공간 | 내돈내산 솔직후기" in prompt


@pytest.mark.parametrize("target", ["", "예전 글 문단"])
def test_revise_does_not_bolt_on_new_sections(target):
    current = Draft("제목", "예전 글 문단", [], [])
    prompt = build_revise_prompt(Memo("카페", "", "", "", payment="own"), 1, [], Revision("더 짧게", current, target), True)
    task = prompt[prompt.index("[이번 작업"):]
    assert "[현재 초안]에 있으면 그대로 두고 없으면 덧붙이지 마" in task and "바꾸라고 하지 않는 한 새로 덧붙이지 말고" in task
    assert "바꾸라고 하지 않는 한 새로 덧붙이지" not in build_prompt(Memo("카페", "", "", ""), 1)


def test_upload_and_regenerate_save_new_fields(client):
    data = {"visit": " 평일 12시, 2명 ", "downside": "자리가 좁다", "parking": "만차", "payment": "own"}
    created = client.post("/api/posts", files=_photos(), data=data)
    assert created.status_code == 201, created.text
    post = created.json()
    assert (post["visit"], post["downside"], post["parking"], post["payment"]) == ("평일 12시, 2명", "자리가 좁다", "만차", "own")
    assert post["store_parking"] == ""  # 가게 정보 상자 칸은 건드리지 않는다(AI 가게 찾기가 채울 자리)
    _drain()
    body = client.get(f"/api/posts/{post['id']}").json()["body"]
    assert body.index("[가게정보]") < body.index("## ") and TRIAL_NOTICE_KEY not in body
    again = client.post(f"/api/posts/{post['id']}/regenerate", json={"payment": "", "visit": None}).json()
    assert again["payment"] == "" and again["visit"] == "평일 12시, 2명"
    _drain()
    assert client.post("/api/posts", files=_photos(), data={"payment": "free"}).status_code == 422
    assert client.post(f"/api/posts/{post['id']}/regenerate", json={"payment": "free"}).status_code == 422
    client.delete(f"/api/posts/{post['id']}")


def test_sponsored_post_gets_notice_once(client):
    post = client.post("/api/posts", files=_photos(), data={"payment": "sponsored"}).json()
    _drain()
    body = client.get(f"/api/posts/{post['id']}").json()["body"]
    assert body.splitlines()[-1] == "> 이 글은 업체로부터 무상으로 제공받아 솔직하게 작성한 후기입니다."
    assert TRIAL_NOTICE_KEY not in body  # 체험단이 아니면 '제품을'을 쓰지 않는다
    client.post(f"/api/posts/{post['id']}/revise", json={"instruction": "더 짧게"})
    _drain()
    assert client.get(f"/api/posts/{post['id']}").json()["body"].count(SPONSOR_NOTICE_KEY) == 1
    client.delete(f"/api/posts/{post['id']}")


def test_edited_sponsor_notice_is_not_added_back_on_revise(client):
    """원고료 글처럼 끝 문구를 직접 고쳤으면 수정 요청 뒤에 무상 제공 문구가 다시 붙지 않는다. 처음부터 다시 쓰면 붙는다."""
    post = client.post("/api/posts", files=_photos(), data={"payment": "sponsored"}).json()
    url = f"/api/posts/{post['id']}"
    _drain()
    body = client.get(url).json()["body"].replace("무상으로 제공받아", "원고료를 받아")
    client.patch(url, json={"body": body})
    for target in ("", body.split("\n\n")[0]):
        client.post(f"{url}/revise", json={"instruction": "더 짧게", "target": target})
        _drain()
        revised = client.get(url).json()
        assert revised["error"] == "" and "원고료를 받아" in revised["body"] and SPONSOR_NOTICE_KEY not in revised["body"]
    client.post(f"{url}/regenerate", json={})
    _drain()
    assert client.get(url).json()["body"].count(SPONSOR_NOTICE_KEY) == 1
    client.delete(url)


def test_trial_upload_is_saved_as_sponsored(client):
    """체험단에서 만든 글은 결제가 협찬으로 저장되고, 다시 쓰기에서 내돈내산을 보내도 협찬이다(화면은 trial_linked로 칸을 잠근다)."""
    with SessionLocal() as session:
        plain = client.post("/api/posts", files=_photos()).json()
        owner_id = session.get(models.Post, plain["id"]).owner_id
        trial = models.Trial(owner_id=owner_id, source="musinsa", source_key="seo-157-up", url="https://example.com/up",
                             title="상품", status=models.TRIAL_SELECTED)
        session.add(trial)
        session.commit()
        trial_id = trial.id
    assert plain["trial_linked"] is False and plain["payment"] == ""
    post = client.post("/api/posts", files=_photos(), data={"payment": "own", "trial_id": str(trial_id)}).json()
    assert post["payment"] == "sponsored" and post["trial_linked"] is True
    _drain()
    assert client.get(f"/api/posts/{post['id']}").json()["trial_linked"] is True
    again = client.post(f"/api/posts/{post['id']}/regenerate", json={"payment": "own"}).json()
    assert again["payment"] == "sponsored" and again["trial_linked"] is True
    _drain()
    body = client.get(f"/api/posts/{post['id']}").json()["body"]
    assert body.count(TRIAL_NOTICE_KEY) == 1 and SPONSOR_NOTICE_KEY not in body
    for row in (post, plain):
        client.delete(f"/api/posts/{row['id']}")
    with SessionLocal() as session:
        session.delete(session.get(models.Trial, trial_id))
        session.commit()


def test_trial_post_is_never_written_as_own_money(client):
    """체험단과 연결된 글에 내돈내산을 골라도 '직접 결제'와 제공 문구가 한 글에 같이 나오지 않는다."""
    post = client.post("/api/posts", files=_photos(), data={"payment": "own"}).json()
    with SessionLocal() as session:
        owner_id = session.get(models.Post, post["id"]).owner_id
        trial = models.Trial(owner_id=owner_id, source="musinsa", source_key="seo-157", url="https://example.com/157",
                             title="상품", status=models.TRIAL_SELECTED, post_id=post["id"])
        session.add(trial)
        session.commit()
        trial_id = trial.id
        job = worker._PostJob(post["id"])
        assert job.prepare(session)
    prompt = build_prompt(job.memo, 1)
    assert "- 결제: 협찬" in prompt and "직접 결제한 후기예요" not in prompt
    _drain()
    body = client.get(f"/api/posts/{post['id']}").json()["body"]
    assert "무신사 체험단으로" in body and body.count(TRIAL_NOTICE_KEY) == 1
    client.delete(f"/api/posts/{post['id']}")
    with SessionLocal() as session:
        session.delete(session.get(models.Trial, trial_id))
        session.commit()


def test_0051_post_memo_columns_up_and_down(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'memo.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    new = {"visit", "downside", "parking", "payment"}

    def run(step, revision):
        with engine.begin() as conn:
            config.attributes["connection"] = conn
            step(config, revision)

    def columns():
        return {c["name"]: c for c in inspect(engine).get_columns("posts")}

    run(command.upgrade, "0050")
    with engine.begin() as conn:
        required = [c["name"] for c in columns().values() if not c["nullable"] and c["default"] is None and c["name"] != "id"]
        values = {name: "2026-12-27 00:00:00" if name.endswith("_at") else "[]" if "tags" in name else "옛 글" for name in required}
        conn.execute(text(f"INSERT INTO posts ({', '.join(values)}) VALUES ({', '.join(':' + n for n in values)})"), values)
    run(command.upgrade, "0051")
    assert new <= set(columns())
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT visit, downside, parking, payment FROM posts")).one()) == ("", "", "", "")
    run(command.downgrade, "0050")
    assert not new & set(columns())
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM posts")).scalar_one() == 1
    engine.dispose()
