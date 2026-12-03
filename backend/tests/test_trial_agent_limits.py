"""서버와 연결기(scripts/trial_agent.py)가 따로 적어 둔 상한·문구의 짝(docs/audit/refactor-2026-12-02.md 체험단 9번).

연결기 쪽 상한이 서버보다 커지면 서버(pydantic)가 요청 전체를 422로 거절한다. 422는 일시 오류가 아니라 다시 보내지 않으므로
고르기·결과 확인이 실패로 닫히고 Aside가 한 일(길게는 1시간)이 사라진다. 문구 짝이 어긋나면 로그인 풀림·프로필 없음·보안 확인을
서버가 알아보지 못한다. 결과 확인 줄 수(MAX_CHECK_ITEMS)와 시간 제한의 짝은 test_trial_after.py에 있다.
"""

import pytest

from app import agent_common
from app.trials import check_report, checks, daily, executions, picks
from tests.test_trial_agent_bridge import bridge

TOKEN = "x" * 64


def test_pick_candidate_limit_fits_server():
    assert bridge.MAX_PICK_CANDIDATES <= picks.MAX_CANDIDATES_IN
    rows = [{"event_id": str(i)} for i in range(bridge.MAX_PICK_CANDIDATES)]
    assert len(picks.ResultInput(claim_token=TOKEN, candidates=rows).candidates) == bridge.MAX_PICK_CANDIDATES
    with pytest.raises(ValueError):  # 서버 상한을 넘으면 요청 전체가 거절된다(그래서 연결기가 먼저 자른다)
        picks.ResultInput(claim_token=TOKEN, candidates=[{}] * (picks.MAX_CANDIDATES_IN + 1))


def test_scanned_id_limit_fits_server():
    assert bridge.MAX_SCANNED_IDS <= daily.MAX_SCANNED_IDS
    ids = bridge.scanned_ids([str(i) for i in range(1, daily.MAX_SCANNED_IDS + 500)])
    assert len(ids) == bridge.MAX_SCANNED_IDS  # 연결기는 자기 상한에서 자른다
    assert len(picks.ResultInput(claim_token=TOKEN, scanned_ids=ids).scanned_ids) == len(ids)
    with pytest.raises(ValueError):
        picks.ResultInput(claim_token=TOKEN, scanned_ids=["1"] * (daily.MAX_SCANNED_IDS + 1))


def test_check_not_seen_limit_fits_server():
    """결과 확인의 not_seen도 줄 수 상한(MAX_CHECK_ITEMS)으로 자른다. 서버는 같은 상한으로 받는다."""
    assert bridge.MAX_CHECK_ITEMS <= checks.MAX_ITEMS_IN
    numbers = [str(i) for i in range(bridge.MAX_CHECK_ITEMS)]
    assert len(checks.ResultInput(claim_token=TOKEN, not_seen=numbers).not_seen) == bridge.MAX_CHECK_ITEMS


def test_error_messages_fit_server_fields():
    """연결기가 실패를 알릴 때 붙이는 가장 긴 문구가 서버 칸 길이 안에 든다(넘으면 실패 보고가 422로 버려진다)."""
    longest = "PC 실행기 오류: " + bridge.launch_summary("가" * 10000)
    assert len(longest) <= picks.FailInput.model_fields["detail"].metadata[0].max_length
    assert len(longest) <= checks.FailInput.model_fields["message"].metadata[0].max_length
    assert picks.FailInput(claim_token=TOKEN, detail=longest) and checks.FailInput(claim_token=TOKEN, message=longest)
    for text in (bridge.NO_PROFILE, bridge.ORPHAN_PAUSED, "PC 실행기 오류로 중단 · 다시 누르지 않았어요: " + bridge.launch_summary("가" * 10000)):
        assert executions.StopInput(claim_token=TOKEN, detail=text)


def test_login_lost_phrase_is_recognized_by_server():
    """시작 전 점검의 '로그인 풀림' 문구: 서버는 login 칸이 없는 요청에서 이 문구(부분 문자열)로 로그인 풀림을 알아본다."""
    assert executions.PREFLIGHT_LOGIN_LOST in bridge.LOGIN_LOST
    # 다른 시작 전 점검 실패(실행 실패·답 해석 실패)는 로그인 풀림으로 읽히면 안 된다
    for other in (bridge.PREFLIGHT_RUN_FAILED, bridge.PREFLIGHT_UNREADABLE, bridge.NO_PROFILE):
        assert executions.PREFLIGHT_LOGIN_LOST not in other


def test_no_profile_phrase_matches_server():
    assert bridge.NO_PROFILE == agent_common.NO_PROFILE
    # 자동 고르기는 이 문구로 실패하면 1시간 뒤 다시 하지 않는다
    assert daily.NO_RETRY_RE.search(bridge.NO_PROFILE)


def test_challenge_pattern_matches_server():
    """보안 확인(사람인지 확인)으로 보는 낱말: 연결기와 서버가 같은 규칙을 쓴다."""
    assert bridge.CHECK_CHALLENGE_RE.pattern == checks.CHALLENGE_RE.pattern
    assert bridge.CHECK_CHALLENGE_RE.flags == checks.CHALLENGE_RE.flags


def test_tab_names_match_server():
    """무신사 응모 내역 탭 이름: 연결기 지시문이 tab_counts에 적게 하는 이름을 서버가 그대로 받는다(다른 이름은 버린다)."""
    assert ("전체", *bridge.trial_prompts.SYNC_TABS) == check_report.TAB_NAMES
    assert tuple(check_report.APP_GROUPS) == bridge.trial_prompts.SYNC_TABS
    for name in check_report.TAB_NAMES:
        assert name in bridge.trial_prompts.CHECK_SCREEN_GUIDE
    for order in (bridge.trial_prompts.CHECK_ORDER_FULL, bridge.trial_prompts.CHECK_ORDER_INCREMENTAL, bridge.trial_prompts.CHECK_ORDER_SYNC):
        assert all(f'"{name}" 탭' in order or f"{name} 탭" in order or name in order for name in bridge.trial_prompts.SYNC_TABS)
