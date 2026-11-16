"""Aside 지시문 만들기와 결과 보고 해석.

실제 신청 클릭은 사용자가 직접 로그인한 AI 브라우저(Aside)가 한다. 우리 앱은 무엇을 어떤 옵션으로 신청할지
지시문으로 정리하고, Aside가 돌려준 한 줄 보고를 읽어 상태를 바꾼다.
"""

import re
from collections.abc import Sequence
from typing import Protocol

DEFAULT_OPTION_TEXT = "페이지에 처음 선택된 기본 옵션"

RULES = (
    '- 각 상품 페이지를 열고, 적힌 옵션을 고른 뒤 "신청" 버튼까지만 눌러.',
    "- 결제, 구매, 선물하기, 장바구니, 주소·연락처 등 개인정보 변경, 쿠폰, 구독, 알림 동의 같은 다른 버튼은 절대 누르지 마.",
    "- 원하는 옵션이 없으면 우선순위의 다음 옵션을 고르고, 다 없으면 신청하지 말고 넘어가.",
    '- 이미 신청한 상품이면 다시 신청하지 말고 "이미 신청"으로 보고해.',
    "- 로그인 화면, 본인 인증, 보안 문자(캡차)가 나오면 그 상품은 멈추고 보고해.",
    "- 무엇을 눌러야 할지 애매하면 누르지 말고 멈춘 뒤 보고해.",
    "- 끝나면 아래 형식으로 한 줄씩 보고해.",
)


class _TrialLike(Protocol):
    id: int
    title: str
    url: str
    options: str
    option_hint: str


def build_instruction(trials: Sequence[_TrialLike], default_options: str) -> str:
    """고른 체험단을 차례로 신청하라는 한국어 지시문."""
    default_options = (default_options or "").strip()
    lines = ["아래 체험단을 차례로 신청해 줘. 각 페이지는 이미 로그인된 상태야.", "규칙:", *RULES, ""]
    for number, trial in enumerate(trials, start=1):
        options = (trial.options or "").strip() or default_options or DEFAULT_OPTION_TEXT
        lines.append(f"{number}. [#{trial.id}] {_one_line(trial.title)}")
        lines.append(f"   주소: {trial.url}")
        lines.append(f"   옵션: {_one_line(options)}")
        if (trial.option_hint or "").strip():
            lines.append(f"   (페이지의 선택 항목: {_one_line(trial.option_hint)})")
    example = trials[0].id if trials else 12
    lines += [
        "",
        "보고 형식(한 줄에 하나):",
        f"#{example} 신청완료 (고른 옵션: M / 블랙)",
        f"#{example} 실패: 원하는 옵션 품절",
        f"#{example} 이미신청",
    ]
    return "\n".join(lines)


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


# 줄 앞의 번호·기호(1. - * • > 등)와 굵게 표시를 지나 "#<id>"를 찾는다
_LINE = re.compile(r"^[\s\d.)\-*•·>\[\]]*#(\d{1,9})\]?\s*[:：\-–]?\s*(.*)$")
_ALREADY = re.compile(r"이미\s*신청")
_FAIL = re.compile(r"실패|못\s*함|못했|멈춤|멈췄")
_OK = re.compile(r"신청\s*완료|완료|성공")


def scan_results(text: str) -> list[tuple[str, tuple[int, bool, str] | None]]:
    """결과 보고의 빈 줄이 아닌 줄마다 (줄, 해석 결과 또는 None).

    해석 결과: (체험단 id, 신청됐는지, 자세한 내용). 이미 신청 → 신청됨(내용에 '이미 신청'),
    실패·못함·멈춤 → 실패(내용은 이유), 신청완료·완료·성공 → 신청됨(내용은 괄호 안 등 나머지).
    """
    rows: list[tuple[str, tuple[int, bool, str] | None]] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        rows.append((line, _parse_line(line)))
    return rows


def _parse_line(line: str) -> tuple[int, bool, str] | None:
    match = _LINE.match(line.replace("*", "").replace("`", ""))
    if not match:
        return None
    trial_id, rest = int(match.group(1)), match.group(2).strip()
    if _ALREADY.search(rest):
        return trial_id, True, rest
    if fail := _FAIL.search(rest):
        return trial_id, False, rest[fail.end():].strip(" :：-–()") or rest
    if ok := _OK.search(rest):
        detail = rest[ok.end():].strip(" :：-–")
        if detail.startswith("(") and detail.endswith(")"):
            detail = detail[1:-1].strip()
        return trial_id, True, detail
    return None


def split_results(text: str) -> tuple[list[tuple[int, bool, str]], list[str]]:
    """결과 보고를 (해석한 줄들, 형식에 맞지 않는 줄들)로 나눈다. 빈 줄은 버린다."""
    rows = scan_results(text)
    return [parsed for _, parsed in rows if parsed], [line for line, parsed in rows if parsed is None]


def parse_results(text: str) -> list[tuple[int, bool, str]]:
    """결과 보고에서 해석한 줄만 (id, ok, detail)로."""
    return split_results(text)[0]
