"""PC 연결기의 상품 후기 작업(docs/tasks/product-reviews.md, 후기 담당): 쿠팡 후기 등록, '리뷰 쓸 상품' 가져오기,
다른 구매자 리뷰 읽기. scripts/trial_agent.py의 실행 반복이 부른다(작업 순서: 신청 → 후기 등록 → 후기 가져오기 → 고르기 → 결과 확인).

공용 도우미(log, post_retry, run_aside, Heartbeat 등)는 scripts/aside_common.py에서 보통의 import로 가져온다.
"""

import re
import shutil
import subprocess
import time
from pathlib import Path

from aside_common import (
    NO_PROFILE, WORK_RETRY_DELAYS, AuthError, Heartbeat, claim, clean, job_profile, launch_summary, log,
    parse_answer, parse_last_json, post_retry, run_aside, transient,
)
import review_prompts  # 쿠팡 Aside 지시문
from review_prompts import (
    COUPANG_REVIEW_URL, MAX_PEER_REVIEWS, PEER_TEXT_LIMIT, SYNC_KEY, coupang_login_check_prompt, peers_prompt,
    review_prompt, sync_prompt,
)


# ------------------------------------------------------------ 상품 후기 등록(쿠팡, docs/tasks/product-reviews.md)

REVIEW_API = "/api/reviews/agent/"
REVIEW_TIMEOUT = ("10m", 600)
REVIEW_RESULTS = ("posted", "blocked", "not_found", "unknown")
REVIEW_PLATFORMS = ("coupang",)
MAX_REVIEW_PHOTOS = 10  # 쿠팡 사진 첨부 최대 10장
MAX_PHOTO_BYTES = 20 * 1024 * 1024  # 쿠팡 사진 한 장 20MB 이하
PHOTO_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif"}  # 쿠팡이 받는 JPG·PNG·GIF


def review_photo_dir(folder, review_id):
    return Path(folder) / f"review-{int(review_id)}"


def get_file_retry(api, path, claim_token, job_id, delays=WORK_RETRY_DELAYS):
    for attempt, delay in enumerate((*delays, None), 1):
        try:
            return api.get_file(path, claim_token, MAX_PHOTO_BYTES)
        except Exception as exc:
            if delay is None or not transient(exc):
                raise
            log("retry", job_id, "일시적 연결 오류 · 사진을 다시 받음", attempt=attempt, wait_seconds=delay,
                error=launch_summary(exc)[:300])
            time.sleep(delay)


def download_review_photos(api, review, claim_token, target, job_id=""):
    """사진을 작업 폴더에 받아 절대 경로 목록을 돌려준다. 주소는 서버가 준 것을 쓰지 않고 번호로 만든다."""
    review_id = int(review["id"])
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    paths = []
    for n, photo in enumerate((review.get("photos") or [])[:MAX_REVIEW_PHOTOS], 1):
        photo_id = int(photo["id"])
        body, content_type = get_file_retry(api, f"{REVIEW_API}{review_id}/photos/{photo_id}", claim_token, job_id)
        ext = PHOTO_TYPES.get((content_type or "").split(";")[0].strip().lower(), ".jpg")
        path = target / f"photo-{n:02d}{ext}"
        path.write_bytes(body)
        paths.append(str(path.resolve()))
    return paths


def run_review_job(api, review, claim_token, aside, folder, profile="", secrets=(), timeout=REVIEW_TIMEOUT):
    """aside exec 1회로 후기 1건을 등록한다. 등록됐는지 모르면 unknown(앱은 needs_review)이고 다시 실행하지 않는다.
    사진은 작업 폴더(review-<id>)에 받았다가 끝나면 지운다."""
    review_id = int(review["id"])
    job = f"review-{review_id}"
    owner = {"claim_token": claim_token}
    target = review_photo_dir(folder, review_id)
    state = {"started": False, "session": ""}

    def fail(message):
        post_retry(api, f"{REVIEW_API}{review_id}/fail", {**owner, "message": message[:1800], "started": state["started"],
                                                         "session_id": state["session"]}, job)
        return "failed"

    try:
        if review.get("platform") not in REVIEW_PLATFORMS:
            return fail("이 쇼핑몰의 후기 등록은 아직 준비 중이에요")
        try:
            paths = download_review_photos(api, review, claim_token, target, job)
        except AuthError:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            log("review", job, "사진 받기 실패")
            return fail("사진을 받지 못함: " + launch_summary(exc, secrets))
        log("review", job, "Aside로 쿠팡 후기 등록", photos=len(paths))
        state["started"] = True
        run = run_aside(aside, review_prompt(review, paths), timeout, profile, secrets)
        state["session"] = run.get("session", "")
        if not run["ok"]:
            if run["error"].startswith("Aside 실행 실패"):  # 실행 자체를 못 함: 등록되지 않았다
                state["started"] = False
            log("review", job, "Aside 실행 실패")
            return fail("Aside 실행 실패: " + run["error"])
        data = parse_answer(run["answer"])
        status = data.get("status") if isinstance(data, dict) else None
        if status not in REVIEW_RESULTS:
            status, data = "unknown", {"note": "Aside 답을 해석하지 못함: " + clean(run["answer"], 400)}
        note = clean(data.get("note"), 600)
        attached = data.get("photos_attached")
        if status == "posted" and isinstance(attached, int) and attached < len(paths):
            note = (note + f" · 사진 {attached}/{len(paths)}장 첨부").strip(" ·")
        evidence = clean(data.get("evidence"), 300)
        written = COUPANG_REVIEW_URL.search(str(data.get("evidence") or ""))
        if written:  # 작성 화면 주소는 개인정보가 아니라 남긴다(clean이 주소를 지우므로 따로)
            evidence = (evidence.replace("[주소]", "").strip(" ·") + " · " + written.group(0)).strip(" ·")[:500]
        post_retry(api, f"{REVIEW_API}{review_id}/result", {
            **owner, "status": status, "evidence": evidence,
            "product_name": clean(data.get("product_name"), 200), "note": note, "session_id": state["session"],
            # 로그인 화면에서 멈췄을 때만 false(서버가 실패 대신 '로그인 기다림'으로 둔다). 그 밖은 판단하지 않음
            "login": False if status == "blocked" and data.get("login_required") is True else None}, job)
        log("review", job, "결과 반영", status=status)
        return status
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        summary = launch_summary(exc, secrets)
        try:
            fail("PC 실행기 오류: " + summary)
        except Exception:
            pass  # 기록하지 못하면 서버가 20분 뒤 needs_review로 정리한다.
        log("review", job, "후기 등록 오류", error=summary)
        if isinstance(exc, AuthError):
            raise
        return "failed"
    finally:
        shutil.rmtree(target, ignore_errors=True)


def serve_review(api, aside, folder, timeout=REVIEW_TIMEOUT):
    """등록할 후기가 있으면 하나 처리한다. Aside는 작업 주인의 프로필로만 실행하고, 없으면 실행하지 않고 실패로 기록한다."""
    claimed = claim(api, REVIEW_API + "claim")  # 대답을 잃으면 같은 번호로 다시(같은 작업을 다시 받는다)
    review = claimed.get("review") if isinstance(claimed, dict) else None
    if not review:
        return False
    claim_token = claimed["claim_token"]
    job = f"review-{review.get('id')}"
    secrets = (getattr(api, "token", ""), claim_token)
    profile = job_profile(claimed)
    if not profile:
        log("review", job, "Aside 프로필 없음 · 실행하지 않음")
        post_retry(api, f"{REVIEW_API}{int(review['id'])}/fail", {"claim_token": claim_token, "message": NO_PROFILE}, job)
        return True
    with Heartbeat(api):
        run_review_job(api, review, claim_token, aside, folder, profile, secrets, timeout)
    return True


# ------------------------------------------------------------ 후기 가져오기: 쿠팡 '리뷰 쓸 수 있는 상품' 읽기만

SYNC_TIMEOUT = ("10m", 600)
MAX_SYNC_ITEMS = 300  # 서버가 한 번에 받는 상품 수 상한
REVIEW_URL_KEY = re.compile(r"[?&]completedOrderVendorItemId=([0-9]{1,30})(?:&|$)")
ITEM_NUMBER = re.compile(r"[0-9]{1,20}")  # data-reference의 productId·vendorItemId
IMAGE_URL = re.compile(r"https://[^\s<>\"']{1,990}")
DAY = re.compile(r"(20[0-9]{2})[-./]\s*([0-9]{1,2})[-./]\s*([0-9]{1,2})")


def parse_sync_answer(answer):
    """answer 안에서 items 목록이나 blocked 상태를 가진 마지막 JSON 객체(코드블록 허용). 못 읽으면 None.
    (예전에는 체험단 결과 확인의 parse_check_answer를 빌려 썼다. 같은 규칙이다)"""
    return parse_last_json(answer, lambda value: isinstance(value.get("items"), list) or value.get("status") == "blocked"
                           or value.get("blocked_reason") == "challenge")


def sync_item(raw):
    """Aside가 읽은 상품 한 줄을 서버 형식으로. 주소는 정해진 모양만 남기고, 글자는 개인정보를 지운다."""
    review_url = str(raw.get("review_url") or "").strip()
    review_url = review_url if COUPANG_REVIEW_URL.fullmatch(review_url) else ""
    key = str(raw.get("key") or "").strip()
    from_url = REVIEW_URL_KEY.search(review_url)
    if from_url:  # 링크 주소의 값이 더 확실하다
        key = from_url.group(1)
    if not SYNC_KEY.fullmatch(key):
        return None
    image_url = str(raw.get("image_url") or "").strip()
    quantity = raw.get("quantity")
    if isinstance(quantity, str) and quantity.strip().isdigit():
        quantity = int(quantity.strip())
    day = DAY.search(str(raw.get("delivered_at") or ""))
    deadline_text = str(raw.get("deadline") or "")
    until = DAY.search(deadline_text)
    deadline = f"{until.group(1)}-{int(until.group(2)):02d}-{int(until.group(3)):02d}" if until else clean(deadline_text, 60)
    delivery = DAY.search(str(raw.get("delivery_date") or ""))

    def number(name):
        value = str(raw.get(name) or "").strip()
        return value if ITEM_NUMBER.fullmatch(value) else ""
    # 리뷰 작성 화면·상품 페이지 주소는 서버가 이 값들로 만든다(숫자·날짜 형식만 보낸다)
    return {"product_id": number("product_id"), "vendor_item_id": number("vendor_item_id"),
            "delivery_date": f"{delivery.group(1)}-{int(delivery.group(2)):02d}-{int(delivery.group(3)):02d}" if delivery else "",
            "deadline": deadline, "key": key, "product_name": clean(raw.get("product_name"), 300), "option_text": clean(raw.get("option_text"), 300),
            "quantity": quantity if isinstance(quantity, int) and 0 <= quantity <= 9999 else None,
            "delivered_at": f"{day.group(1)}-{int(day.group(2)):02d}-{int(day.group(3)):02d}" if day else "",
            "review_url": review_url, "image_url": image_url if IMAGE_URL.fullmatch(image_url) else ""}


def run_sync_job(api, sync, claim_token, aside, profile="", secrets=(), timeout=SYNC_TIMEOUT):
    """aside exec 1회로 목록을 읽는다(읽기만). 실패·막힘·해석 실패는 실패로 기록하고 다시 실행하지 않는다."""
    sync_id = int(sync["id"])
    job = f"review-sync-{sync_id}"
    owner = {"claim_token": claim_token}
    log("review-sync", job, "Aside로 쿠팡 리뷰 쓸 상품 읽기(읽기만)", known=len(sync.get("known_keys") or []))
    run = run_aside(aside, sync_prompt(sync), timeout, profile, secrets)
    tail = f" · Aside 세션 {run['session']}" if run.get("session") else ""

    def fail(message, login=None):
        post_retry(api, f"{REVIEW_API}syncs/{sync_id}/fail", {**owner, "session_id": run.get("session", ""),
                                                             "message": message[:1800] + tail, "login": login}, job)
        return "failed"
    if not run["ok"]:
        return fail("Aside 실행 실패: " + run["error"])
    data = parse_sync_answer(run["answer"])  # items 목록이 든 바깥 객체(안쪽 상품 객체가 아니라)
    if data is None:
        return fail("Aside 답을 해석하지 못함: " + clean(run["answer"], 400))
    if data.get("status") == "blocked":  # 지시문은 로그인·본인 인증·보안 문자 화면에서만 blocked로 답하게 한다
        return fail("목록을 읽지 못함(로그인·인증 확인 필요): " + clean(data.get("note"), 400), login=False)
    raw_items = [r for r in data.get("items") or [] if isinstance(r, dict)]
    items = [i for i in (sync_item(r) for r in raw_items) if i][:MAX_SYNC_ITEMS]
    missed = len(raw_items) - len(items)  # 읽었지만 key를 못 구한 상품(서버가 따로 센다)
    scanned = data.get("scanned") if isinstance(data.get("scanned"), int) and data.get("scanned") >= 0 else None
    note = clean(" · ".join(str(x) for x in (data.get("tab") and f"탭 {data.get('tab')}", data.get("note")) if x), 500)
    result = post_retry(api, f"{REVIEW_API}syncs/{sync_id}/result", {
        **owner, "items": items, "scanned": scanned, "missed": max(missed, 0), "note": note,
        # 끝까지 읽었다고 분명히(true) 답했을 때만. 서버는 이때만 목록에서 사라진 후기를 표시한다
        "complete": data.get("complete") is True and len(raw_items) <= MAX_SYNC_ITEMS,
        "session_id": run.get("session", ""), "peers": True}, job)
    if result.get("resent"):
        log("review-sync", job, "같은 결과를 다시 보냄 · 이미 반영됨")
    if not result.get("accepted"):
        log("review-sync", job, "앱에서 멈춰 결과를 반영하지 않음")
        return "cancelled"
    log("review-sync", job, "결과 반영", found=result.get("found"), added=result.get("added"))
    targets = [t for t in (peer_target(t) for t in result.get("peer_targets") or []) if t][:MAX_PEER_TARGETS]
    if targets:
        run_peer_job(api, sync_id, targets, claim_token, aside, profile, secrets, timeout)
    return "done"


# ------------------------------------------------------------ 상품 페이지 읽기: 상품 정보 + 다른 구매자 리뷰(첨삭 참고용, 읽기만)
# 쿠팡 상품 페이지 리뷰 영역 생김새는 2026-11-17 아직 Aside로 확인하지 못했다. 처음 실행 결과(note)를 보고 다듬는다.

MAX_PEER_TARGETS = 5
PRODUCT_INFO_LIMIT = 2000  # 서버로 보내는 상한
PRODUCT_ID = re.compile(r"[0-9]{1,20}")


def peer_target(raw):
    """서버가 준 대상 상품 하나. 상품 번호가 숫자일 때만(주소는 연결기가 직접 만든다)."""
    if not isinstance(raw, dict):
        return None
    pid = str(raw.get("product_id") or "").strip()
    try:
        review_id = int(raw.get("review_id"))
    except (TypeError, ValueError):
        return None
    if not PRODUCT_ID.fullmatch(pid):
        return None
    return {"review_id": review_id, "url": f"https://www.coupang.com/vp/products/{pid}",
            "product_name": clean(raw.get("product_name"), 300), "option_text": clean(raw.get("option_text"), 300)}


def parse_peers_answer(answer):
    """answer 안에서 products 목록이나 blocked 상태를 가진 마지막 JSON 객체(코드블록 허용). 못 읽으면 None."""
    return parse_last_json(answer, lambda value: isinstance(value.get("products"), list) or value.get("status") == "blocked")


def peer_review(raw):
    if not isinstance(raw, dict):
        return None
    text = clean(raw.get("text"), PEER_TEXT_LIMIT)
    if not text:
        return None
    rating = raw.get("rating")
    if isinstance(rating, str) and rating.strip().isdigit():
        rating = int(rating.strip())
    return {"rating": rating if isinstance(rating, int) and 1 <= rating <= 5 else None, "text": text,
            "option": clean(raw.get("option"), 200)}


def product_info_text(value):
    """상품 정보 요약: 줄마다 개인정보·주소를 지우고 줄바꿈은 살린다(빈 줄 제거), 최대 PRODUCT_INFO_LIMIT자."""
    text = value if isinstance(value, str) else ""
    lines = [clean(line, PRODUCT_INFO_LIMIT) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)[:PRODUCT_INFO_LIMIT].strip()


def run_peer_job(api, sync_id, targets, claim_token, aside, profile="", secrets=(), timeout=None):
    """aside exec 1회로 대상 상품들의 다른 구매자 리뷰를 읽어 /syncs/{id}/peers로 보낸다(읽기만).
    실패해도 목록 결과는 이미 반영됐으므로 /fail로 알리면 서버가 '읽지 못했어요'를 붙여 done으로 닫는다."""
    job = f"review-sync-{sync_id}"
    owner = {"claim_token": claim_token}
    log("review-sync", job, "Aside로 다른 구매자 리뷰 읽기(읽기만)", products=len(targets))
    run = run_aside(aside, peers_prompt(targets), timeout or SYNC_TIMEOUT, profile, secrets)

    def fail(message):
        post_retry(api, f"{REVIEW_API}syncs/{sync_id}/fail", {**owner, "session_id": run.get("session", ""),
                                                                 "message": message[:1800]}, job)
        return "failed"
    if not run["ok"]:
        return fail("Aside 실행 실패: " + run["error"])
    data = parse_peers_answer(run["answer"])
    if data is None:
        return fail("Aside 답을 해석하지 못함: " + clean(run["answer"], 400))
    if data.get("status") == "blocked":
        return fail("로그인·인증 확인 필요: " + clean(data.get("note"), 400))
    wanted = {t["review_id"] for t in targets}
    products = []
    for raw in data.get("products") or []:
        if not isinstance(raw, dict):
            continue
        try:
            review_id = int(raw.get("review_id"))
        except (TypeError, ValueError):
            continue
        if review_id not in wanted or any(p["review_id"] == review_id for p in products):
            continue
        reviews = [r for r in (peer_review(x) for x in raw.get("reviews") or []) if r][:MAX_PEER_REVIEWS]
        products.append({"review_id": review_id, "product_info": product_info_text(raw.get("product_info")),
                         "reviews": reviews})
    result = post_retry(api, f"{REVIEW_API}syncs/{sync_id}/peers", {
        **owner, "products": products, "note": clean(data.get("note"), 300), "session_id": run.get("session", "")}, job)
    log("review-sync", job, "다른 구매자 리뷰 반영", saved=result.get("saved"))
    return "done"


def serve_sync(api, aside):
    """가져오기 작업이 있으면 하나 처리한다. 읽기만 하는 작업이라 오류가 나도 연결기를 멈추지 않고 실패로 기록한다."""
    claimed = claim(api, REVIEW_API + "syncs/claim")
    sync = claimed.get("sync") if isinstance(claimed, dict) else None
    if not sync:
        return False
    claim_token = claimed["claim_token"]
    job = f"review-sync-{sync.get('id')}"
    secrets = (getattr(api, "token", ""), claim_token)
    profile = job_profile(claimed)
    if not profile:
        log("review-sync", job, "Aside 프로필 없음 · 실행하지 않음")
        post_retry(api, f"{REVIEW_API}syncs/{int(sync['id'])}/fail", {"claim_token": claim_token, "message": NO_PROFILE}, job)
        return True
    try:
        with Heartbeat(api):
            if sync.get("check"):
                run_coupang_login_check(api, sync, claim_token, aside, profile, secrets)
            else:
                run_sync_job(api, sync, claim_token, aside, profile, secrets)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        summary = launch_summary(exc, secrets)
        try:
            post_retry(api, f"{REVIEW_API}syncs/{int(sync['id'])}/fail",
                       {"claim_token": claim_token, "message": "PC 실행기 오류: " + summary}, job)
        except Exception:
            pass  # 기록하지 못하면 서버가 15분 뒤 실패로 정리한다.
        log("review-sync", job, "가져오기 오류", error=summary)
        if isinstance(exc, AuthError):
            raise
    return True


# ------------------------------------------------------------ [다시 로그인했어요]: 쿠팡 로그인 확인(읽기만)
# docs/tasks/login-state.md 후기 3. 리뷰관리 화면이 로그인 상태로 열리는지만 본다. 로그인은 사람이 직접 한다.

COUPANG_LOGIN_CHECK_TIMEOUT = ("3m", 180)


def run_coupang_login_check(api, sync, claim_token, aside, profile="", secrets=(), timeout=COUPANG_LOGIN_CHECK_TIMEOUT):
    """aside exec 1회(짧게)로 로그인 상태를 읽어 /syncs/{id}/login으로 보낸다. 판단하지 못하면 /fail(login 모름)."""
    sync_id = int(sync["id"])
    job = f"review-sync-{sync_id}"
    owner = {"claim_token": claim_token}
    log("review-sync", job, "Aside로 쿠팡 로그인 확인(읽기만)")
    run = run_aside(aside, coupang_login_check_prompt(), timeout, profile, secrets)

    def fail(message):
        post_retry(api, f"{REVIEW_API}syncs/{sync_id}/fail", {**owner, "session_id": run.get("session", ""),
                                                             "message": message[:1800], "login": None}, job)
        return "failed"
    if not run["ok"]:
        return fail("Aside 실행 실패: " + run["error"])
    data = parse_answer(run["answer"])
    logged_in = data.get("logged_in") if isinstance(data, dict) else None
    if not isinstance(logged_in, bool):
        return fail("Aside 답을 해석하지 못함: " + clean(run["answer"], 400))
    result = post_retry(api, f"{REVIEW_API}syncs/{sync_id}/login", {
        **owner, "logged_in": logged_in, "note": clean(data.get("note"), 300), "session_id": run.get("session", "")}, job)
    log("review-sync", job, "로그인 확인 반영", logged_in=logged_in, resumed=result.get("resumed"))
    return "done" if logged_in else "failed"
