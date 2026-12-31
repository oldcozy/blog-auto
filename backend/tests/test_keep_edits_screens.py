"""클립·카드뉴스·올리기 글에서 저장하지 않은 고침이 남는지(#285). 화면 코드를 읽어 본다(프런트 시험 도구가 없다)."""
import re
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
CLIP = "app/clips/[id]/page.tsx"


def _read(path: str) -> str:
    return (FRONTEND / path).read_text(encoding="utf-8")


@pytest.mark.parametrize("path", [CLIP, "app/collections/[id]/useCollection.ts", "app/shortform/[id]/UploadCard.tsx"])
def test_screen_keeps_unsaved_edits(path):
    source = _read(path)
    assert "useLeftEdits" in source
    assert ("forget.current(sent)" if "UploadCard" in path else "stash.saved(sent)") in source


def test_clip_keeps_old_updated_at_when_others_changed():
    """목소리 올리기·다시 읽기로 updated_at만 새것이 되면 다른 기기의 저장을 409 없이 덮었다."""
    source = _read(CLIP)
    # 고치던 것을 두는 호출은 렌더 때의 dirty가 아니라 accept가 지금 값으로 가른다
    assert not re.search(r"accept\([^;\n]*, dirty\)", source)
    assert "if (sameDraft(values, base.current.values)) base.current = { at: next.updated_at, values };" in source
    assert "base_updated_at: dirty && base.current ? base.current.at : clip!.updated_at" in source


def test_changed_server_is_shown_apart():
    """그사이 서버 값이 바뀌었으면 '이어서 고치기'로 덮지 않고 따로 보여 준다(블로그 글 화면과 같은 말)."""
    shared = _read("lib/draft.tsx")
    assert "same(item.orig, server) ?" in shared
    for words in ("저장하지 못한 수정 내용이 이 기기에 남아 있어요", "이어서 고치기", "내가 고치던 내용", "내 내용으로 다시 채우기"):
        assert words in shared and words in _read("app/posts/[id]/page.tsx")
