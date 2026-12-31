"""#279: 올리기가 끊긴 뒤 다시 눌러도 같은 글이 또 생기지 않게 먼저 알려 준다. 화면 코드를 읽어 확인한다."""

from pathlib import Path

FRONT = Path(__file__).resolve().parents[2] / "frontend"
PAGE = (FRONT / "app/new/page.tsx").read_text(encoding="utf-8")
STORE = (FRONT / "lib/draftStore.ts").read_text(encoding="utf-8")


def test_attempt_is_saved_before_the_upload():
    assert PAGE.index("sent.current = {") < PAGE.index("saveNow();\n      sentNow = true;") < PAGE.index("api.createPost(")
    assert "sent: sent.current," in PAGE  # 임시 저장에 남고
    assert "sent.current = offer.sent ?? null;" in PAGE  # 이어 쓸 때 되살린다


def test_looks_for_the_post_before_sending_again():
    submit = PAGE[PAGE.index("async function send(") : PAGE.index("api.createPost(")]
    assert "findSentPost(posts, sent.current)" in submit
    assert "if (post || !posts)" in submit  # 목록을 못 읽었으면 없다고 보고 올리지 않는다
    for text in ("이미 만들어진 글이 있어요.", "그 글 열기", "새로 만들기", "올라갔는지 확인하지 못했어요.", "다시 확인"):
        assert text in PAGE


def test_post_number_comes_before_device_clock():
    assert 'api.listPosts("mine")' in PAGE
    assert "sent.after_id === null ? Date.parse(post.created_at) >= sent.at - CLOCK_SLACK_MS : post.id > sent.after_id" in STORE


def test_rejected_upload_is_not_looked_up():
    assert "e.status >= 400 && e.status < 500" in PAGE
