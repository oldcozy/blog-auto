"""#287: /new를 열기만 하고 닫았는데 다음에 '작성 중이던 내용이 있어요'가 뜨지 않게. 화면 코드를 읽어 확인한다."""

from pathlib import Path

PAGE = (Path(__file__).resolve().parents[2] / "frontend/app/new/page.tsx").read_text(encoding="utf-8")
HAS_CONTENT = PAGE[PAGE.index("function hasContent(") : PAGE.index("function restoredDecor(")]


def test_auto_filled_fields_are_not_content():
    # 결제·장소(체험단 이름)·꾸미기(지난번 값)는 화면이 저절로 채운다
    for skip in ('field !== "payment"', 'field !== "place"', 'field !== "decor_style"'):
        assert skip in HAS_CONTENT


def test_photos_and_typed_fields_are_content():
    assert "if (photoCount > 0) return true;" in HAS_CONTENT
    assert "Object.entries(memo)" in HAS_CONTENT and "Object.entries(decor)" in HAS_CONTENT


def test_saving_and_offer_use_the_same_rule():
    assert PAGE.count("hasContent(") == 3  # 정의, 저장(saveNow), 들어왔을 때 안내
    assert "decor,\n      photos:" in PAGE  # 내용이 있으면 꾸미기도 함께 저장된다


def test_new_screen_has_no_place_input():
    # 장소를 세지 않는 것은 입력 칸이 없어서다. 칸을 다시 그리면 hasContent도 고친다
    assert "hidePlace\n" in PAGE
