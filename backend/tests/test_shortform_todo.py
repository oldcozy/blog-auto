"""지금 할 일과 주 버튼, 돌아가서 고치기 한 번에(이슈 #208, frontend/app/shortform/[id]/StepAction.tsx).

화면은 CI에서 그리지 않으므로 tsx의 줄을 보고, 한 번에 돌아가기의 서버 쪽은 test_shortform_step_back.py에 있다. 눌러 본 점검은 docs/tasks/shortform-ux/flow3.mjs."""

import re

from tests.test_shortform_button_names import SCREENS, flat


def source(name: str) -> str:
    return flat((SCREENS / "[id]" / name).read_text(encoding="utf-8"))


def test_the_place_of_the_main_button_is_one_value():
    """버튼 자리(띠/맨 위 칸)는 StepAction의 값 하나로 바뀐다. 다른 화면 파일은 띠를 따로 만들지 않는다."""
    assert flat('const PLACE: "dock" | "top" = "dock";') in source("StepAction.tsx")
    for path in SCREENS.rglob("*.tsx"):
        text = path.read_text(encoding="utf-8")
        if path.name != "StepAction.tsx":
            assert "const PLACE:" not in text and not re.search(r'className="dock"|stepDock', text), path.name


def test_each_step_has_one_main_button_and_only_when_a_person_can_press_it():
    """하는 중·다른 사람의 편·그만둔 편·지난 단계에는 "지금 할 일" 칸도 띠도 없다: 조건이 상태와 canEdit을 같이 본다."""
    conditions = {
        "ScriptStep.tsx": ('const reviewing = sf.status === "script_review";', "const confirmable = canEdit && reviewing;",
                          # 붙여 넣은 대본(#211)을 아직 못 채웠으면 [대본 승인] 대신 [다시 하기]: 둘은 같이 나오지 않는다
                          "{confirmable && unfilled && ( <StepAction", "{confirmable && !unfilled && ( <StepAction"),
        "VisualStep.tsx": ('const canRender = sf.status === "voice_wait" && canEdit;', "{canRender && !filling && ( <StepAction"),
        "VideoStep.tsx": ('const reviewing = sf.status === "final_review";', "const deciding = reviewing && canEdit && sf.has_video && !sf.old_video;", "{deciding ? ( <StepAction"),
    }
    for name, lines in conditions.items():
        text = source(name)
        assert text.count("<StepAction") == sum("<StepAction" in line for line in lines), name
        assert not [line for line in lines if line not in text], name
        assert 'kind="primary"' not in text.replace('<Button kind="primary" small', ""), name  # 글 칸의 [저장]은 작은 버튼
    assert 'kind={needed ? "primary"' not in source("NarrationCard.tsx")  # 목소리가 필요해도 파란 버튼은 하나
    page = source("page.tsx")
    assert page.count("ref={setDock}") == 1 and page.index("그만두기·지우기") < page.index("ref={setDock}")  # 띠는 화면 맨 끝에 있어야 어디서나 붙는다


def test_a_blocked_button_says_why_next_to_it():
    text = source("StepAction.tsx")
    assert "disabled={busy || Boolean(blocked)}" in text and '<span id="step-why">{blocked.short}</span> {way}' in text


def test_final_approval_is_not_offered_on_a_draft():
    text = source("VideoStep.tsx")
    assert text.index('draft ? { label: "고화질로 만들기"') < text.index(': { label: "최종 승인"')
    assert text.count('label: "최종 승인"') == 1
    assert "const ready = draft ? Boolean(sf.finish?.can_confirm) : (sf.finish?.can_approve ?? true);" in text


def test_final_approval_asks_first_and_the_box_ignores_a_second_tap():
    """최종 승인은 되돌리기 어렵고 띠는 늘 손가락 밑에 있다: 누르면 묻고, 상자가 열린 직후의 누름은 승인으로 받지 않는다."""
    video = source("VideoStep.tsx")
    final = video[video.index('label: "최종 승인"'):]
    assert final.index("confirm: {") < final.index("press: async () =>") and video.count("approveFinal(") == 1
    text = source("StepAction.tsx")
    assert "if (button.confirm) { since.current = performance.now(); setAsking(true); } else send();" in text
    assert "onClick={() => !settling() && send()}" in text and "onClick={send}" not in text


def test_a_draft_is_promised_only_to_episodes_that_have_one():
    """직접 올린 영상만으로 만든 편은 초안 차례가 없다(sf.finish가 비어 있다)."""
    text = source("VisualStep.tsx")
    assert text.count("저화질 초안을 먼저") == 1 and '${sf.finish ? "누르면 저화질 초안을 먼저 만들어요.' in text


def test_making_again_without_changes_is_folded_and_asks_first():
    text = source("VisualStep.tsx")
    fold = text[text.index("바꾼 것이 없어도 다시 만들고 싶을 때"):]
    assert text.count('label="그래도 다시 만들기"') == 1 and '<ConfirmButton label="그래도 다시 만들기"' in fold[:fold.index("</details>")]


def test_folded_rewrite_still_shows_what_was_typed():
    text = source("RewriteCard.tsx")
    summary = text[text.index('<details className="card"> <summary>'):]
    summary = summary[:summary.index("</summary>")]
    assert "<DraftKept draft={ownDraft} />" in summary and "<DraftKept draft={wish} />" in summary
    script = source("ScriptStep.tsx")
    assert script.index("<StepAction") < script.index("<LookCard") < script.index("{!sf.rewriting && <RewriteCard")
