"""체험단 중복 정리(관리 명령). 인계 기록 12 3절의 중복: 앱으로 신청한 카드(체험단 번호 키)와 full 결과 확인이
응모 내역에서 다시 만든 `history-` 카드가 같은 응모인 쌍을 하나로 합친다.

    python -m app.trials.dedupe --username seul --dry-run
    python -m app.trials.dedupe --username seul --apply --expect 26

- 같은 응모: 같은 주인, 신청일(한국 날짜)이 같고, 느슨한 제목(괄호·'체험단 N명 모집'·띄어쓰기 뺀 것)이 같고,
  옵션이 둘 다 적혀 있으면 느슨하게 같은 것. 결과 상태도 같아야 한다(다르면 '상태 충돌'로 건너뜀).
- 한쪽 카드에 후보가 둘 이상이면 '애매'로 건너뛴다. 글 연결이 둘 다 다른 글이면 건너뛴다.
- 합치기: 앱 카드를 남기고 history 카드의 쓸모 있는 값(발표일·받은 날·결과 확인 시각·결과 문구·글 연결·옵션,
  응모 내역 주소는 메모에)을 비어 있는 칸에만 옮긴 뒤 history 카드를 지운다. 상품 후기가 history 카드를 가리키면 앱 카드로 옮긴다.
- 되돌리기용 기록: 지운 행 전체와 바꾸기 전 앱 카드, 옮긴 후기 번호를 JSON으로 남긴다(기본 `<UPLOAD_DIR>/_backups/`).
- --apply는 --expect N이 필수. 지금 찾은 쌍 수가 N과 다르면 아무것도 바꾸지 않고 종료 코드 1.
서버는 무신사에 접속하지 않는다(DB만 본다).
"""

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.trials.schemas import KST, _utc, loose_title

HISTORY_PREFIX = "history-"
MOVE_IF_EMPTY = ("announce_at", "received_at", "result_checked_at", "result_note", "post_id", "options")


@dataclass
class Plan:
    pairs: list[tuple[models.Trial, models.Trial]] = field(default_factory=list)  # (앱 카드, history 카드)
    skipped: list[str] = field(default_factory=list)


def _day(at: datetime | None) -> date | None:
    return _utc(at).astimezone(KST).date() if at is not None else None


def _same_option(a: str, b: str) -> bool:
    a, b = loose_title(a), loose_title(b)
    return not a or not b or a == b


def _label(trial: models.Trial) -> str:
    return f"#{trial.id}({trial.source_key}, {trial.status})"


def plan(session: Session, owner_id: int) -> Plan:
    """합칠 쌍과 건너뛴 이유. 아무것도 바꾸지 않는다."""
    rows = list(session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
    ).order_by(models.Trial.id)))
    history = [t for t in rows if t.source_key.startswith(HISTORY_PREFIX)]
    apps = [t for t in rows if not t.source_key.startswith(HISTORY_PREFIX) and t.applied_at is not None]

    def same(app: models.Trial, hist: models.Trial) -> bool:
        return (_day(app.applied_at) == _day(hist.applied_at) and bool(loose_title(app.title))
                and loose_title(app.title) == loose_title(hist.title) and _same_option(app.options, hist.options))

    candidates = {h.id: [a for a in apps if same(a, h)] for h in history}
    claimed: dict[int, list[int]] = {}
    for hid, found in candidates.items():
        for app in found:
            claimed.setdefault(app.id, []).append(hid)
    result = Plan()
    by_id = {t.id: t for t in rows}
    for hist in history:
        found = candidates[hist.id]
        if not found:
            continue
        where = f"{hist.title!r} {_day(hist.applied_at)} 옵션 {hist.options!r}"
        if len(found) > 1:
            result.skipped.append(f"애매(앱 카드 후보 {len(found)}개: {', '.join(_label(a) for a in found)}): "
                                  f"{_label(hist)} {where}")
            continue
        app = found[0]
        if len(claimed[app.id]) > 1:
            others = ", ".join(_label(by_id[h]) for h in claimed[app.id])
            result.skipped.append(f"애매(앱 카드 {_label(app)}에 history 카드 {len(claimed[app.id])}개: {others}): {where}")
            continue
        if app.status != hist.status:
            result.skipped.append(f"상태 충돌: {_label(app)} ↔ {_label(hist)} {where}")
            continue
        if app.post_id and hist.post_id and app.post_id != hist.post_id:
            result.skipped.append(f"글 연결이 둘 다 달라요(글 {app.post_id} / {hist.post_id}): {_label(app)} ↔ {_label(hist)}")
            continue
        result.pairs.append((app, hist))
    return result


def _row(trial: models.Trial) -> dict:
    out = {}
    for column in models.Trial.__table__.columns:
        value = getattr(trial, column.key)
        out[column.key] = value.isoformat() if isinstance(value, datetime) else value
    return out


def describe(app: models.Trial, hist: models.Trial) -> str:
    return (f"앱 #{app.id}({app.source_key}) ↔ history #{hist.id}({hist.source_key}) | 제목 {app.title!r} / {hist.title!r}"
            f" | 옵션 {app.options!r} / {hist.options!r} | 신청일 {_day(app.applied_at)} | 상태 {app.status}")


def apply(session: Session, owner_id: int, found: Plan, backup_dir: Path, username: str) -> Path:
    """쌍을 합치고 되돌리기용 기록 파일 경로를 돌려준다. 기록을 먼저 쓰고 그다음 DB를 바꾼다."""
    record = {"kind": "trials-dedupe", "owner_id": owner_id, "username": username,
              "at": datetime.now(timezone.utc).isoformat(), "pairs": []}
    reviews: dict[int, list[int]] = {}
    for app, hist in found.pairs:
        moved = list(session.scalars(select(models.ProductReview.id).where(models.ProductReview.trial_id == hist.id)))
        reviews[hist.id] = moved
        record["pairs"].append({"kept_before": _row(app), "deleted": _row(hist), "moved_review_ids": moved})
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = backup_dir / f"trials-dedupe-{username}-{stamp}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    for app, hist in found.pairs:
        for name in MOVE_IF_EMPTY:
            if not getattr(app, name) and getattr(hist, name):
                setattr(app, name, getattr(hist, name))
        if hist.url and hist.url not in (app.note or ""):
            app.note = ((app.note or "").rstrip() + f"\n무신사 응모 내역: {hist.url}").strip()
        for review_id in reviews[hist.id]:
            session.get(models.ProductReview, review_id).trial_id = app.id
        session.flush()
        session.delete(hist)
    session.commit()
    return path


def default_backup_dir() -> Path:
    from app.config import get_settings
    return Path(get_settings().upload_dir) / "_backups"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.trials.dedupe",
                                     description="체험단 중복 정리: 앱 카드 ↔ history- 카드 같은 응모를 하나로 합친다")
    parser.add_argument("--username", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="쌍 목록만 보여 준다(바꾸지 않음)")
    mode.add_argument("--apply", action="store_true", help="합친다(--expect 필수)")
    parser.add_argument("--expect", type=int, help="--apply: 찾은 쌍 수가 이 값과 다르면 아무것도 하지 않는다")
    parser.add_argument("--backup-dir", help="되돌리기용 기록을 둘 폴더(기본 <UPLOAD_DIR>/_backups)")
    args = parser.parse_args(argv)
    if args.apply and args.expect is None:
        print("오류: --apply에는 --expect N(먼저 --dry-run으로 본 쌍 수)이 필요해요", file=sys.stderr)
        return 1

    from app.db import SessionLocal, init_db

    init_db()
    with SessionLocal() as session:
        user = session.scalars(select(models.User).where(models.User.username == args.username)).first()
        if user is None:
            print(f"오류: 그 아이디의 계정이 없어요: {args.username}", file=sys.stderr)
            return 1
        found = plan(session, user.id)
        for app, hist in found.pairs:
            print("쌍: " + describe(app, hist))
        for line in found.skipped:
            print("건너뜀: " + line)
        print(f"합칠 쌍 {len(found.pairs)}개 · 건너뜀 {len(found.skipped)}개")
        if args.dry_run:
            return 0
        if len(found.pairs) != args.expect:
            print(f"오류: 찾은 쌍 {len(found.pairs)}개가 --expect {args.expect}와 달라 아무것도 바꾸지 않았어요", file=sys.stderr)
            return 1
        if not found.pairs:
            print("합칠 쌍이 없어요(바꾼 것 없음)")
            return 0
        path = apply(session, user.id, found, Path(args.backup_dir) if args.backup_dir else default_backup_dir(),
                     user.username)
        print(f"{len(found.pairs)}쌍을 합쳤어요(history 카드 {len(found.pairs)}개 지움). 되돌리기용 기록: {path}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
