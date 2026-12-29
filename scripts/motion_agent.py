"""숏폼 움직임 프로그램: 앱이 맡긴 장면을 이 PC의 그래픽카드로 그려 돌려준다(이슈 #127, 설명은 scripts/motion/README.md).

    python scripts/motion_agent.py                                   앱에서 일을 받아 그린다(작업 스케줄러가 이렇게 띄운다)
    python scripts/motion_agent.py --selftest                        이 PC에서 그래픽·깊이·ffmpeg가 되는지, 1초에 몇 프레임인지
    python scripts/motion_agent.py --local <그림> <레시피.json> <초>   앱 없이 그려 보기(그림 옆에 시험 그림과 영상). 뒤 그림은 --after <그림>
    python scripts/motion_agent.py --local-block <장면.json> <초>     앱 없이 블록 장면 그려 보기(장면 옆에 그림 한 장과 영상)

체험단 연결기(trial_agent.py)와 같은 토큰·주소를 쓰고, 통신 뼈대는 aside_common을 같이 쓴다.
한 번에 일 하나만, 장면마다 따로 띄운 프로세스에서 그린다. 이 프로그램 자체는 표준 라이브러리만 쓴다(쉴 때 메모리 수십 MB).
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import quote

from aside_common import Api, AuthError, Heartbeat, claim, launch_summary, log, post_retry, read_env, transient
from motion import recipe, runner, system
from motion.blocks.scene import BLOCKS

PROTOCOL = 1
BASE = "/api/motion/agent/"
IDLE_POLL = 3
BEAT_EVERY = 15
WORK_BEAT = 10
PROGRESS_EVERY = 5
RETRY_MAX = 30
MISSING_WAIT = 60  # 앱에 아직 움직임 기능이 없을 때(404) 다시 물어보는 간격
MEMORY_LOG_EVERY = 600
SEND_DELAYS = (2, 4, 8, 15, 30, 30, 60, 60, 60)  # 결과 올리기: 앱이 재시작하는 몇 분은 견딘다
SOURCE_MAX = 40 * 1024 * 1024
HOT, COOL = 82, 74  # 그래픽 온도(도): 이보다 뜨거우면 식을 때까지 쉰다
JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
GONE = (404, 409, 410)
CODE_EVERY = 20
NOTES_MAX = 400  # 물체가 덜 간 까닭의 글자 수(퍼센트로 적으면 아홉 배)
SCENE_NOTES_MAX = 4000  # 블록 장면 알림을 퍼센트로 적은 길이의 한도(한 줄을 자르지 않고 통째로 뺀다)
DETAIL_MAX, DETAIL_BLOCKS = 2000, 8000  # 앱에 보내는 까닭의 길이. 블록 장면은 고칠 점 목록이 Claude에게 모두 가야 한다
RESTART = 75  # 실행기(run_motion_agent.ps1)가 이 코드를 보면 바로 다시 켠다
HERE = Path(__file__).resolve().parent


class CodeChanged(Exception):
    """배포로 이 프로그램의 코드가 바뀌었다. 새 코드로 다시 켠다."""


def code_stamp():
    """이 프로그램이 쓰는 파일들의 크기·고친 시각. 배포(git)가 바꾸면 달라진다."""
    files = [HERE / "motion_agent.py", HERE / "aside_common.py", *sorted((HERE / "motion").glob("*.*")), *sorted((HERE / "motion" / "blocks").glob("*.*"))]
    out = []
    for path in files:
        try:
            info = path.stat()
        except OSError:
            continue
        out.append((path.name, info.st_size, info.st_mtime_ns))
    return tuple(out)


def skipped_effects(warnings):
    """이 그림에서는 할 수 없어 건너뛴 효과의 이름들(shader의 "effects[0](reveal): … 건너뜀"). 앱이 화면 문구를 맞춘다."""
    found = (re.match(r"effects\[\d+\]\((\w+)\): .*건너뜀$", str(text)) for text in warnings or [])
    return sorted({match.group(1) for match in found if match})


def move_notes(warnings):
    """물체를 적은 만큼 보내지 못한 까닭들(shader의 "effects[0](move): …": 거리를 줄임·세워 둠·도로에 맞춤·못 오림).
    시험 그림을 보는 Claude가 까닭을 모르고 거리만 올리지 않게 앱에 알린다. 헤더에 싣게 퍼센트로 적는다."""
    found = (re.match(r"effects\[\d+\]\(move\): (.+)$", str(text)) for text in warnings or [])
    return quote("\n".join(dict.fromkeys(match.group(1) for match in found if match))[:NOTES_MAX])


def scene_notes(warnings):
    """블록 장면에서 적은 대로 되지 않은 것들(시간이 모자라 덜 감, 화면 밖…)의 목록. 앱이 Claude에게 돌려줄 수 있게 JSON을 퍼센트로 적는다."""
    kept = []
    for text in dict.fromkeys(str(w)[:300] for w in warnings or []):
        if len(quote(json.dumps([*kept, text], ensure_ascii=False))) > SCENE_NOTES_MAX:
            break
        kept.append(text)
    return quote(json.dumps(kept, ensure_ascii=False))


def timing(info):
    """걸린 시간: 준비(초)·그리기(초)·한 장 평균(초). 앱이 이 노트북이 얼마나 빠른지 기록한다."""
    drawn = float(info.get("draw") or 0)
    return {"X-Prepare-Seconds": f"{float(info.get('prepare') or 0):.2f}", "X-Draw-Seconds": f"{drawn:.2f}", "X-Frame-Seconds": f"{drawn / max(int(info.get('frames') or 1), 1):.3f}"}


def status_of(exc):
    """aside_common이 'API 409: ...'로 올린 오류의 HTTP 번호. 없으면 0."""
    found = re.match(r"API (\d{3})\b", str(exc))
    return int(found.group(1)) if found else 0


class MotionApi(Api):
    """체험단 연결기의 Api에서 주소만 움직임용으로. 토큰·keep-alive·주소 여러 개·오류 규칙은 그대로다."""

    def post(self, path, data=None):
        if path == "claim":  # 공용 claim은 request_id만 싣는다
            data = {**data, "protocol_version": PROTOCOL}
        return super().post(path if path.startswith("/api/") else BASE + path, data)

    def send(self, path, body, headers):
        return self._request("POST", BASE + path, body, headers, lambda response: response.read(65536))


class Beat:
    """일하는 동안의 신호. 공용 Heartbeat가 부르는 post("heartbeat")에 지금 상태를 실어 보낸다."""

    def __init__(self, api, state):
        self.api, self.state = api, state

    def post(self, path, data=None):
        return self.api.post(path, self.state())

    def close(self):
        self.api.close()


class Agent:
    def __init__(self, api, state_dir, model):
        self.api, self.dir, self.model = api, Path(state_dir), model
        self.renderer, self.job = "", ""
        self.beat_at = self.memory_logged = -1e9
        self.work = self.dir / "work"
        self.work.mkdir(parents=True, exist_ok=True)
        self.code = self.seen = code_stamp()
        self.code_at = time.monotonic()

    def check_code(self):
        """쉬는 동안만 본다. 배포가 파일을 쓰는 중일 수 있어, 두 번 이어서 같을 때 다시 켠다."""
        if time.monotonic() - self.code_at < CODE_EVERY:
            return
        self.code_at = time.monotonic()
        before, self.seen = self.seen, code_stamp()
        if self.seen != self.code and self.seen == before:
            raise CodeChanged()

    def state(self, name=None):
        return {"protocol_version": PROTOCOL, "engine": recipe.ENGINE, "blocks": BLOCKS, "renderer": self.renderer, "free_mb": system.free_mb(),
                "job": self.job or None, "state": name or ("working" if self.job else "idle")}

    # ---- 일 하나
    def do(self, job, token):
        job_id = str(job.get("id", ""))
        if not JOB_ID.fullmatch(job_id):
            raise RuntimeError("일 번호가 이상해요")
        self.job = job_id
        folder = self.work / job_id
        folder.mkdir(exist_ok=True)
        source, out = folder / "source.img", folder / ("scene.mp4" if job.get("kind") == "final" else "sheet.jpg")
        secrets = (self.api.token, token)
        started = time.monotonic()
        try:
            with Heartbeat(Beat(self.api, self.state), WORK_BEAT):
                try:
                    if not job.get("blocks"):  # 블록 장면은 설명만으로 그린다
                        self.fetch(f"source/{job_id}", token, source)
                    if job.get("after"):  # 속이 드러나는 장면: 앞 그림과 같은 구도의 뒤 그림
                        self.fetch(f"after/{job_id}", token, folder / "after.img")
                        job = {**job, "after_file": folder / "after.img"}
                    watch = Progress(self.api, job_id, token)
                    with watch:
                        info = runner.draw(job, source, out, self.dir, self.model, watch.update, watch.cancelled,
                                           lambda text, **extra: log("motion", job_id, text, **extra))
                    self.renderer = info["renderer"]
                    self.deliver(job_id, token, job["kind"], out, info, bool(job.get("blocks")))
                    log("motion", job_id, "그림 완료", kind=job["kind"], scene=job.get("scene"), took=round(time.monotonic() - started, 1),
                        prepare=info.get("prepare"), draw=info.get("draw"), per_frame=round(float(info.get("draw") or 0) / max(int(info["frames"] or 1), 1), 3),
                        quality=job.get("quality"), size=f"{job.get('width')}x{job.get('height')}",
                        **{k: info[k] for k in ("frames", "fps", "peak_mb", "renderer", "warnings")})
                except runner.Cancelled:
                    log("motion", job_id, "앱이 거둬 간 일 · 그만둠")
                except runner.JobError as exc:
                    if job.get("blocks") and exc.code == "recipe":  # 고칠 점마다 따로 줄인다(통째로 줄이면 뒤의 것이 잘린다)
                        self.report(job_id, token, exc.code, " / ".join(launch_summary(part, secrets) for part in str(exc).split(" / ")), DETAIL_BLOCKS)
                    else:
                        self.report(job_id, token, exc.code, launch_summary(exc, secrets))
                except Exception as exc:  # 무엇이 틀렸든 앱에 알린다. 알리지 않으면 같은 일이 끝없이 돌아온다
                    if isinstance(exc, AuthError) or transient(exc) or status_of(exc):  # 앱이 번호로 답한 것은 아래에서 가른다
                        raise
                    self.report(job_id, token, "engine", launch_summary(f"{type(exc).__name__}: {exc}", secrets))
        except AuthError:
            raise
        except Exception as exc:
            # 앱과 끊겨 결과나 실패를 알리지 못했다. 앱이 연락 끊긴 일을 다시 대기로 돌린다
            if status_of(exc) in GONE:
                log("motion", job_id, "이미 끝났거나 다른 곳이 맡은 일 · 버림")
            elif status_of(exc) == 422:
                log("motion", job_id, "앱이 결과 파일을 받지 않음 · 버림(앱이 다시 맡긴다)", error=str(exc)[:300])
            else:
                log("motion", job_id, "앱에 알리지 못하고 버림", error=launch_summary(exc, secrets)[:300])
        finally:
            self.job = ""
            sweep(folder)
        return time.monotonic() - started

    def fetch(self, what, token, path):
        for delay in (2, 5, 10, None):
            try:
                body, _ = self.api.get_file(BASE + what, token, SOURCE_MAX)
                break
            except Exception as exc:
                if isinstance(exc, AuthError) or status_of(exc) in GONE:
                    raise
                if not transient(exc):  # 너무 큰 그림, 앱 오류 500 등: 알리지 않으면 같은 일이 끝없이 돌아온다
                    raise runner.JobError("source", f"그림을 받지 못했어요: {launch_summary(exc, (self.api.token, token))}") from None
                if delay is None:
                    raise
                time.sleep(delay)
        if not body:
            raise runner.JobError("source", "그림이 비어 있어요")
        path.write_bytes(body)

    def deliver(self, job_id, token, kind, path, info, blocks=False):
        body = path.read_bytes()
        headers = {"X-Claim-Token": token, "Content-Type": "video/mp4" if kind == "final" else "image/jpeg",
                   "X-Content-Sha256": hashlib.sha256(body).hexdigest(), "X-Recipe-Hash": info["recipe_hash"],
                   "X-Frames": str(info["frames"]), "X-Skipped-Effects": ",".join(skipped_effects(info.get("warnings"))),
                   "X-Move-Notes": move_notes(info.get("warnings")), **timing(info)}
        if blocks:
            headers["X-Scene-Notes"] = scene_notes(info.get("warnings"))
        for attempt, delay in enumerate((*SEND_DELAYS, None), 1):
            try:
                return self.api.send(f"result/{job_id}", body, headers)
            except Exception as exc:
                if delay is None or not transient(exc):
                    raise
                log("motion", job_id, "결과를 다시 보냄", attempt=attempt, wait_seconds=delay)
                time.sleep(delay)

    def report(self, job_id, token, code, detail, most=DETAIL_MAX):
        log("motion", job_id, "그리지 못함", code=code, detail=detail[:600])
        post_retry(self.api, f"fail/{job_id}", {"claim_token": token, "code": code, "detail": detail[:most]}, job_id)

    # ---- 반복
    def enough_memory(self):
        free = system.free_mb()
        if free is None or free >= runner.NEED_FREE:
            return True
        if time.monotonic() - self.memory_logged > MEMORY_LOG_EVERY:
            self.memory_logged = time.monotonic()
            log("motion", "", "여유 메모리가 모자라 일을 받지 않고 기다림", free_mb=free, need_mb=runner.NEED_FREE)
        return False

    def step(self):
        """한 바퀴. 일을 했으면 걸린 초, 아니면 None."""
        ready = self.enough_memory()
        if time.monotonic() - self.beat_at >= BEAT_EVERY:
            self.api.post("heartbeat", self.state(None if ready else "waiting_memory"))
            self.beat_at = time.monotonic()
        if not ready:
            return None
        claimed = claim(self.api, "claim")
        job = claimed.get("job") if isinstance(claimed, dict) else None
        if not job:
            return None
        self.beat_at = -1e9
        return self.do(job, claimed["claim_token"])

    def check_packages(self):
        """설치할 때의 패키지 목록과 지금 코드의 목록이 다르면 알린다(프로그램이 스스로 깔지는 않는다)."""
        installed = self.dir / "motion-requirements.txt"
        if installed.is_file() and installed.read_bytes().split() != (HERE / "motion" / "requirements.txt").read_bytes().split():
            log("motion", "", "패키지 목록이 바뀜 · install_motion_agent.ps1을 다시 실행해 주세요")

    def serve(self):
        self.check_packages()
        log("motion", "", "움직임 프로그램 시작", engine=recipe.ENGINE, model=bool(self.model and Path(self.model).is_file()),
            free_mb=system.free_mb(), folder=str(self.dir))
        for left in self.work.iterdir():  # 지난번에 갑자기 꺼지며 남은 임시 파일
            if left.is_dir() and JOB_ID.fullmatch(left.name):
                sweep(left)
        delay, missing = 0, False
        while True:
            self.check_code()
            try:
                took = self.step()
            except AuthError:
                raise
            except Exception as exc:
                if status_of(exc) == 404:
                    if not missing:
                        log("motion", "", "앱에 아직 움직임 기능이 없음 · 1분마다 다시 물어봄")
                    missing = True
                    time.sleep(MISSING_WAIT)
                    continue
                # 모르는 오류(500, JSON이 아닌 답 등)로도 끝내지 않는다. 몇 주씩 혼자 도는 프로그램이라 쉬었다 다시 해 본다
                if not delay:
                    log("motion", "", "앱 연결 오류 · 다시 연결하는 중" if transient(exc) else "뜻밖의 오류 · 쉬었다 다시 함", error=launch_summary(exc, (self.api.token,))[:300])
                delay = min(RETRY_MAX, delay * 2 or 2)
                time.sleep(delay)
                continue
            if delay or missing:
                log("motion", "", "앱 연결됨")
            delay, missing = 0, False
            if took is None:
                time.sleep(IDLE_POLL)
            else:
                rest(took)


class Progress:
    """몇 프레임까지 그렸는지 5초마다 알린다. 답에 cancel이 있거나 이 일이 남의 것이 됐으면 그리기를 멈춘다.

    통신은 따로 스레드에서 한다: 앱이 잠깐 끊겨도 그리는 프로세스를 지켜보는 일이 막히지 않게."""

    def __init__(self, api, job_id, token):
        self.api, self.path, self.token = api, f"progress/{job_id}", token
        self.now = (0, 0)
        self.gone, self.stop = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True)

    def update(self, done, total):
        self.now = (done, total)

    def cancelled(self):
        return self.gone.is_set()

    def loop(self):
        while not self.stop.wait(PROGRESS_EVERY):
            try:
                answer = self.api.post(self.path, {"claim_token": self.token, "done": self.now[0], "total": self.now[1]})
                if isinstance(answer, dict) and answer.get("cancel"):
                    self.gone.set()
            except Exception as exc:
                if status_of(exc) in GONE:
                    self.gone.set()
        self.api.close()

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=20)


def sweep(folder):
    """내가 만든 임시 파일만 지운다(다른 파일이 있으면 폴더째 남긴다)."""
    for name in ("source.img", "after.img", "scene.mp4", "sheet.jpg", "scene.mp4.part", "sheet.jpg.part", "scene.mp4.job.json", "sheet.jpg.job.json"):
        try:
            (folder / name).unlink(missing_ok=True)
        except OSError:
            pass  # 백신 등이 잡고 있으면 다음에 켤 때 지운다
    try:
        folder.rmdir()
    except OSError:
        pass


def rest(took):
    """일 사이 쉼: 걸린 시간의 1/10(2~10초). 뜨거우면 식을 때까지(최대 2분)."""
    time.sleep(min(max(took * .1, 2), 10))
    heat = system.gpu_heat()
    if heat is None or heat < HOT:
        return
    log("motion", "", "그래픽이 뜨거워 식히는 중", heat=heat)
    for _ in range(12):
        time.sleep(10)
        if (system.gpu_heat() or 0) <= COOL:
            return


# ---- 앱 없이
def show(job, image, out, args):
    """하나 그리며 진행과 결과를 화면에 적는다. 됐으면 True."""
    shown = [0]

    def tell(done, total):
        if done * 10 // total > shown[0]:
            shown[0] = done * 10 // total
            print(f"  {done}/{total}", flush=True)
    try:
        info = runner.draw(job, image, out, args.state_dir, args.model, tell,
                           note=lambda text, **extra: print("알림:", text, extra), limit=args.limit)
    except runner.JobError as exc:
        print(f"실패({exc.code}): {exc}")
        return False
    print(f"{out}  ({info['frames']}프레임, {info['seconds']}초 걸림, 1초에 {info['fps']}프레임, 최고 메모리 {info['peak_mb']}MB, {info['renderer']})")
    for text in info["warnings"]:
        print("알림:", text)
    return True


def local(args):
    image, spec, seconds = Path(args.local[0]).resolve(), json.loads(Path(args.local[1]).read_text(encoding="utf-8-sig")), float(args.local[2])
    spec = spec.get("recipe", spec) if isinstance(spec, dict) else spec
    _, problems, warnings = recipe.check(spec)
    for text in warnings:
        print("알림:", text)
    if problems:
        print("레시피를 고쳐 주세요:", *problems, sep="\n- ")
        return 1
    folder = Path(args.out).resolve() if args.out else image.parent
    folder.mkdir(parents=True, exist_ok=True)
    for kind, name, size in (("preview", f"{image.stem}.motion.jpg", (540, 960)), ("final", f"{image.stem}.motion.mp4", (1080, 1920))):
        if args.kind not in ("both", kind):
            continue
        job = {"recipe": spec, "seconds": seconds, "width": size[0], "height": size[1], "fps": 30, "kind": kind, "closeup": True,
               "after_file": args.after and Path(args.after).resolve()}
        if not show(job, image, folder / name, args):
            return 1
    return 0


def local_block(args):
    """블록 장면을 앱 없이: 그림 한 장(<이름>.block.jpg)과 영상(<이름>.block.mp4). --kind preview면 여덟 때를 붙인 시험 그림."""
    from motion.blocks import scene
    path, seconds = Path(args.local_block[0]).resolve(), float(args.local_block[1])
    spec = json.loads(path.read_text(encoding="utf-8-sig"))
    spec = spec.get("scene", spec) if isinstance(spec, dict) else spec
    _, problems, warnings = scene.check(spec)
    for text in warnings:
        print("알림:", text)
    if problems:
        print("장면 설명을 고쳐 주세요:", *problems, sep="\n- ")
        return 1
    folder = Path(args.out).resolve() if args.out else path.parent
    folder.mkdir(parents=True, exist_ok=True)
    full = (270, 480) if args.small else (1080, 1920)
    for kind, name, size in (("still", f"{path.stem}.block.jpg", full), ("final", f"{path.stem}.block.mp4", full), ("preview", f"{path.stem}.block-sheet.jpg", (270, 480))):
        if kind not in (("still", "final") if args.kind == "both" else (args.kind,)):
            continue
        job = {"blocks": spec, "seconds": seconds, "width": size[0], "height": size[1], "fps": 30, "kind": kind, "quality": args.quality}
        if not show(job, None, folder / name, args):
            return 1
    return 0


REMOTE = ("[원격]     지금 원격 데스크톱으로 접속해 있어요. 그동안은 그래픽카드의 OpenGL이 안 잡힐 수 있어요."
          "\n           노트북 앞에서 직접 로그인하거나 화면만 보여 주는 방식(크롬 원격 데스크톱 등)으로 접속해 다시 해 주세요.")


def block_test(args, folder):
    """블록 장면 5초를 서른 때만 골라 그려, 한 장면에 몇 분이 걸릴지 어림한다."""
    path = HERE / "motion" / "samples" / "blocks" / "1_carry.json"
    job = {"blocks": json.loads(path.read_text(encoding="utf-8"))["scene"], "seconds": 5, "width": 1080, "height": 1920, "fps": 6, "kind": "final"}
    if args.small:
        job.update(width=270, height=480)
    try:
        info = runner.draw(job, None, folder / "block.mp4", args.state_dir, args.model, limit=args.limit or 400)
    except (runner.JobError, OSError) as exc:
        print(f"[블록]     안 됨({getattr(exc, 'code', 'engine')}): {exc}")
        return False
    print(f"[블록]     {job['width']}x{job['height']} · 5초 장면(150프레임) 하나에 약 {150 / max(info['fps'], 1e-3) / 60:.1f}분 · 최고 메모리 {info['peak_mb']}MB")
    return True


def selftest(args):
    """되는지 한 줄씩. 돌려주는 값: 0 모두 됨 · 1 안 되는 것이 있음 · 3 되지만 NVIDIA가 아님."""
    folder = Path(args.state_dir) / "selftest"
    folder.mkdir(parents=True, exist_ok=True)
    print(f"[파이썬]   {sys.version.split()[0]} · {sys.executable}")
    free = system.free_mb()
    print(f"[메모리]   여유 {free}MB" + ("" if free is None or free >= runner.NEED_FREE else f" · 모자람({runner.NEED_FREE}MB 이상이어야 일을 받아요)"))
    failed, name = False, ""
    try:
        done = subprocess.run([sys.executable, "-m", "motion.probe", str(folder / "test.png")], cwd=Path(__file__).parent, env=runner._env(),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, **system.popen_flags())
        found = json.loads(done.stdout.strip().splitlines()[-1])
        name = found["renderer"]
        print(f"[그래픽]   {name} · OpenGL {found['version']}" + (f" · 실제 실행 파일 {found['exe']}" if found.get("exe") else ""))
        print(f"[ffmpeg]   {found['ffmpeg']}")
        failed |= not found["ffmpeg_ok"]
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
        tail = (locals().get("done").stderr or "")[-400:] if locals().get("done") else str(exc)
        print(f"[그래픽]   안 됨: {tail}")
        if system.remote_session():
            print(REMOTE)
        return 1
    model = Path(args.model) if args.model else None
    if not model or not model.is_file():
        print("[깊이]     모델 파일이 없음 · 입체감 없이 그려요")
        failed = True
    else:
        begun = time.monotonic()
        for old in (Path(args.state_dir) / "depth").glob(hashlib.sha256((folder / "test.png").read_bytes()).hexdigest() + ".npy"):
            old.unlink()
        made, peak = runner.depth_file(folder / "test.png", Path(args.state_dir) / "depth", model, lambda text, **extra: print("  ", text, extra))
        print(f"[깊이]     {'됨' if made else '안 됨'} · {time.monotonic() - begun:.1f}초 · 최고 메모리 {peak}MB")
        failed |= made is None
    spec = json.loads((Path(__file__).parent / "motion" / "samples" / "selftest.json").read_text(encoding="utf-8"))
    job = {"recipe": spec["recipe"], "seconds": spec["seconds"], "width": 1080, "height": 1920, "fps": 30, "kind": "final"}
    if args.small:
        job.update(width=270, height=480)
    try:
        info = runner.draw(job, folder / "test.png", folder / "test.mp4", args.state_dir, args.model, limit=args.limit or 240)
        print(f"[그리기]   {job['width']}x{job['height']} {info['frames']}프레임 · 1초에 {info['fps']}프레임 · 최고 메모리 {info['peak_mb']}MB(ffmpeg 포함)"
              + (" · 목표 1000MB를 넘음" if info["peak_mb"] > runner.MEMORY_GOAL else ""))
        if info["fps"] > 0:
            print(f"[어림]     4초 장면 하나에 약 {120 / info['fps']:.0f}초")
    except runner.JobError as exc:
        print(f"[그리기]   안 됨({exc.code}): {exc}")
        failed = True
    if not block_test(args, folder):  # 그림 장면은 되므로 알리기만 한다(여기서 실패로 끝내면 설치기가 프로그램을 꺼 둔 채 멈춘다)
        print("           블록 장면만 안 돼요. 나머지는 그대로 쓸 수 있어요")
    nvidia = re.search(r"nvidia|geforce|quadro|rtx", name, re.I)
    if not nvidia:  # 다른 것이 안 되더라도 꼭 알린다
        if system.remote_session():
            print(REMOTE)
        print("\n" + "!" * 64 + f"\n!! NVIDIA 그래픽이 아니라 '{name}'(으)로 그리고 있어요. 몇 배 느립니다."
              "\n!! install_motion_agent.ps1을 다시 실행하거나, Windows 설정 → 디스플레이 → 그래픽에서"
              "\n!! 위 '실제 실행 파일'을 '고성능'으로 바꿔 주세요.\n" + "!" * 64)
    return 1 if failed else 0 if nvidia else 3


def lock(folder):
    """단일 실행 잠금(체험단 연결기와 같은 방식). 프로세스가 어떻게 끝나도 저절로 풀린다."""
    held = sqlite3.connect(Path(folder) / "agent-lock.db", timeout=1, isolation_level=None)
    try:
        held.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        held.close()
        raise RuntimeError("움직임 프로그램이 이미 실행 중이에요") from None
    return held


def main(argv=None):
    default = Path(os.getenv("LOCALAPPDATA", str(Path.home() / ".local" / "share"))) / "blog-auto" / "motion-agent"
    parser = argparse.ArgumentParser(description="써봄 숏폼 움직임 프로그램")
    parser.add_argument("--env-file", type=Path, default=Path(__file__).resolve().parents[1] / ".env")
    parser.add_argument("--state-dir", type=Path, default=default, help="임시 파일·깊이 파일·잠금을 두는 폴더")
    parser.add_argument("--model", type=Path, help="깊이 모델 .onnx (기본: <state-dir>/model/depth.onnx)")
    parser.add_argument("--api-base", help="앱 주소(기본: .env의 TRIAL_AGENT_API_BASE)")
    parser.add_argument("--selftest", action="store_true", help="이 PC에서 되는지 확인")
    parser.add_argument("--small", action="store_true", help="--selftest·--local-block을 작은 화면으로(그래픽카드 없는 곳)")
    parser.add_argument("--local", nargs=3, metavar=("그림", "레시피.json", "초"), help="앱 없이 그리기")
    parser.add_argument("--after", metavar="뒤그림", help="--local에서 reveal이 드러낼 뒤 그림(앞 그림과 같은 크기·구도)")
    parser.add_argument("--kind", choices=("both", "preview", "still", "final"), default="both", help="--local에서 만들 것(still은 --local-block만)")
    parser.add_argument("--local-block", nargs=2, metavar=("장면.json", "초"), help="앱 없이 블록 장면 그리기(그림 한 장과 영상)")
    parser.add_argument("--quality", choices=("draft", "normal", "fine"), help="--local-block의 품질(기본: 영상 normal, 그림 한 장 fine)")
    parser.add_argument("--out", help="--local 결과 폴더(기본: 그림 옆)")
    parser.add_argument("--limit", type=float, help="--local·--local-block·--selftest의 그리기 제한(초)")
    args = parser.parse_args(argv)
    args.state_dir = args.state_dir.resolve()
    args.state_dir.mkdir(parents=True, exist_ok=True)
    args.model = args.model or args.state_dir / "model" / "depth.onnx"
    if args.local:
        return local(args)
    if args.local_block:
        return local_block(args)
    if args.selftest:
        return selftest(args)
    env = {**read_env(args.env_file), **os.environ}
    api = MotionApi(args.api_base or env.get("TRIAL_AGENT_API_BASE", "http://127.0.0.1:8000"), env.get("TRIAL_AGENT_TOKEN", ""))
    held = lock(args.state_dir)
    try:
        Agent(api, args.state_dir, args.model).serve()
    except CodeChanged:
        log("motion", "", "새 코드가 배포됨 · 다시 켬")
        return RESTART
    finally:
        held.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except ValueError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        sys.exit(2)  # 토큰·주소 설정 오류: 실행기가 5분마다 다시 켜 본다
    except (AuthError, RuntimeError, OSError, sqlite3.Error) as exc:
        # 인증 오류(401·403)도 1로 끝낸다: 앱에 움직임 기능이 아직 없을 때도 401이 올 수 있어, 실행기가 5분마다 다시 켜 본다
        print(f"오류: {exc}", file=sys.stderr)
        sys.exit(1)
