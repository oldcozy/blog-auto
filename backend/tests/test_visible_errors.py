"""#237: 카드뉴스·클립에서 실패한 말이 보이고, 고른 파일이 말없이 사라지지 않는다. 화면 코드를 읽어 확인한다."""

from pathlib import Path

FRONT = Path(__file__).resolve().parents[2] / "frontend"


def read(path: str) -> str:
    return (FRONT / path).read_text(encoding="utf-8")


def test_dock_bar_reads_error_aloud():
    assert 'role="alert"' in read("components/ui/DockBar.tsx")


def test_edit_screens_show_errors_in_bottom_bar():
    clip = read("app/clips/[id]/page.tsx")
    cards = read("app/collections/[id]/page.tsx")
    assert "<DockBar error={error ||" in clip
    assert "<DockBar error={dockError}" in cards and "error={dockError}\n" in cards
    assert "<DockBar error={error}>" in read("app/collections/[id]/EditorDock.tsx")
    # 화면 맨 위의 옛 오류 칸으로 돌아가지 않는다
    assert 'className="notice error" role="alert"' not in clip
    assert 'className="notice error" role="alert"' not in cards


def test_next_buttons_only_name_the_tab():
    clip = read("app/clips/[id]/page.tsx")
    start = clip.index("const next: { id: Step; label: string }")
    block = clip[start : clip.index("const nextButton", start)]
    assert '"목소리 없이 영상"' in block and '"맡기기"' in block
    assert "만들기" not in block and "뮤즈에게" not in block


def test_new_clip_asks_before_losing_files():
    assert "useLeaveGuard(files.length > 0" in read("app/clips/new/page.tsx")


def test_reasonless_failures_say_what_to_do():
    core = read("lib/api/core.ts")
    assert 'RETRY_HINT = "잠시 뒤 다시 눌러 주세요."' in core
    assert "`서버에 연결할 수 없습니다. ${RETRY_HINT}`" in core
    assert "`요청 실패 (${status}). ${RETRY_HINT}`" in core
