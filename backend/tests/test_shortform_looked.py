"""[그림을 보고 고친 것]의 짧은 한 줄과 펼친 지적(이슈 #191)."""

import pytest

from app.shortform import looked

FLOAT, SMALL = "물병이 공중에 떠 있어요", "할머니가 너무 작아요"
HOW = 'bottle의 at을 {"on": "table"}로 두고 moves를 지운다. camera는 knee / 붓는 동작은 그대로 둔다.'


def both(fixes, end=""):
    """새 편(나눠 적은 것)과 예전 편(한 줄뿐)이 같은 모양으로 보이는지 함께 본다."""
    line = looked.line(fixes, end)
    new, old = looked.view(line, fixes, end), looked.view(line)
    assert new == old
    return new


def test_one_finding_is_one_line_with_nothing_to_unfold():
    assert both([{"why": [FLOAT], "how": HOW}]) == (f"그림을 보고 1번 고쳐 봤어요: {FLOAT}", [])


def test_the_last_reason_is_shown_and_the_rest_is_folded_without_the_instructions():
    short, more = both([{"why": [FLOAT, SMALL], "how": HOW}, {"why": ["강아지가 사라졌어요. 그릇도 비었어요."], "how": "size를 full로"}], "left")
    assert short == "그림을 보고 2번 고쳐 봤어요: 강아지가 사라졌어요 외 2가지"
    assert more == [FLOAT, SMALL, "강아지가 사라졌어요. 그릇도 비었어요", looked.ENDS["left"]]


def test_the_same_sentence_is_told_once():
    short, more = both([{"why": [FLOAT], "how": HOW}, {"why": [f"{FLOAT}. {SMALL}"], "how": HOW}])
    assert short.endswith(f"2번 고쳐 봤어요: {FLOAT} 외 1가지") and more == [FLOAT, SMALL]


@pytest.mark.parametrize("end", looked.ENDS)
def test_how_it_ended_is_in_the_fold(end):
    assert both([{"why": [FLOAT], "how": HOW}], end)[1] == [FLOAT, looked.ENDS[end]]


def test_words_of_the_format_are_left_out():
    why = f'{SMALL}. camera의 look에 주인공만 넣고 size를 knee로 하세요. {{"by": "table"}}에 두세요'
    assert both([{"why": [why, "'cup'이(가) 화면에 안 나와요"], "how": ""}]) == (f"그림을 보고 1번 고쳐 봤어요: {SMALL} 외 1가지", [SMALL, "컵이 화면에 안 나와요"])


SHEET = {"cast": {"gran": {"kind": "adult"}, "me": {"kind": "child"}, "pup": {"kind": "dog"}}, "things": {"heap": {"kind": "build"}, "p1": {"kind": "pot"}}, "names": {"gran": "7층 할머니", "me": "나"}}


@pytest.mark.parametrize("why,shown", [
    ("gran이 me를 보지 않아요", "7층 할머니가 나를 보지 않아요"),
    ("'pup'은(는) p1에 가려요", "강아지는 냄비에 가려요"),
    ("'heap'이(가) 화면에 한 번도 나오지 않아요", "물건이 화면에 한 번도 나오지 않아요"),
    ("'extra'을(를) 알아볼 수 없어요", "컵을 알아볼 수 없어요"),
    ("gran의 feel이 안 보이고 p1의 fill이 비었고 topping이 없어요", "7층 할머니의 표정이 안 보이고 냄비의 담긴 것이 비었고 고명이 없어요"),
    ("면이 3cm쯤 떠 있고 TV가 가려요", "면이 3cm쯤 떠 있고 TV가 가려요"),
])
def test_ids_and_words_of_the_format_are_told_in_korean(why, shown):
    known = looked.names(SHEET, {"things": [{"id": "extra", "kind": "cup"}]})
    assert looked.view("", [{"why": [why], "how": HOW}], known=known) == (f"그림을 보고 1번 고쳐 봤어요: {shown}", [])


def test_values_of_the_format_and_orders_are_left_out():
    known = looked.names(SHEET)
    for why in ("gran의 feel이 angry가 아니에요", "gran을 앞으로 옮겨 주세요", "camera가 멀어요"):
        assert looked.view("", [{"why": [f"{FLOAT}. {why}"], "how": HOW}], known=known) == (f"그림을 보고 1번 고쳐 봤어요: {FLOAT}", [])


def test_an_alarm_without_a_way_to_fix_after_a_fix_is_still_a_round():
    assert both([{"why": [FLOAT], "how": HOW}, {"why": [SMALL], "how": ""}])[0].startswith("그림을 보고 2번")


def test_only_an_instruction_is_no_reason():
    """까닭을 적지 않은 판정은 방법을 까닭 자리에 적는다(doll_look.look): 그것은 보이지 않는다."""
    assert looked.view("", [{"why": [HOW[:120]], "how": HOW}]) == ("그림을 보고 1번 고쳐 봤어요", [])


def test_a_long_sentence_is_cut_and_whole_in_the_fold():
    long = "아주 " * 40 + "길어요"
    short, more = both([{"why": [long], "how": HOW}])
    assert len(short) < 90 and short.endswith("…") and more == [long]


def test_nothing_was_caught():
    assert looked.view("") == ("", []) == looked.view("", []) and looked.line([]) == ""
