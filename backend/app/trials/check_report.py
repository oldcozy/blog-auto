"""결과 확인: 결과 문구, 무신사·앱 개수 비교, 개수가 어긋날 때 보내는 메일(2026-12-02 checks.py에서 그대로 옮김).

예전 이름(`checks.summary_message`, `checks.app_counts` 등)은 checks가 다시 내보낸다.
"""

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models
from app.timeutil import kst_date as _kst_day
from app.trials import check_common
from app.trials.check_common import SYNC_MODE
from app.trials.history_match import _history_number


NOT_SEEN_SHOWN = 10  # sync 결과 메시지·메일에 번호로 보여 줄 '앱에만 있는 카드' 수
MISSING_SHOWN = 10  # incremental 결과 메시지에 번호로 보여 줄 '못 찾음' 대상 수
TAB_NAMES = ("전체", "신청", "당첨", "종료")
APP_GROUPS = {"신청": (models.TRIAL_APPLIED, "applying"),
              "당첨": (models.TRIAL_SELECTED, models.TRIAL_RECEIVED, models.TRIAL_POSTED),
              "종료": (models.TRIAL_NOT_SELECTED,)}


def app_counts(session: Session, owner_id: int | None) -> dict[str, int]:
    """무신사 탭과 같은 묶음으로 센 앱 개수(신청함 / 선정 이후 / 미선정)."""
    counts = {}
    for name, statuses in APP_GROUPS.items():
        counts[name] = session.scalar(select(func.count()).select_from(models.Trial).where(
            models.Trial.owner_id == owner_id, models.Trial.status.in_(statuses))) or 0
    counts["전체"] = sum(counts.values())
    return counts


def compare_line(musinsa: dict, app: dict) -> str:
    if not musinsa:
        return ""
    pairs = [f"{name} {musinsa.get(name, '?')}/{app.get(name, 0)}" for name in TAB_NAMES]
    same = all(musinsa.get(name) == app.get(name) for name in TAB_NAMES if name in musinsa)
    return "무신사/앱 개수: " + " · ".join(pairs) + (" (일치)" if same else " (다름)")


def _not_seen_text(rows: list[dict]) -> str:
    shown = ", ".join(f"#{r['id']}({r['history_id']})" for r in rows[:NOT_SEEN_SHOWN])
    return shown + (" 등" if len(rows) > NOT_SEEN_SHOWN else "")


def summary_message(summary: dict, found: int, note: str) -> str:
    sync = summary.get("mode") == SYNC_MODE and summary.get("read_mode") == SYNC_MODE
    if sync:
        read = summary.get("read_tabs") or {}
        parts = ["차이만 맞추기: " + (" · ".join(f"{tab} 탭 {n}장 읽음" for tab, n in read.items())
                                     if read else "다른 탭이 없어 읽지 않음")]
        parts += [f"당첨 {summary['to_selected']}", f"미당첨 {summary['to_not_selected']}"]
        labels = (("unknown", "확인 못 함"), ("unmatched", "못 맞춘 줄"), ("invalid", "형식이 틀린 줄"))
    elif summary.get("mode") == "incremental" and summary.get("win_only"):
        parts = [f"당첨 카드 정보 확인: 당첨 {summary.get('win_read', 0)}장 읽음",
                 f"후기 마감 채움 {summary.get('due_filled', 0)}", f"사진 주소 채움 {summary.get('image_filled', 0)}"]
        labels = (("unknown", "확인 못 함"), ("unmatched", "못 맞춘 줄"), ("invalid", "형식이 틀린 줄"))
    elif summary.get("mode") == "incremental":
        parts = [f"발표 완료 {summary.get('targets', 0)}개 확인", f"당첨 {summary['to_selected']}",
                 f"미당첨 {summary['to_not_selected']}", f"발표 대기 {summary.get('still_pending', 0)}"]
        missing = summary.get("missing_ids") or []
        if missing:
            shown = ", ".join(f"#{i}" for i in missing[:MISSING_SHOWN]) + (" 등" if len(missing) > MISSING_SHOWN else "")
            parts.append(f"못 찾음 {len(missing)}개({shown}, 다음 확인에서 다시 찾아요)")
        labels = (("unknown", "확인 못 함"), ("unmatched", "못 맞춘 줄"), ("invalid", "형식이 틀린 줄"))
    else:
        head = "차이만 맞추기(예전 연결기라 세 탭을 모두 읽음): " if summary.get("mode") == SYNC_MODE else ""
        parts = [f"{head}응모 내역 {found}줄 확인", f"당첨 {summary['selected']}", f"미당첨 {summary['not_selected']}"]
        labels = (("pending", "발표 전"), ("unknown", "확인 못 함"), ("unmatched", "못 맞춘 줄"), ("invalid", "형식이 틀린 줄"))
    parts += [f"{label} {summary[key]}" for key, label in labels if summary.get(key)]
    if summary.get("updated") and summary.get("mode") != "incremental":
        parts.append(f"상태 바꾼 체험단 {summary['updated']}개")
    if not summary.get("win_only"):
        if summary.get("due_filled"):
            parts.append(f"후기 마감 채움 {summary['due_filled']}")
        if summary.get("image_filled"):
            parts.append(f"사진 주소 채움 {summary['image_filled']}")
    if summary.get("fuzzy"):
        parts.append(f"제목이 닮아 앱 카드에 맞춤 {summary['fuzzy']}개")
    if summary.get("from_candidate"):
        parts.append(f"[앱에서 신청함]을 안 누른 후보 {summary['from_candidate']}개를 신청함으로 맞춤")
    if summary.get("imported"):
        parts.append(f"앱에 없던 {summary['imported']}개 가져옴")
    if summary.get("held"):
        parts.append(f"같은 날 아직 짝 없는 앱 카드가 있어 새로 만들지 않은 줄 {summary['held']}개(중복 방지)")
    if summary.get("paired"):
        parts.append(f"같은 날 남은 줄과 카드를 이어 맞춤 {summary['paired']}개")
    not_seen = summary.get("not_seen") or []
    if not_seen:
        parts.append(f"무신사에서 못 본 앱 카드 {len(not_seen)}장({_not_seen_text(not_seen)}, 자동으로 바꾸지 않음)")
    message = " · ".join(parts)
    compare = compare_line(summary.get("musinsa_counts") or {}, summary.get("app_counts") or {})
    if compare:
        message += " · " + compare
    if note:
        message += f" · Aside 메모: {note}"
    return message[:2000]


def _mismatch_key(summary: dict) -> str:
    """무신사/앱 탭 숫자가 다르면 그 차이를 나타내는 글자(같은 차이인지 비교용), 같거나 숫자가 없으면 ""."""
    musinsa, app = summary.get("musinsa_counts") or {}, summary.get("app_counts") or {}
    if not musinsa or all(musinsa.get(n) == app.get(n) for n in TAB_NAMES if n in musinsa):
        return ""
    return " ".join(f"{n}{musinsa.get(n, '?')}/{app.get(n, 0)}" for n in TAB_NAMES)


def _mismatch_mail(session: Session, check: models.TrialCheck, summary: dict) -> tuple[str, str] | None:
    """결과 확인 뒤 무신사/앱 개수가 다르면 그 계정에 메일 한 번. 같은 차이로는 하루(한국 날짜) 한 번만.
    보냈으면 summary['mismatch_mailed']에 차이를 남긴다(다음 확인이 같은 날 같은 차이면 보내지 않음)."""
    key = _mismatch_key(summary)
    if not key:
        return None
    today = _kst_day(check_common.now())
    for row in session.scalars(select(models.TrialCheck).where(
        models.TrialCheck.owner_id == check.owner_id, models.TrialCheck.id != check.id,
        models.TrialCheck.status == "done", models.TrialCheck.finished_at >= check_common.now() - timedelta(days=2),
    )):
        result = row.result if isinstance(row.result, dict) else {}
        if result.get("mismatch_mailed") == key and row.finished_at and _kst_day(row.finished_at) == today:
            return None
    summary["mismatch_mailed"] = key
    lines = [compare_line(summary.get("musinsa_counts") or {}, summary.get("app_counts") or {})]
    missing = summary.get("missing_ids") or []
    if missing:
        shown = ", ".join(f"#{i}" for i in missing[:MISSING_SHOWN]) + (" 등" if len(missing) > MISSING_SHOWN else "")
        lines.append(f"이번에 못 찾은 신청 {len(missing)}개({shown})는 다음 확인에서 다시 찾아요.")
    not_seen = summary.get("not_seen") or []
    if not_seen:
        lines.append(f"무신사 응모 내역에서 못 본 앱 카드 {len(not_seen)}장({_not_seen_text(not_seen)})은 "
                     "자동으로 바꾸지 않았어요. 중복이면 관리 명령(dedupe --pair)으로 정리해요.")
    if summary.get("mode") == SYNC_MODE:
        lines.append("차이만 맞추기로도 맞지 않았어요. 체험단 화면의 [전체 다시 맞추기]로 맞출 수 있어요"
                     "(세 탭을 끝까지 읽어 오래 걸려요).")
    else:
        lines.append("체험단 화면의 [차이만 맞추기]로 맞출 수 있어요(개수가 다른 탭만 차이만큼 읽어요). "
                     "그래도 다르면 [전체 다시 맞추기]가 보여요.")
    return "체험단 결과 확인 · 무신사와 앱의 개수가 달라요", "\n".join(lines)


def _read_tabs(items: list[Any]) -> dict[str, int]:
    """sync: 탭별로 읽어 온 줄 수(메시지 '신청 탭 2장 읽음'). 탭 순서는 무신사 화면 순서."""
    counts = {tab: 0 for tab in TAB_NAMES[1:]}
    for raw in items:
        if isinstance(raw, dict) and raw.get("tab") in counts:
            counts[raw["tab"]] += 1
    return {tab: n for tab, n in counts.items() if n}


def _not_seen(session: Session, owner_id: int | None, numbers: list[Any], items: list[Any]) -> list[dict]:
    """sync: 끝까지 읽은 탭에서 못 본 앱 신청 번호 → 그 주인의 카드(번호·trial_id). 다른 탭에서 읽어 온 번호와
    앱에 없는 번호는 뺀다. 자동으로 상태를 바꾸지 않는다(사람이 dedupe --pair로 정리)."""
    seen = {_history_number(raw) for raw in items if isinstance(raw, dict)}
    wanted = []
    for value in numbers:
        number = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
        if number.isdigit() and len(number) <= 20 and number not in seen and number not in wanted:
            wanted.append(number)
    if not wanted:
        return []
    rows = session.execute(select(models.Trial.id, models.Trial.history_id).where(
        models.Trial.owner_id == owner_id, models.Trial.history_id.in_(wanted),
    ).order_by(models.Trial.id)).all()
    return [{"id": row.id, "history_id": row.history_id} for row in rows]
