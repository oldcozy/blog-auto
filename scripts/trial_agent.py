"""Windows 호스트의 체험단 연결기 (Python 표준 라이브러리만 사용).

- AI 고르기: 앱의 고르기 작업을 받아 Aside CLI로 무신사 체험단 목록을 훑고 취향에 맞는 후보만 돌려준다(신청하지 않음).
- 실제 신청: 앱의 신청 작업을 받아 상품마다 Aside CLI로 신청한다.
- 결과 확인: 앱의 확인 작업을 받아 Aside CLI로 무신사 체험단 응모 내역을 읽기만 하고 당첨/미당첨을 돌려준다.
- 상품 후기 등록: 사용자가 확인한 후기(/api/reviews/agent)를 받아 Aside CLI로 쇼핑몰(지금은 쿠팡)에 등록한다.
- 후기 가져오기: 쿠팡 리뷰관리의 '리뷰 쓸 수 있는 상품' 목록을 읽기만 하고 돌려준다(새 상품은 앱이 작성할 상품으로 만든다).

작업은 두 줄(lane)로 나눠 돈다(docs/tasks/aside-lanes.md). 같은 줄 안에서는 하나씩, 다른 줄끼리는 동시에.
- trials: 신청 → 고르기 → 결과 확인
- reviews: 후기 등록 → 후기 가져오기(scripts/review_jobs.py)
`serve --lane all`(기본)은 두 줄을 스레드 두 개로 같이 돌리고, 줄마다 `<state-dir>/lane-<줄>.db` 잠금을 잡는다.
앱 API·aside exec 실행·기록 같은 두 줄 공용 뼈대는 scripts/aside_common.py에 있다.
"""

import argparse
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import subprocess
import sys
import threading
import time

# 같은 폴더의 공용 뼈대·후기 작업·지시문을 보통의 import로 쓴다. `python scripts/trial_agent.py`로 띄우면 이 폴더가 이미
# sys.path 맨 앞이고, 테스트처럼 파일 경로로 불러올 때도 찾을 수 있게 넣어 둔다
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import aside_common  # noqa: E402
from aside_common import (  # noqa: E402
    NO_PROFILE, Api, AuthError, Heartbeat, _lane_state, clean, emit, find_aside, job_profile,
    claim, launch_summary, log, parse_answer, parse_last_json, post_retry, read_env, request_id, run_aside, transient,
)
import review_jobs  # noqa: E402  후기 줄(후기 담당)
import trial_prompts  # noqa: E402  체험단 Aside 지시문
from trial_prompts import (  # noqa: E402
    SYNC_MODE, check_prompt, item_prompt, login_check_prompt, pick_prompt, preflight_prompt,
)


IDLE_RETRY_START, IDLE_RETRY_MAX = 2, 10  # 대기 중 요청: 2초부터 두 배씩, 최대 10초(예전 60초는 짧은 끊김도 1분 넘게 '연결 안 됨')
IDLE_POLL = 6  # 할 일이 없을 때 다음 바퀴까지(heartbeat 간격). 서버 '연결 안 됨' 판정(executions.ONLINE_SECONDS 45초)보다 충분히 짧게
BUSY_POLL = 1  # 방금 작업을 하나 처리했으면 곧바로 다음 작업을 본다


def state_path(folder, job):
    if not re.fullmatch(r"[a-f0-9]{32}", job):
        raise ValueError("작업 번호가 올바르지 않아요")
    return folder / (job + ".json")


def save_claim(folder, job, claim_token):
    path = state_path(folder, job)
    with path.open("x", encoding="utf-8") as stream:
        os.chmod(path, 0o600)
        json.dump({"claim_token": claim_token}, stream)


def owned(api, folder, job, action, **data):
    context = json.loads(state_path(folder, job).read_text(encoding="utf-8"))
    return post_retry(api, f"{job}/{action}", {"claim_token": context["claim_token"], **data}, job)


# 읽기만 하는 작업(고르기·결과 확인·로그인 확인)의 맡은 표시. 신청 작업 파일(<32자리>.json)과 이름이 겹치지 않는다
READ_KINDS = {"pick": ("picks", "detail"), "check": ("checks", "message")}  # 종류: (API 경로, 실패 문구 칸)
READ_CLAIM_RE = re.compile(r"read-(pick|check)-(\d{1,18})")
READ_RESTARTED = "PC 실행기가 다시 켜져 멈췄어요. 다시 눌러 주세요"


def read_claim_path(folder, kind, job_id):
    if kind not in READ_KINDS:
        raise ValueError("작업 종류가 올바르지 않아요")
    return Path(folder) / f"read-{kind}-{int(job_id)}.json"


def save_read_claim(folder, kind, job_id, claim_token):
    """맡은 고르기·확인의 번호와 표시를 남긴다(연결기가 도중에 꺼지면 다음 연결기가 recover_reads로 닫는다).
    쓰지 못해도 작업은 한다(그때는 서버의 시간 초과가 정리한다). folder가 없으면 남기지 않는다."""
    if folder is None:
        return
    try:
        path = read_claim_path(folder, kind, job_id)
        with path.open("w", encoding="utf-8") as stream:
            os.chmod(path, 0o600)
            json.dump({"claim_token": claim_token}, stream)
    except (OSError, ValueError, TypeError) as exc:
        log(kind, f"{kind}-{job_id}", "맡은 표시를 남기지 못함", error=exc.__class__.__name__)


def drop_read_claim(folder, kind, job_id):
    if folder is None:
        return
    try:
        read_claim_path(folder, kind, job_id).unlink(missing_ok=True)
    except (OSError, ValueError, TypeError):
        pass  # 남아도 다음 시작 때 서버가 '이미 끝남'으로 답하고 지운다


def wait_between(api, folder, job_id):
    """앱에서 승인한 범위만큼 무작위로 기다린다. 짧게 나눠 중단 요청을 확인한다."""
    job = owned(api, folder, job_id, "check")
    seconds = random.uniform(job.get("delay_min_seconds", 5), job.get("delay_max_seconds", 10))
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if job["status"] != "running" or job["cancel_requested"]:
            break
        time.sleep(min(1, max(0, deadline - time.monotonic())))
        job = owned(api, folder, job_id, "check")
    return job


ITEM_TIMEOUT = ("4m", 240)
PREFLIGHT_TIMEOUT = ("1m", 60)
PICK_TIMEOUT = ("15m", 900)
MAX_PICK_CANDIDATES = 300  # 서버가 한 번에 받는 후보 수 상한
MAX_SCANNED_IDS = 1000  # 서버가 한 번에 받는 본 체험단 번호 수 상한(매일 소식)
RESULT_STATUSES = ("applied", "already", "failed", "skipped", "blocked", "unknown")
SUPPORTED_URL = re.compile(r"https://www\.musinsa\.com/preuser/events/[0-9]{1,18}")


def parse_timeout(value):
    """"15m"·"900s"·"1h" → (aside에 넘길 글자, 초). 1분~60분만 허용한다."""
    match = re.fullmatch(r"\s*([0-9]{1,5})\s*([smh])\s*", value or "")
    if not match:
        raise ValueError("고르기 시간 제한은 15m, 900s, 1h 같은 형식으로 적어 주세요")
    number, unit = int(match.group(1)), match.group(2)
    seconds = number * {"s": 1, "m": 60, "h": 3600}[unit]
    if not 60 <= seconds <= 3600:
        raise ValueError("고르기 시간 제한은 1분~60분 사이로 적어 주세요")
    return f"{number}{unit}", seconds


# 시작 전 점검 실패 문구 머리. 앱(routes.py·TrialStatusStrip.tsx)은 LOGIN_LOST가 있을 때만 '로그인 풀림'으로 본다
LOGIN_LOST = "Aside 무신사 로그인 풀림"
PREFLIGHT_RUN_FAILED = "시작 전 점검 실패(Aside 실행 실패)"
PREFLIGHT_UNREADABLE = "시작 전 점검 실패(Aside 답을 해석하지 못함)"


def result_from_answer(run):
    """Aside 실행 결과를 report 값으로 바꾼다. 실패·해석 불가는 unknown(다시 누르지 않음)."""
    tail = f" · Aside 세션 {run['session']}" if run.get("session") else ""
    if not run["ok"]:
        return "unknown", "", ("Aside 실행 실패 · 다시 누르지 않았어요: " + run["error"])[:1000 - len(tail)] + tail
    data = parse_answer(run["answer"])
    if not data or data.get("status") not in RESULT_STATUSES:
        return "unknown", "", ("Aside 답을 해석하지 못함 · 다시 누르지 않았어요: " + clean(run["answer"], 400))[:1000 - len(tail)] + tail
    status, evidence = data["status"], clean(data.get("evidence"), 900)
    consents = data.get("consents") if isinstance(data.get("consents"), list) else []
    parts = [f"옵션: {clean(data.get('option'), 120)}" if data.get("option") else "",
             f"AI 판단: {clean(data.get('option_reason'), 200)}" if data.get("option_reason") else "",
             f"동의: {', '.join(clean(c, 60) for c in consents if c)}" if consents else "",
             f"패널티: {clean(data.get('penalty'), 200)}" if data.get("penalty") else "",
             clean(data.get("detail"), 400)]
    if status in ("applied", "already") and not evidence:
        status = "unknown"
        parts.append("완료 근거 문구가 없어 결과 미확인으로 기록 · 다시 누르지 않았어요")
    detail = " · ".join(p for p in parts if p)
    return status, evidence, detail[:1000 - len(tail)] + tail


def announce_from_answer(run):
    """신청 답의 발표일 글자(서버가 해석한다). 없거나 실패면 None."""
    data = parse_answer(run.get("answer")) if run.get("ok") else None
    value = data.get("announce_at") if isinstance(data, dict) else None
    value = value.strip()[:40] if isinstance(value, str) else ""
    return value or None


# 막힌 답의 메모에서 보안 확인 화면을 알아보는 말(blocked_reason·challenge를 안 적은 답도). 서버 checks.CHALLENGE_RE와 같게
# (같은지는 tests/test_trial_challenge.py가 본다)
CHECK_CHALLENGE_RE = re.compile(r"cloudflare|captcha|challenge|turnstile|사람인지|보안\s*확인|로봇이\s*아닙니다|캡차|캡챠", re.I)


def classify_block(data, login_check=False):
    """Aside 답이 무신사 보안 확인(Cloudflare '사람인지 확인'·캡차)에서 멈춘 것이면 "challenge", 아니면 "".
    결과 확인·고르기·로그인 확인이 모두 이 함수로 판정한다(2026-12-02).
    - 답이 스스로 밝힘: blocked_reason이 "challenge"이거나 challenge가 true
    - 밝히지 않은 막힌 답(status "blocked", 로그인 확인은 logged_in이 true가 아님)의 메모(note·detail)에 보안 확인 낱말이 있음
    읽기에 성공한 답의 메모는 보지 않는다(메모에 '보안 확인 없이 읽음' 같은 말이 있어도 막힘이 아님)."""
    if not isinstance(data, dict):
        return ""
    if data.get("blocked_reason") == "challenge" or data.get("challenge") is True:
        return "challenge"
    stuck = data.get("status") == "blocked" or (login_check and data.get("logged_in") is not True)
    memo = " ".join(str(data.get(key) or "") for key in ("note", "detail"))
    return "challenge" if stuck and CHECK_CHALLENGE_RE.search(memo) else ""


def parse_pick_answer(answer):
    """answer 안에서 candidates 목록을 가진 마지막 JSON 객체(코드블록 허용). 못 읽으면 None."""
    return parse_last_json(answer, lambda value: isinstance(value.get("candidates"), list)
                           or value.get("blocked_reason") == "challenge")


def pick_candidate(raw):
    """서버로 보낼 후보 한 개. 주소 칸 말고는 개인정보·토큰을 지운다. 형식 검사는 서버가 한다."""
    def text(key, limit):
        value = raw.get(key)
        return value[:limit] if isinstance(value, str) else ("" if value is None else str(value)[:limit])
    return {"event_id": text("event_id", 40), "url": text("url", 300), "image_url": text("image_url", 1000),
            "title": clean(raw.get("title"), 300), "brand": clean(raw.get("brand"), 200),
            "deadline": text("deadline", 40), "reason": clean(raw.get("reason"), 500),
            "option": clean(raw.get("option"), 300), "announce_at": text("announce_at", 40)}


def scanned_ids(value):
    """Aside가 적은 본 체험단 번호: 숫자 문자열만, 중복 없이 최대 MAX_SCANNED_IDS개. 형식 검사는 서버도 한다."""
    out = {}
    for item in value if isinstance(value, list) else []:
        if isinstance(item, bool):
            continue
        text = str(item).strip() if isinstance(item, (str, int)) else ""
        if text.isascii() and text.isdigit() and len(text) <= 18:
            out[str(int(text))] = None
        if len(out) >= MAX_SCANNED_IDS:
            break
    return list(out)


def scanned_count(value):
    """Aside가 적은 훑은 체험단 수. 0~100000 정수가 아니면 None."""
    if isinstance(value, bool):
        return None
    try:
        count = int(value)
    except (TypeError, ValueError):
        return None
    return count if 0 <= count <= 100000 else None


PICK_MINUTES_PER_100 = 40  # 후보 100개당 고르기 시간(150개면 60분, 2026-11-18 사용자 결정: 오래 걸려도 처리되면 된다)
PICK_MAX_SECONDS = 3600  # 서버 정리 시간(picks.STALE_SECONDS)은 이 값 + 10분


def scaled_pick_timeout(base, max_count):
    """기본 고르기 시간 제한: 100개당 40분(150개 60분), 최대 60분, 기본값(15분)보다 짧아지지 않는다."""
    try:
        count = max(1, int(max_count or 30))
    except (TypeError, ValueError):
        count = 30
    seconds = max(base[1], min(PICK_MAX_SECONDS, -(-count * PICK_MINUTES_PER_100 * 60 // 100)))
    minutes = -(-seconds // 60)
    return (f"{minutes}m", minutes * 60)


def pick_timeout_for(pick, configured=None):
    """이 고르기의 시간 제한. 사용자가 TRIAL_AGENT_PICK_TIMEOUT(--pick-timeout)을 정했으면 그 값 그대로(1~60분),
    아니면 후보 수에 맞춘 기본값."""
    return configured if configured else scaled_pick_timeout(PICK_TIMEOUT, pick.get("max_count"))


def run_pick_job(api, pick, claim_token, aside, profile="", secrets=(), timeout=None):
    """aside exec 1회로 후보를 고른다. 실패·시간 초과·해석 실패는 고르기 실패로 기록하고 다시 실행하지 않는다."""
    pick_id = int(pick["id"])
    owner = {"claim_token": claim_token}
    job = f"pick-{pick_id}"
    if post_retry(api, f"picks/{pick_id}/check", owner, job).get("cancelled"):
        log("pick", job, "시작 전에 중단됨")
        return "cancelled"
    timeout = pick_timeout_for(pick, timeout)
    log("pick", job, "Aside로 체험단 후보 고르기", max_count=pick.get("max_count"), timeout=timeout[0])
    run = run_aside(aside, pick_prompt(pick), timeout, profile, secrets)
    tail = f" · Aside 세션 {run['session']}" if run.get("session") else ""
    if not run["ok"]:
        post_retry(api, f"picks/{pick_id}/fail", {**owner, "session_id": run.get("session", ""),
                                                 "detail": ("Aside 실행 실패: " + run["error"])[:1800] + tail}, job)
        log("pick", job, "Aside 실행 실패")
        return "failed"
    data = parse_pick_answer(run["answer"])
    if data is None:
        post_retry(api, f"picks/{pick_id}/fail", {**owner, "session_id": run.get("session", ""),
                                                 "detail": ("Aside 답을 해석하지 못함: " + clean(run["answer"], 400))[:1800] + tail}, job)
        log("pick", job, "Aside 답 해석 실패")
        return "failed"
    if classify_block(data) == "challenge":
        # 보안 확인 화면은 로그인 풀림이 아니다. 우회하지 않고 멈춘 것을 서버에 알린다(결과 확인과 같은 방식)
        post_retry(api, f"picks/{pick_id}/fail", {**owner, "session_id": run.get("session", ""), "challenge": True,
                                                 "detail": ("무신사 보안 확인(사람인지 확인)에서 멈춤: "
                                                            + clean(data.get("note"), 400))[:1800] + tail}, job)
        log("pick", job, "무신사 보안 확인(사람인지 확인)에서 멈춤")
        return "failed"
    candidates = [pick_candidate(c) for c in data["candidates"] if isinstance(c, dict)][:MAX_PICK_CANDIDATES]
    result = post_retry(api, f"picks/{pick_id}/result", {**owner, "candidates": candidates, "session_id": run.get("session", ""),
                                                         "note": clean(data.get("note"), 500),
                                                         "scanned": scanned_count(data.get("scanned")),
                                                         "scanned_ids": scanned_ids(data.get("scanned_ids")),
                                                         **({"logged_in": data["logged_in"]}
                                                            if isinstance(data.get("logged_in"), bool) else {})}, job)
    if not result.get("accepted"):
        log("pick", job, "앱에서 중단해 결과를 저장하지 않음")
        return "cancelled"
    if (result.get("pick") or {}).get("status") == "failed":
        log("pick", job, "읽은 것이 없어 서버가 실패로 닫음")
        return "failed"
    log("pick", job, "후보 저장", count=len(candidates))
    return "done"


# ------------------------------------------------------------ 결과 확인(읽기만)

CHECK_TIMEOUT = ("25m", 1500)  # incremental
CHECK_FULL_TIMEOUT = ("40m", 2400)  # full은 세 탭을 끝까지(빈 계정 처음 가져오기 210장). 서버는 50분이 지나면 실패로 정리
CHECK_RESULTS = ("selected", "not_selected", "pending", "unknown")
MAX_CHECK_ITEMS = 1000  # 서버가 한 번에 받는 줄 수 상한(checks.py MAX_ITEMS_IN과 같게)


def parse_check_answer(answer):
    """answer 안에서 items 목록이나 blocked 상태를 가진 마지막 JSON 객체(코드블록 허용). 못 읽으면 None."""
    return parse_last_json(answer, lambda value: isinstance(value.get("items"), list) or value.get("status") == "blocked"
                           or value.get("blocked_reason") == "challenge")


def check_item(raw):
    """서버로 보낼 줄 하나. 개인정보·토큰을 지운다. 맞추기는 서버가 한다."""
    trial_id = raw.get("trial_id")
    item = {"event_id": str(raw.get("event_id") or "")[:40], "title": clean(raw.get("title"), 300),
            "result": raw.get("result") if raw.get("result") in CHECK_RESULTS else "unknown",
            "note": clean(raw.get("note"), 300)}
    for key, size in (("announce_at", 20), ("review_due", 40), ("applied_date", 20), ("option", 200), ("tab", 10)):
        value = clean(raw.get(key), size)
        if value:
            item[key] = value
    image = raw.get("image_url")
    if isinstance(image, str) and re.fullmatch(r"https://[\w.-]+/\S{1,980}", image.strip()):
        item["image_url"] = image.strip()  # 상품 이미지 주소(개인정보 아님). 서버가 goods_img 형식만 쓴다
    history = str(raw.get("history_id") or "").strip()
    if history.isdigit() and len(history) <= 20:
        item["history_id"] = history
    if isinstance(trial_id, int) and not isinstance(trial_id, bool):
        item["trial_id"] = trial_id
    return item


def run_check_job(api, check, claim_token, aside, profile="", secrets=(), timeout=None):
    """aside exec 1회로 응모 내역을 읽는다. 실패·막힘·해석 실패는 확인 실패로 기록하고 다시 실행하지 않는다."""
    check_id = int(check["id"])
    owner = {"claim_token": claim_token}
    job = f"check-{check_id}"
    if post_retry(api, f"checks/{check_id}/check", owner, job).get("cancelled"):
        log("check", job, "시작 전에 중단됨")
        return "cancelled"
    if check.get("mode") == "login":
        return run_login_check(api, check_id, owner, aside, profile, secrets)
    log("check", job, "Aside로 체험단 응모 내역 확인(읽기만)", trials=len(check.get("trials") or []))
    if timeout is None:
        timeout = CHECK_TIMEOUT if check.get("mode") == "incremental" else CHECK_FULL_TIMEOUT
    run = run_aside(aside, check_prompt(check), timeout, profile, secrets)
    tail = f" · Aside 세션 {run['session']}" if run.get("session") else ""

    def fail(message, login=None, challenge=False):
        body = {**owner, "session_id": run.get("session", ""), "message": message[:1800] + tail}
        if login is not None:
            body["login"] = login
        if challenge:
            body["challenge"] = True
        post_retry(api, f"checks/{check_id}/fail", body, job)
        return "failed"
    if not run["ok"]:
        log("check", job, "Aside 실행 실패")
        return fail("Aside 실행 실패: " + run["error"])
    data = parse_check_answer(run["answer"])
    if data is None:
        log("check", job, "Aside 답 해석 실패")
        return fail("Aside 답을 해석하지 못함: " + clean(run["answer"], 400))
    note = clean(data.get("note"), 400)
    if classify_block(data) == "challenge":
        # 보안 확인 화면은 로그인 풀림이 아니다(로그인 상태를 바꾸지 않음). 우회하지 않고 사용자가 직접 누르게 안내
        log("check", job, "무신사 보안 확인(사람인지 확인)에서 멈춤")
        return fail("무신사 보안 확인(사람인지 확인)에서 멈춤: " + note, challenge=True)
    if data.get("status") == "blocked":
        log("check", job, "로그인·인증 화면 등으로 멈춤")
        return fail("응모 내역을 읽지 못함(로그인·인증 확인 필요): " + note, login=False)
    items = [check_item(i) for i in data.get("items") or [] if isinstance(i, dict)][:MAX_CHECK_ITEMS]
    tabs = data.get("tab_counts") if isinstance(data.get("tab_counts"), dict) else {}
    tab_counts = {k: v for k, v in tabs.items() if k in ("전체", "신청", "당첨", "종료") and isinstance(v, int) and v >= 0}
    body = {**owner, "items": items, "session_id": run.get("session", ""), "message": clean(data.get("note"), 500),
            "tab_counts": tab_counts}
    if check.get("mode") == SYNC_MODE:
        # 차이만 읽었다고 알린다(서버는 이때 '그날 남은 것끼리 잇기'를 하지 않는다). 못 본 앱 번호는 숫자만
        body["read_mode"] = SYNC_MODE
        raw = data.get("not_seen") if isinstance(data.get("not_seen"), list) else []
        numbers = (str(v).strip() for v in raw if isinstance(v, (str, int)) and not isinstance(v, bool))
        body["not_seen"] = [n for n in numbers if n.isdigit() and len(n) <= 20][:MAX_CHECK_ITEMS]
    result = post_retry(api, f"checks/{check_id}/result", body, job)
    if not result.get("accepted"):
        log("check", job, "앱에서 중단해 결과를 반영하지 않음")
        return "cancelled"
    if (result.get("check") or {}).get("status") == "failed":
        log("check", job, "읽은 것이 없어 서버가 실패로 닫음")
        return "failed"
    log("check", job, "결과 반영", count=len(items))
    return "done"


LOGIN_CHECK_TIMEOUT = ("2m", 120)


def run_login_check(api, check_id, owner, aside, profile="", secrets=()):
    """로그인 확인 작업(1회). logged_in true/false는 result로, Aside 실행 실패·답 해석 실패는 fail(로그인 판단 없음)."""
    job = f"check-{check_id}"
    log("login", job, "Aside로 무신사 로그인 확인(읽기만)")
    run = run_aside(aside, login_check_prompt(), LOGIN_CHECK_TIMEOUT, profile, secrets)
    tail = f" · Aside 세션 {run['session']}" if run.get("session") else ""
    answer = parse_answer(run["answer"]) if run["ok"] else None
    logged_in = answer.get("logged_in") if isinstance(answer, dict) else None
    if classify_block(answer, login_check=True) == "challenge":
        # 아직 보안 확인 화면: 로그인 풀림이 아니다(서버는 로그인 상태를 바꾸지 않고 메일도 보내지 않음)
        post_retry(api, f"checks/{check_id}/fail", {**owner, "session_id": run.get("session", ""), "challenge": True,
                                                   "message": ("보안 확인 화면에서 멈춤: " + clean(answer.get("detail"), 300))[:1500] + tail}, job)
        log("login", job, "무신사 보안 확인(사람인지 확인)에서 멈춤")
        return "failed"
    if not run["ok"] or not isinstance(logged_in, bool):
        reason = run["error"] if not run["ok"] else "Aside 답을 해석하지 못함: " + clean(run["answer"], 300)
        post_retry(api, f"checks/{check_id}/fail", {**owner, "session_id": run.get("session", ""),
                                                   "message": (reason[:1500] + tail)}, job)
        log("login", job, "로그인 확인 실패(판단 못 함)")
        return "failed"
    post_retry(api, f"checks/{check_id}/result", {**owner, "items": [], "logged_in": logged_in,
                                                 "session_id": run.get("session", ""),
                                                 "message": clean(answer.get("detail"), 300)}, job)
    log("login", job, "로그인 확인 끝", logged_in=logged_in)
    return "done"


def serve_check(api, aside, folder=None):
    """확인 작업이 있으면 하나 처리한다. 읽기만 하는 작업이라 오류가 나도 연결기를 멈추지 않고 실패로 기록한다.

    Aside는 작업 주인의 프로필(claim 응답 aside_profile)로만 실행한다. 없으면 실행하지 않고 실패로 기록한다.
    folder(상태 폴더)가 있으면 맡은 표시를 남겼다가 끝나면 지운다(도중에 꺼지면 recover_reads가 닫는다).
    """
    claimed = claim(api, "checks/claim")
    check = claimed.get("check") if isinstance(claimed, dict) else None
    if not check:
        return False
    claim_token = claimed["claim_token"]
    job = f"check-{check.get('id')}"
    secrets = (getattr(api, "token", ""), claim_token)
    save_read_claim(folder, "check", check.get("id"), claim_token)
    profile = job_profile(claimed)
    if not profile:
        log("check", job, "Aside 프로필 없음 · 실행하지 않음")
        post_retry(api, f"checks/{int(check['id'])}/fail", {"claim_token": claim_token, "message": NO_PROFILE}, job)
        drop_read_claim(folder, "check", check.get("id"))
        return True
    try:
        with Heartbeat(api):
            run_check_job(api, check, claim_token, aside, profile, secrets)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        summary = launch_summary(exc, secrets)
        try:
            post_retry(api, f"checks/{int(check['id'])}/fail",
                       {"claim_token": claim_token, "message": "PC 실행기 오류: " + summary}, job)
        except Exception:
            pass  # 기록하지 못하면 서버가 50분 뒤 실패로 정리한다.
        log("check", job, "결과 확인 오류", error=summary)
        if isinstance(exc, AuthError):
            raise  # 표시는 남는다(연결기가 끝난다 → 다음 연결기가 닫는다)
    # 끝났거나 오류를 처리했을 때만 지운다. Ctrl+C·인증 오류로 연결기가 끝나면 남겨서 다음 연결기가 닫게 한다
    drop_read_claim(folder, "check", check.get("id"))
    return True


LANES = ("trials", "reviews")
LANE_RESTART_DELAY = 30  # --lane all: 한 줄이 예상 못 한 오류로 멈추면 그 줄만 이만큼 쉬고 다시 시작


def report_once(api, folder, job_id, fields):
    """응답이 유실되면 같은 결과만 다시 보낸다(owned의 재전송). Aside는 다시 실행하지 않는다."""
    return owned(api, folder, job_id, "report", **fields)


def run_aside_job(api, folder, job_id, execution, aside, profile="", secrets=()):
    """상품마다 aside exec 1회. blocked/unknown·실행 실패는 전체 중단하고 재시도하지 않는다."""
    items = execution.get("items") or []
    first = next((i for i in items if i.get("status") == "pending"), None)
    if first is None or not SUPPORTED_URL.fullmatch(first.get("url", "")):
        owned(api, folder, job_id, "preflight-failed", detail="시작할 무신사 체험단 상품이 없어요")
        return "preflight_failed"
    log("preflight", job_id, "Aside로 로그인 상태 확인")
    check = run_aside(aside, preflight_prompt(first["url"]), PREFLIGHT_TIMEOUT, profile, secrets)
    answer = parse_answer(check["answer"]) if check["ok"] else None
    if not answer or answer.get("logged_in") is not True:
        # 이유를 나눈다(T4). 앱의 '로그인 풀림' 안내는 LOGIN_LOST 문구(logged_in=false)일 때만 뜬다
        if not check["ok"]:
            head, reason = PREFLIGHT_RUN_FAILED, check["error"]
        elif answer is not None and answer.get("logged_in") is False:
            head, reason = LOGIN_LOST, clean(answer.get("detail"), 300)
        else:
            head, reason = PREFLIGHT_UNREADABLE, clean(check["answer"], 300)
        tail = f" · Aside 세션 {check['session']}" if check["session"] else ""
        owned(api, folder, job_id, "preflight-failed", detail=(head + ": " + (reason or "이유 없음"))[:900] + tail,
              login=False if head == LOGIN_LOST else None)
        log("preflight", job_id, head + " · 상품은 대기 유지")
        return "preflight_failed"
    while True:
        # 같은 번호로 재시도·다음 주소: 대답을 잃은 next를 다시 보내도 서버가 그 상품을 다시 준다(409로 멈추지 않음)
        received = owned(api, folder, job_id, "next", request_id=request_id())
        item, policy = received.get("item"), received.get("policy") or {}
        if not item:
            status = received.get("execution", {}).get("status", "")
            log("done", job_id, "처리할 상품 없음", status=status)
            return status
        trial_id = item["trial_id"]
        state = owned(api, folder, job_id, "check")
        if state.get("cancel_requested"):
            # 아직 아무것도 누르지 않았으므로 건너뜀으로 기록한다. 서버가 남은 상품을 중단한다.
            owned(api, folder, job_id, "report", trial_id=trial_id, status="skipped", evidence="",
                  detail="중단 요청으로 신청하지 않았어요")
            log("cancelled", job_id, "중단 요청으로 멈춤")
            return "cancelled"
        if state.get("status") != "running":
            log("stopped", job_id, "신청 직전 상태가 바뀌어 멈춤", status=state.get("status"))
            return state.get("status", "")
        announce = None
        if not SUPPORTED_URL.fullmatch(item.get("url", "")):
            status, evidence, detail = "blocked", "", "무신사 체험단 주소가 아니어서 열지 않았어요"
        else:
            log("apply", job_id, "Aside로 상품 신청", trial_id=trial_id)
            run = run_aside(aside, item_prompt(item, policy), ITEM_TIMEOUT, profile, secrets)
            status, evidence, detail = result_from_answer(run)
            announce = announce_from_answer(run)
        fields = {"trial_id": trial_id, "status": status, "evidence": evidence, "detail": detail}
        if announce:
            fields["announce_at"] = announce
        job = report_once(api, folder, job_id, fields)
        log("report", job_id, "결과 기록", trial_id=trial_id, status=status)
        if status in ("blocked", "unknown"):
            owned(api, folder, job_id, "pause", detail=f"#{trial_id} {status}: {detail}"[:6000])
            return "needs_review"
        if job.get("status") != "running":
            return job.get("status", "")
        job = wait_between(api, folder, job_id)
        if job.get("status") != "running":
            return job.get("status", "")


def serve_pick(api, aside, timeout, folder=None):
    """고르기 작업이 있으면 하나 처리한다. 신청이 없는 작업이라 오류가 나도 연결기를 멈추지 않고 실패로 기록한다.

    Aside는 작업 주인의 프로필(claim 응답 aside_profile)로만 실행한다. 없으면 실행하지 않고 실패로 기록한다.
    folder(상태 폴더)가 있으면 맡은 표시를 남겼다가 끝나면 지운다(도중에 꺼지면 recover_reads가 닫는다).
    """
    claimed = claim(api, "picks/claim")
    pick = claimed.get("pick")
    if not pick:
        return False
    claim_token = claimed["claim_token"]
    secrets = (getattr(api, "token", ""), claim_token)
    save_read_claim(folder, "pick", pick.get("id"), claim_token)
    profile = job_profile(claimed)
    if not profile:
        log("pick", f"pick-{pick.get('id')}", "Aside 프로필 없음 · 실행하지 않음")
        post_retry(api, f"picks/{int(pick['id'])}/fail", {"claim_token": claim_token, "detail": NO_PROFILE},
                   f"pick-{pick.get('id')}")
        drop_read_claim(folder, "pick", pick.get("id"))
        return True
    try:
        with Heartbeat(api):
            run_pick_job(api, pick, claim_token, aside, profile, secrets, timeout)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        summary = launch_summary(exc, secrets)
        try:
            post_retry(api, f"picks/{int(pick['id'])}/fail", {"claim_token": claim_token, "detail": "PC 실행기 오류: " + summary},
                       f"pick-{pick.get('id')}")
        except Exception:
            pass  # 기록하지 못하면 서버가 60분 뒤 실패로 정리한다.
        log("pick", f"pick-{pick.get('id')}", "고르기 오류", error=summary)
        if isinstance(exc, AuthError):
            raise  # 표시는 남는다(연결기가 끝난다 → 다음 연결기가 닫는다)
    # 끝났거나 오류를 처리했을 때만 지운다. Ctrl+C·인증 오류로 연결기가 끝나면 남겨서 다음 연결기가 닫게 한다
    drop_read_claim(folder, "pick", pick.get("id"))
    return True


def serve_job(api, folder, job, claim_token, aside, profile, pending_pauses):
    """신청 작업 1개. 재시도해도 실패하면 그 작업만 멈추고(이미 누른 신청은 다시 누르지 않음) 연결기는 계속 돈다.

    profile은 작업 주인의 Aside 프로필(claim 응답). 비어 있으면 Aside를 실행하지 않고 시작 전 점검 실패로 닫는다.
    """
    job_id = job["id"]
    secrets = (getattr(api, "token", ""), claim_token)
    if not profile:
        log("error", job_id, "Aside 프로필 없음 · 실행하지 않음")
        save_claim(folder, job_id, claim_token)
        try:
            owned(api, folder, job_id, "preflight-failed", detail=NO_PROFILE)
        except Exception as exc:
            if transient(exc):
                pending_pauses[job_id] = NO_PROFILE
            elif isinstance(exc, AuthError):
                raise
        return
    try:
        save_claim(folder, job_id, claim_token)
        with Heartbeat(api):
            run_aside_job(api, folder, job_id, job, aside, profile, secrets)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        summary = launch_summary(exc, secrets)
        detail = "PC 실행기 오류로 중단 · 다시 누르지 않았어요: " + summary
        log("error", job_id, "작업 처리 중 오류 · 이 작업만 멈춤", error=summary)
        try:
            owned(api, folder, job_id, "pause", detail=detail[:6000])
        except Exception as pause_exc:
            if transient(pause_exc):
                pending_pauses[job_id] = detail[:6000]  # 연결이 돌아오면 다시 멈춤 요청을 보낸다.
        if isinstance(exc, AuthError):
            raise


def flush_pauses(api, folder, pending_pauses):
    """연결 오류로 보내지 못한 멈춤 요청을 다시 보낸다(같은 요청이라 안전하다)."""
    for job_id, detail in list(pending_pauses.items()):
        try:
            owned(api, folder, job_id, "pause", detail=detail)
        except Exception as exc:
            if transient(exc):
                return
        pending_pauses.pop(job_id, None)
        log("error", job_id, "미뤄 둔 멈춤 요청을 보냄")


ORPHAN_PAUSED = ("PC 실행기가 다시 켜져 진행 중이던 신청을 멈췄어요 · 이미 누른 상품은 다시 누르지 않았어요. "
                 "남은 상품은 '이어서 신청'으로 진행해 주세요")


def recover_orphans(api, folder):
    """지난 연결기가 신청 작업 도중 꺼졌으면(작업 스케줄러 멈춤·재부팅·충돌) 그 작업은 앱에 '진행 중'으로 남아 체험단 줄을 막는다
    (2026-11-19 서버 seul 52d514…: 재시작한 연결기가 이어받지 못함). 줄 잠금을 잡은 뒤 한 번, 저장해 둔 맡은 작업(<작업>.json)을
    확인해 아직 진행 중이면 멈춤(needs_review)으로 돌린다. 자동으로 이어서 누르지 않는다: 꺼질 때 Aside가 누르던 상품은 눌렸는지
    알 수 없다(앱의 '이어서 신청'이 그 상품을 '확인 필요'로 두고 남은 상품만 다시 받는다). 끝난 작업의 파일은 지운다."""
    for path in sorted(Path(folder).glob("*.json")):
        job_id = path.stem
        if not re.fullmatch(r"[a-f0-9]{32}", job_id):
            continue
        try:
            job = owned(api, folder, job_id, "check")
        except Exception as exc:
            if transient(exc) or isinstance(exc, AuthError):
                raise  # 연결이 돌아오면 다시 한다
            # 다른 실행기가 맡음(409)·없는 작업(404)·깨진 파일: 이 연결기가 할 일이 없다
            path.unlink(missing_ok=True)
            continue
        if isinstance(job, dict) and job.get("status") in ("starting", "running"):
            owned(api, folder, job_id, "pause", detail=ORPHAN_PAUSED)
            log("recover", job_id, "지난 연결기가 하던 신청 작업을 멈춤(다시 누르지 않음)", status=job.get("status"))
        path.unlink(missing_ok=True)


def recover_reads(api, folder):
    """지난 연결기가 고르기·결과 확인·로그인 확인 도중 꺼졌으면 그 작업은 앱에 '진행 중'으로 남아 서버의 시간 초과
    (고르기 70분·확인 50분)까지 체험단 줄을 막는다. 줄 잠금을 잡은 뒤 한 번, 남아 있는 맡은 표시(read-<종류>-<번호>.json)마다
    서버에 실패로 알린다. 읽기만 하는 작업이라 닫아도 안전하고, 이미 끝난 작업이면 서버가 아무것도 바꾸지 않는다.
    다시 실행하지는 않는다(수동은 사용자가 다시 누르고, 자동은 서버 규칙대로 다시 만들어진다)."""
    for path in sorted(Path(folder).glob("read-*.json")):
        match = READ_CLAIM_RE.fullmatch(path.stem)
        if not match:
            continue
        kind, job_id = match.group(1), int(match.group(2))
        route, field = READ_KINDS[kind]
        job = f"{kind}-{job_id}"
        try:
            token = json.loads(path.read_text(encoding="utf-8"))["claim_token"]
            # restarted: 자동 결과 확인이면 서버가 한 번 바로 다시 만든다(고르기는 이 칸을 쓰지 않는다: 1시간 뒤 한 번 다시)
            post_retry(api, f"{route}/{job_id}/fail", {"claim_token": token, field: READ_RESTARTED, "restarted": True}, job)
            log("recover", job, "지난 연결기가 하던 읽기 작업을 실패로 닫음")
        except Exception as exc:
            if transient(exc) or isinstance(exc, AuthError):
                raise  # 연결이 돌아오면 다시 한다
            # 다른 실행기가 맡음(409)·없는 작업(404)·깨진 파일: 이 연결기가 할 일이 없다
        path.unlink(missing_ok=True)


def lane_step(lane, api, folder, aside, pick_timeout, pending_pauses):
    """줄 하나의 한 바퀴. 줄 안에서는 하나씩, 정해진 순서대로. 작업을 하나 처리했으면 True."""
    if lane == "trials":
        if pending_pauses:
            flush_pauses(api, folder, pending_pauses)
        claimed = claim(api, "claim")
        job = claimed.get("execution")
        # 순서: 신청 → 고르기(수동 → 매일) → 결과 확인
        if job:
            serve_job(api, folder, job, claimed["claim_token"], aside, job_profile(claimed), pending_pauses)
            return True
        # 결과 확인은 다른 작업이 없을 때만
        return bool(serve_pick(api, aside, pick_timeout, folder) or serve_check(api, aside, folder))
    # 순서: 후기 등록 → 후기 가져오기(후기 담당 scripts/review_jobs.py)
    return bool(review_jobs.serve_review(api, aside, folder) or review_jobs.serve_sync(api, aside))


def run_lane(api, lane, folder, aside, pick_timeout, pending_pauses=None, stop=None):
    """줄 하나를 계속 돈다. 대기 중 요청의 일시적 오류는 이 줄만 간격을 늘려 다시 시도하고, 다른 오류는 올린다."""
    _lane_state.lane = lane
    pending_pauses = {} if pending_pauses is None else pending_pauses  # 줄마다 따로(신청 작업 멈춤 요청)
    delay = 0
    recovered = lane != "trials"
    while stop is None or not stop.is_set():  # --lane all: 다른 줄이 치명 오류로 끝나면 이 줄도 멈춘다
        try:
            api.post("heartbeat", {"protocol_version": 2})
            if not recovered:
                recover_orphans(api, folder)
                recover_reads(api, folder)
                recovered = True
            worked = lane_step(lane, api, folder, aside, pick_timeout, pending_pauses)
        except Exception as exc:
            # 대기 중 요청(heartbeat·claim·picks claim)의 일시적 오류는 간격을 늘려 다시 시도한다.
            # 401/403 같은 다른 오류는 그대로 올린다.
            if not transient(exc):
                raise
            delay = min(IDLE_RETRY_MAX, delay * 2 if delay else IDLE_RETRY_START)
            log("bridge", "", "앱 연결 오류 · 잠시 뒤 다시 연결", wait_seconds=delay,
                error=launch_summary(exc, (getattr(api, "token", ""),))[:300])
            time.sleep(delay)
            continue
        if delay:
            log("bridge", "", "앱 연결 회복")
        delay = 0
        time.sleep(BUSY_POLL if worked else IDLE_POLL)


def run_lanes(api, lanes, folder, aside, pick_timeout):
    """줄마다 스레드 하나. 인증 오류(401/403)·Ctrl+C 같은 치명 오류는 프로세스를 끝내고(종료 코드 유지),
    그 밖의 예상 못 한 오류는 그 줄만 잠시 쉬었다가 다시 시작한다(다른 줄은 계속).

    줄 스레드가 어떤 이유로든 끝나면 프로세스도 끝낸다(오류 처리 중에 난 오류 포함 → 종료 코드 1, 실행기가 다시 켠다).
    스레드만 조용히 죽고 프로세스가 남으면 다시 켜 줄 것이 없다(2026-12-02 서버)."""
    fatal, done = [], threading.Event()

    def target(lane):
        _lane_state.lane = lane
        pending_pauses = {}
        try:
            while not done.is_set():
                try:
                    run_lane(api, lane, folder, aside, pick_timeout, pending_pauses, done)
                    return
                except AuthError as exc:
                    fatal.append(exc)
                    return
                except Exception as exc:
                    log("bridge", "", "이 줄에서 오류 · 잠시 뒤 이 줄만 다시 시작", wait_seconds=LANE_RESTART_DELAY,
                        error=launch_summary(exc, (getattr(api, "token", ""),))[:300])
                    time.sleep(LANE_RESTART_DELAY)
        except BaseException as exc:  # KeyboardInterrupt·SystemExit, 위 오류 처리 중에 난 오류
            fatal.append(exc)
        finally:
            done.set()

    threads = [threading.Thread(target=target, args=(lane,), name=f"lane-{lane}", daemon=True) for lane in lanes]
    try:
        for thread in threads:
            thread.start()
        while not done.wait(0.5):
            pass
    finally:
        done.set()  # Ctrl+C로 이 반복이 끝나도 다른 줄이 다음 바퀴를 돌지 않게
    if fatal:
        raise fatal[0]
    raise RuntimeError("줄 스레드가 예기치 않게 끝났어요")


def lock_lane(folder, lane):
    """줄마다 잠금(<state-dir>/lane-<줄>.db). 같은 줄을 맡은 실행기가 이미 있으면 오류로 끝낸다."""
    lock = sqlite3.connect(Path(folder) / f"lane-{lane}.db", timeout=1, isolation_level=None)
    try:
        lock.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        lock.close()
        raise RuntimeError(f"이미 같은 줄({lane})을 맡은 PC 실행기가 실행 중이에요") from None
    return lock


LANE_LABELS = {"trials": "체험단 신청·고르기·결과 확인", "reviews": "후기 등록·후기 가져오기"}
PID_DIR_NAME = "infra-deploy"
PID_FILE_NAME = "sseobom-agent.pid"


def write_pid_file():
    """자기 PID를 %ProgramData%\\infra-deploy\\sseobom-agent.pid에 쓴다(숫자만, 시작할 때마다 덮어씀).

    자동 배포(infra 저장소)가 연결기를 껐다 켠 뒤 새 연결기가 떴는지 이 파일로 확인한다.
    그 폴더가 이미 있을 때만 쓴다(서버 노트북에만 있다. 개발 PC에서는 아무 일도 안 한다). 폴더를 만들지 않고,
    꺼질 때 지우지도 않는다. 쓰지 못해도 연결기는 계속 돈다.
    줄을 나눠 연결기를 둘 띄우면(--lane trials, --lane reviews 따로) 둘이 같은 파일을 덮어써서 나중에 뜬 쪽만
    남는다. 지금 서버는 --lane all 하나로 돈다.
    """
    base = os.environ.get("ProgramData")
    if not base:
        return
    folder = Path(base) / PID_DIR_NAME
    if not folder.is_dir():
        return
    target = folder / PID_FILE_NAME
    temp = folder / f"{PID_FILE_NAME}.{os.getpid()}.tmp"
    try:
        temp.write_text(str(os.getpid()), encoding="ascii")
        os.replace(temp, target)
    except OSError as error:
        emit({"stage": "bridge", "message": f"PID 파일을 쓰지 못했어요({target}): {error.__class__.__name__}"})
        try:
            temp.unlink()
        except OSError:
            pass


def serve(api, args, folder):
    lane = getattr(args, "lane", "") or "all"
    if lane not in ("all", *LANES):
        raise ValueError("--lane은 all, trials, reviews 중 하나여야 해요")
    aside = find_aside(getattr(args, "aside", "") or "")
    # 정하지 않았으면 None(후보 수에 맞춘 기본값, pick_timeout_for)
    pick_timeout = parse_timeout(args.pick_timeout) if getattr(args, "pick_timeout", "") else None
    lanes = LANES if lane == "all" else (lane,)
    locks = []
    try:
        for name in lanes:
            locks.append(lock_lane(folder, name))
        write_pid_file()
        labels = " / ".join(f"{name}: {LANE_LABELS[name]}" for name in lanes)
        emit({"stage": "bridge", "lane": lane, "message": f"PC 실행기 연결 시작 · 맡은 줄 {labels} (종료: Ctrl+C)"})
        if len(lanes) == 1:
            run_lane(api, lanes[0], folder, aside, pick_timeout)
        else:
            run_lanes(api, lanes, folder, aside, pick_timeout)
    finally:
        _lane_state.lane = ""
        for lock in locks:
            lock.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="blog-auto 체험단 PC 연결기 (Aside CLI)")
    parser.add_argument("--env-file", type=Path, default=Path(__file__).resolve().parents[1] / ".env")
    parser.add_argument("--state-dir", type=Path, default=Path(os.getenv("LOCALAPPDATA", Path.home())) / "blog-auto" / "trial-agent")
    parser.add_argument("--api-base")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("serve", help="앱의 신청·후기 등록·후기 가져오기·고르기·결과 확인 작업을 받아 aside exec로 처리")
    run.add_argument("--aside", help="aside.exe 경로(기본: TRIAL_AGENT_ASIDE → PATH → 기본 설치 경로)")
    run.add_argument("--pick-timeout", help="AI 고르기 1회 시간 제한(1m~60m. 예: 45m). 정하지 않으면 후보 100개당 40분(150개 60분)")
    run.add_argument("--lane", choices=("all", *LANES), default="all",
                     help="맡을 줄: all(기본, 두 줄 동시) · trials(신청·고르기·결과 확인) · reviews(후기 등록·가져오기)")
    args = parser.parse_args(argv)
    env = {**read_env(args.env_file), **os.environ}
    api = Api(args.api_base or env.get("TRIAL_AGENT_API_BASE", "http://127.0.0.1:8000"), env.get("TRIAL_AGENT_TOKEN", ""))
    folder = args.state_dir.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    args.aside = args.aside or env.get("TRIAL_AGENT_ASIDE", "")
    args.pick_timeout = args.pick_timeout or env.get("TRIAL_AGENT_PICK_TIMEOUT", "")
    serve(api, args, folder)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        main()
    except KeyboardInterrupt:
        print("PC 실행기 종료. 이미 전달된 작업은 앱에서 중단을 요청해 주세요", file=sys.stderr)
        sys.exit(130)
    except (ValueError, AuthError) as exc:
        # 설정·인증 오류는 다시 시작해도 같으므로 종료 코드 2(자동 재시작 스니펫이 멈춘다).
        print(f"오류: {exc}", file=sys.stderr)
        sys.exit(2)
    except (RuntimeError, OSError, sqlite3.Error) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        sys.exit(1)
