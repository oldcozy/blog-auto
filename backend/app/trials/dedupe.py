"""체험단 중복 정리(관리 명령). 인계 기록 12 3절의 중복: 앱으로 신청한 카드(체험단 번호 키)와 full 결과 확인이
응모 내역에서 다시 만든 `history-` 카드가 같은 응모인 쌍을 하나로 합친다.

    python -m app.trials.dedupe --username seul --dry-run
    python -m app.trials.dedupe --username seul --apply --expect 26

- 같은 응모: 같은 주인, 신청일(한국 날짜)이 같고 제목이 닮은 것. 앱 카드 제목은 '브랜드 + 상품명 + 색'이고
  응모 내역 제목은 무신사 상품명 그대로라(영어·모델 번호·[+4cm] 같은 꾸밈이 섞임, 2026-11-20 seul 실제 데이터)
  같은 글자를 요구하지 않는다. 응모 내역 제목을 정리(대괄호·모델 번호·용량·% 빼고 흔한 영어 단어·색을 한글로)한 뒤
  그 두 글자 묶음이 앱 카드 제목에 얼마나 들어 있는지(MIN_SCORE 이상)로 보고, 숫자는 응모 내역 쪽 숫자가 앱 카드에
  모두 있어야 한다. 그날 다른 카드보다 MARGIN 이상 앞서고 서로가 서로의 1등이어야 쌍이 된다(아니면 '애매').
  옵션은 보지 않는다(앱 카드 옵션은 '사이즈 M, 없으면 L' 같은 고르는 기준이라서).
- 자동으로 못 찾은 쌍은 사람이 확인한 뒤 `--pair <history 카드 번호>:<앱 카드 번호>`로 넣는다(제목은 안 보고 날짜만 확인).
  `--manual-only`를 붙이면 자동 쌍을 끄고 `--pair`만 합친다(자동 쌍이 틀린 짝을 같이 잡을 때, 인계 기록 17-6).
- 상태: 같으면 그대로. 앱 카드가 '신청함'이고 응모 내역이 결과(선정·미선정)를 갖고 있으면 응모 내역 상태로 바꾼다
  (무신사가 정답). 그 밖에 다르면 '상태 충돌'로 건너뛴다. 글 연결이 둘 다 다른 글이면 건너뛴다.
- 합치기: 앱 카드를 남기고 history 카드의 쓸모 있는 값(발표일·받은 날·결과 확인 시각·결과 문구·글 연결·옵션,
  응모 내역 주소는 메모에)을 비어 있는 칸에만 옮긴 뒤 history 카드를 지운다. 상품 후기가 history 카드를 가리키면 앱 카드로 옮긴다.
- 되돌리기용 기록: 지운 행 전체와 바꾸기 전 앱 카드, 옮긴 후기 번호를 JSON으로 남긴다(기본 `<UPLOAD_DIR>/_backups/`).
- --apply는 --expect N이 필수. 지금 찾은 쌍 수가 N과 다르면 아무것도 바꾸지 않고 종료 코드 1.
서버는 무신사에 접속하지 않는다(DB만 본다).
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.trials.schemas import KST, _utc

HISTORY_PREFIX = "history-"
MOVE_IF_EMPTY = ("applied_at", "announce_at", "received_at", "result_checked_at", "result_note", "post_id", "options",
                 "history_id")  # 신청 번호를 앱 카드로 옮겨 다음 결과 확인이 번호로 맞춘다(인계 기록 18)
MIN_SCORE = 0.6  # 응모 내역 제목의 두 글자 묶음 중 앱 카드 제목에 들어 있는 비율
MARGIN = 0.2  # 1등이 2등보다 이만큼은 앞서야 한다
# 앱 카드가 왼쪽 상태면 응모 내역의 오른쪽 상태로 바꿔도 된다(무신사가 정답). '신청 진행 중'은 연결기가 끊겨 결과를
# 못 받은 카드(2026-11-19 seul 알파테크 자켓 우먼: 무신사에는 신청돼 있음)라 신청일이 비어 있어 날짜와 상관없이 후보로 본다.
ADOPT = {
    models.TRIAL_APPLIED: (models.TRIAL_SELECTED, models.TRIAL_NOT_SELECTED),
    models.TRIAL_APPLYING: (models.TRIAL_APPLIED, models.TRIAL_SELECTED, models.TRIAL_NOT_SELECTED),
}

# 응모 내역 제목에 섞인 영어 → 앱 카드(한글) 표기. 흔한 옷 이름·색만(상표 이름은 넣지 않는다).
_WORDS = {
    "zipup": "집업", "zip": "집", "vneck": "브이넥", "uneck": "유넥", "u넥": "유넥", "hooded": "후드", "hoodie": "후드",
    "hood": "후드", "knit": "니트", "stripe": "스트라이프", "texture": "텍스처", "flow": "플로우", "waffle": "와플",
    "crop": "크롭", "jacket": "재킷", "자켓": "재킷", "cardigan": "가디건", "coat": "코트", "pants": "팬츠", "cap": "캡",
    "beanie": "비니", "set": "세트", "fleece": "플리스", "pdrn": "피디알엔",
    "black": "블랙", "white": "화이트", "gray": "그레이", "grey": "그레이", "ivory": "아이보리", "navy": "네이비",
    "brown": "브라운", "beige": "베이지", "charcoal": "차콜", "camel": "카멜", "khaki": "카키", "cream": "크림",
    "pink": "핑크", "melange": "멜란지", "oatmeal": "오트밀", "mint": "민트",
}
_WORD = re.compile(r"[a-z]+넥|[a-z]+", re.I)
_DROP = re.compile(
    r"\[[^\]]*\]|【[^】]*】"  # [+4.5cm] [쇼핑백증정] 같은 꾸밈
    r"|\b(?=[a-z0-9]*\d)(?=[a-z0-9]*[a-z])[a-z0-9]{4,}\b"  # 모델 번호(GO127, S26WMTPJ70, 2color)
    r"|\d+(?:\.\d+)?\s*(?:ml|g|%|매|cm)(?![a-z])",  # 용량·비율
    re.I)


@dataclass
class Plan:
    pairs: list[tuple[models.Trial, models.Trial]] = field(default_factory=list)  # (앱 카드, history 카드)
    skipped: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)  # 자동으로 못 찾은 history 카드와 가장 닮은 앱 카드(참고용)


def _day(at: datetime | None) -> date | None:
    return _utc(at).astimezone(KST).date() if at is not None else None


def _label(trial: models.Trial) -> str:
    return f"#{trial.id}({trial.source_key}, {trial.status})"


def norm_title(value: object) -> str:
    """비교용 제목: 꾸밈·모델 번호·용량을 빼고, 흔한 영어를 한글로, 글자·숫자만 남긴다."""
    text = _DROP.sub(" ", str(value or "")).replace("-", "").lower()
    text = _WORD.sub(lambda m: _WORDS.get(m.group(0).lower(), m.group(0).lower()), text)
    text = re.sub(r"zip\s*up", "집업", text)
    return re.sub(r"[^0-9a-z가-힣]", "", text)


# 숫자 비교에서 뺄 것: 괄호 안 설명((6종향)·(+실리콘 팩 브러쉬)·(3colors)), 개수·종류·색 수(2개·3종·2컬러·_3COLOR·2+1EA).
# 이런 숫자가 응모 내역 제목에만 있어 닮음이 0이 되고 같은 상품을 새 카드로 가져왔다(2026-11-26 admin '세라 바디로션 600ml (6종향)').
_LOOSE_NUMBERS = re.compile(
    r"\([^)]*\)|\[[^\]]*\]"
    r"|\d+\s*\+\s*\d+\s*(?:ea)?"
    r"|\d+\s*(?:개입|개|종|컬러|칼라|색상|색|colors?|ea|pcs|p|매입|매|입|cm|ml|g|%)(?![a-z])",
    re.I)


def _numbers(value: str) -> set[str]:
    return set(re.findall(r"\d+", value))


def _key_numbers(title: object) -> set[str]:
    """제목에서 상품을 가르는 숫자(모델·용량 단계 2000/10000 등)만."""
    return _numbers(norm_title(_LOOSE_NUMBERS.sub(" ", str(title or ""))))


def _bigrams(text: str) -> set[str]:
    return {text[i:i + 2] for i in range(len(text) - 1)}


def score(hist_title: str, app_title: str) -> float:
    """응모 내역 제목이 앱 카드 제목에 얼마나 들어 있는지(0~1). 응모 내역 쪽 상품 숫자(`_key_numbers`)가 앱 카드에 없으면 0."""
    h, a = norm_title(hist_title), norm_title(app_title)
    hb = _bigrams(h)
    if not hb or not _key_numbers(hist_title) <= _numbers(a):
        return 0.0
    return len(hb & _bigrams(a)) / len(hb)


def _check(app: models.Trial, hist: models.Trial) -> str | None:
    """쌍으로 합쳐도 되는지. 안 되면 이유."""
    if app.status != hist.status and hist.status not in ADOPT.get(app.status, ()):
        return f"상태 충돌: {_label(app)} ↔ {_label(hist)} {hist.title!r}"
    if app.post_id and hist.post_id and app.post_id != hist.post_id:
        return f"글 연결이 둘 다 달라요(글 {app.post_id} / {hist.post_id}): {_label(app)} ↔ {_label(hist)}"
    return None


def plan(session: Session, owner_id: int, manual: list[tuple[int, int]] | None = None, auto: bool = True) -> Plan:
    """합칠 쌍과 건너뛴 이유. 아무것도 바꾸지 않는다. manual은 사람이 확인한 (history 카드, 앱 카드) 번호.
    auto=False(`--manual-only`)면 제목 닮음 자동 쌍은 찾지 않고 manual만 본다(11-25 seul: 자동 쌍 #161↔#690이 다른 코트였음)."""
    rows = list(session.scalars(select(models.Trial).where(
        models.Trial.owner_id == owner_id, models.Trial.source == models.TRIAL_SOURCE_MUSINSA,
    ).order_by(models.Trial.id)))
    by_id = {t.id: t for t in rows}
    history = [t for t in rows if t.source_key.startswith(HISTORY_PREFIX)]
    apps = [t for t in rows if not t.source_key.startswith(HISTORY_PREFIX)
            and (t.applied_at is not None or t.status == models.TRIAL_APPLYING)]
    result = Plan()
    used_hist: set[int] = set()
    used_app: set[int] = set()

    for hist_id, app_id in manual or []:
        hist, app = by_id.get(hist_id), by_id.get(app_id)
        if hist is None or not hist.source_key.startswith(HISTORY_PREFIX):
            result.skipped.append(f"--pair {hist_id}:{app_id}: {hist_id}번은 이 계정의 history 카드가 아니에요")
        elif app is None or app not in apps:
            result.skipped.append(f"--pair {hist_id}:{app_id}: {app_id}번은 이 계정의 신청한 앱 카드가 아니에요")
        elif app.applied_at is not None and _day(app.applied_at) != _day(hist.applied_at):
            result.skipped.append(f"--pair {hist_id}:{app_id}: 신청일이 달라요({_day(hist.applied_at)} / {_day(app.applied_at)})")
        elif hist_id in used_hist or app_id in used_app:
            result.skipped.append(f"--pair {hist_id}:{app_id}: 이미 다른 쌍에 들어 있어요")
        elif reason := _check(app, hist):
            result.skipped.append(f"--pair {hist_id}:{app_id}: {reason}")
        else:
            result.pairs.append((app, hist))
            used_hist.add(hist_id)
            used_app.add(app_id)

    if not auto:
        return result
    free_apps = [a for a in apps if a.id not in used_app]
    scores: dict[int, list[tuple[float, models.Trial]]] = {}
    for hist in history:
        if hist.id in used_hist:
            continue
        same_day = [a for a in free_apps if a.applied_at is None or _day(a.applied_at) == _day(hist.applied_at)]
        scores[hist.id] = sorted(((score(hist.title, a.title), a) for a in same_day), key=lambda x: -x[0])

    def best_hist_for(app: models.Trial) -> tuple[float, float]:
        mine = sorted((next(s for s, a in found if a.id == app.id) for hid, found in scores.items()
                       if any(a.id == app.id for _, a in found)), reverse=True)
        return (mine[0] if mine else 0.0), (mine[1] if len(mine) > 1 else 0.0)

    for hist in history:
        found = scores.get(hist.id)
        if not found:
            continue
        top, app = found[0]
        second = found[1][0] if len(found) > 1 else 0.0
        if top < MIN_SCORE:
            if top > 0:
                result.hints.append(f"history {_label(hist)} {hist.title!r} {_day(hist.applied_at)} → 가장 닮은 앱 카드 "
                                    f"{_label(app)} {app.title!r} (닮음 {top:.2f})")
            continue
        app_top, app_second = best_hist_for(app)
        if top - second < MARGIN or app_top > top or app_second > top - MARGIN:
            others = ", ".join(f"{_label(a)} {s:.2f}" for s, a in found[:3])
            result.skipped.append(f"애매({others}): {_label(hist)} {hist.title!r} {_day(hist.applied_at)}")
            continue
        if reason := _check(app, hist):
            result.skipped.append(reason)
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
            f" | 옵션 {app.options!r} / {hist.options!r} | 신청일 {_day(app.applied_at)} | 상태 {app.status}"
            + (f" → {hist.status}(응모 내역 결과로)" if app.status != hist.status else "")
            + f" | 닮음 {score(hist.title, app.title):.2f}")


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
        if app.status != hist.status:  # plan이 허용한 경우만: 신청함 → 응모 내역의 결과
            app.status = hist.status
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
    parser.add_argument("--pair", action="append", default=[], metavar="HIST:APP",
                        help="사람이 확인한 쌍(history 카드 번호:앱 카드 번호). 여러 번 쓸 수 있다")
    parser.add_argument("--manual-only", action="store_true",
                        help="자동 쌍(제목 닮음)은 찾지 않고 --pair로 넣은 쌍만 합친다")
    args = parser.parse_args(argv)
    try:
        manual = [tuple(int(x) for x in p.split(":")) for p in args.pair]
        if any(len(m) != 2 for m in manual):
            raise ValueError
    except ValueError:
        print("오류: --pair는 'history 카드 번호:앱 카드 번호' 형식이에요(예: 438:101)", file=sys.stderr)
        return 1
    if args.manual_only and not manual:
        print("오류: --manual-only에는 --pair가 하나 이상 필요해요", file=sys.stderr)
        return 1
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
        found = plan(session, user.id, manual, auto=not args.manual_only)
        for app, hist in found.pairs:
            print("쌍: " + describe(app, hist))
        for line in found.skipped:
            print("건너뜀: " + line)
        for line in found.hints:
            print("참고(자동 쌍 아님, 맞으면 --pair로): " + line)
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
