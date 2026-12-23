"""숏폼 움직임 프로그램(scripts/motion_agent.py): 가짜 앱 서버와 주고받기, 프로세스 지키기. 그리기는 가짜로 한다(GL 필요 없음)."""

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import motion_agent  # noqa: E402
from motion import runner, system  # noqa: E402

TOKEN = "t" * 40
INFO = {"renderer": "NVIDIA GeForce GTX 1050", "frames": 60, "seconds": 3.0, "fps": 20.0, "recipe_hash": "abc", "warnings": [], "peak_mb": 400}


def make_job(**more):
    return {"id": "job-1", "kind": "final", "scene": 4, "width": 1080, "height": 1920, "fps": 30, "seconds": 2,
            "recipe": {"version": 1, "camera": {}, "effects": []}, **more}


class App:
    """scripts/motion/README.md의 약속대로 답하는 앱. answers에 (경로 조각 → 상태 코드 목록)을 넣으면 차례로 그 오류를 낸다."""

    def __init__(self):
        self.jobs, self.calls, self.answers, self.cancel = [], [], {}, False
        app = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, value, code=200, kind="application/json"):
                body = value if isinstance(value, bytes) else json.dumps(value).encode()
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def handle_any(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path = self.path.removeprefix("/api/motion/agent/")
                app.calls.append((path, dict(self.headers), body))
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self.reply({"detail": "토큰"}, 401)
                for part, codes in app.answers.items():
                    if part in path and codes:
                        code = codes.pop(0)
                        if code:
                            return self.reply({"detail": "시험 오류"}, code)
                if path == "claim":
                    return self.reply({"job": app.jobs.pop(0), "claim_token": "claim-1"} if app.jobs else {"job": None})
                if path.startswith("source/"):
                    return self.reply(b"picture", kind="image/jpeg")
                return self.reply({"ok": True, "cancel": app.cancel})
            do_GET = do_POST = handle_any
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def paths(self, start=""):
        return [c[0] for c in self.calls if c[0].startswith(start)]

    def sent(self, start):
        return next(c for c in self.calls if c[0].startswith(start))


@pytest.fixture
def app():
    value = App()
    yield value
    value.server.shutdown()
    value.server.server_close()


@pytest.fixture
def agent(app, tmp_path, monkeypatch):
    monkeypatch.setattr(motion_agent, "SEND_DELAYS", (0, 0, 0))
    monkeypatch.setattr(motion_agent, "PROGRESS_EVERY", .05)
    monkeypatch.setattr(system, "free_mb", lambda: 5000)
    monkeypatch.setattr(motion_agent.time, "sleep", lambda s, real=time.sleep: real(min(s, .02)))
    made = motion_agent.Agent(motion_agent.MotionApi(app.url, TOKEN), tmp_path, None)
    yield made
    made.api.close()


def drawing(monkeypatch, error=None, wait=None):
    def draw(job, image, out, state, model, on_progress=None, cancelled=None, note=None, limit=None):
        assert Path(image).read_bytes() == b"picture"
        if error:
            raise error
        on_progress(30, 60)
        if wait:
            wait(cancelled)
        Path(out).write_bytes(b"finished video")
        return dict(INFO)
    monkeypatch.setattr(runner, "draw", draw)


def test_one_job_from_claim_to_result(app, agent, monkeypatch):
    app.jobs.append(make_job())
    drawing(monkeypatch)
    assert agent.step() is not None
    path, headers, body = app.sent("result/")
    assert path == "result/job-1" and body == b"finished video"
    assert headers["X-Claim-Token"] == "claim-1" and headers["Content-Type"] == "video/mp4"
    assert headers["X-Content-Sha256"] == hashlib.sha256(body).hexdigest()
    assert headers["X-Recipe-Hash"] == "abc" and headers["X-Frames"] == "60"
    assert app.sent("source/")[1]["X-Claim-Token"] == "claim-1"
    first = json.loads(app.sent("heartbeat")[2])
    assert first["protocol_version"] == 1 and first["state"] == "idle"
    assert not list((agent.dir / "work").iterdir())  # 임시 파일을 남기지 않는다
    assert agent.renderer == INFO["renderer"] and agent.step() is None


def test_result_is_sent_again_when_app_restarts(app, agent, monkeypatch):
    app.jobs.append(make_job(kind="preview"))
    app.answers["result/"] = [503, 503]
    drawing(monkeypatch)
    agent.step()
    assert len(app.paths("result/")) == 3 and not app.paths("fail/")
    assert app.sent("result/")[1]["Content-Type"] == "image/jpeg"


@pytest.mark.parametrize("code", [404, 409, 410, 422])
def test_result_nobody_wants_is_dropped(app, agent, monkeypatch, code):
    app.jobs.append(make_job())
    app.answers["result/"] = [code]
    drawing(monkeypatch)
    agent.step()
    assert len(app.paths("result/")) == 1 and not app.paths("fail/")
    assert not list((agent.dir / "work").iterdir())


@pytest.mark.parametrize("code", ["glsl", "slow", "blank", "memory"])
def test_failure_reason_reaches_the_app(app, agent, monkeypatch, code):
    app.jobs.append(make_job())
    drawing(monkeypatch, runner.JobError(code, "까닭"))
    agent.step()
    path, _, body = app.sent("fail/")
    assert path == "fail/job-1" and json.loads(body) == {"claim_token": "claim-1", "code": code, "detail": "까닭"}
    assert not app.paths("result/")


def test_strange_job_is_reported_not_crashing(app, agent):
    job = make_job()
    del job["recipe"]
    app.jobs.append(job)
    agent.step()
    assert json.loads(app.sent("fail/")[2])["code"] == "engine"


def test_job_id_cannot_leave_the_folder(app, agent):
    app.jobs.append(make_job(id="../../x"))
    with pytest.raises(RuntimeError):
        agent.step()
    assert not app.paths("source/")


@pytest.mark.parametrize("how", ["cancel", "gone"])
def test_job_taken_back_while_drawing(app, agent, monkeypatch, how):
    def wait(cancelled):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            if cancelled():
                raise runner.Cancelled()
        raise AssertionError("거둬 간 것을 모름")
    app.jobs.append(make_job())
    app.cancel = how == "cancel"
    if how == "gone":
        app.answers["progress/"] = [409] * 200
    drawing(monkeypatch, wait=wait)
    agent.step()
    assert json.loads(app.sent("progress/")[2]) == {"claim_token": "claim-1", "done": 30, "total": 60}
    assert not app.paths("result/") and not app.paths("fail/")


def test_waits_for_memory_without_taking_a_job(app, agent, monkeypatch):
    app.jobs.append(make_job())
    monkeypatch.setattr(system, "free_mb", lambda: runner.NEED_FREE - 1)
    assert agent.step() is None
    assert not app.paths("claim") and json.loads(app.sent("heartbeat")[2])["state"] == "waiting_memory"


def test_wrong_token_stops_and_missing_feature_waits(app, tmp_path, monkeypatch):
    bad = motion_agent.Agent(motion_agent.MotionApi(app.url, "x" * 40), tmp_path, None)
    with pytest.raises(motion_agent.AuthError):
        bad.serve()
    app.answers["heartbeat"] = [404]
    good = motion_agent.Agent(motion_agent.MotionApi(app.url, TOKEN), tmp_path, None)
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 2:
            raise KeyboardInterrupt
    monkeypatch.setattr(motion_agent.time, "sleep", sleep)
    with pytest.raises(KeyboardInterrupt):
        good.serve()
    assert slept == [motion_agent.MISSING_WAIT, motion_agent.IDLE_POLL]


def test_restarts_only_after_deploy_settles(agent, monkeypatch):
    monkeypatch.setattr(motion_agent, "CODE_EVERY", 0)
    stamps = iter([agent.code, ("반쯤 바뀜",), ("다 바뀜",), ("다 바뀜",)])
    monkeypatch.setattr(motion_agent, "code_stamp", lambda: next(stamps))
    for _ in range(3):
        agent.check_code()
    with pytest.raises(motion_agent.CodeChanged):
        agent.check_code()


def test_only_one_runs(tmp_path):
    held = motion_agent.lock(tmp_path)
    with pytest.raises(RuntimeError, match="이미 실행 중"):
        motion_agent.lock(tmp_path)
    held.close()
    motion_agent.lock(tmp_path).close()


# ---- 프로세스 지키기(진짜 프로세스를 띄운다)
def script(tmp_path, code):
    path = tmp_path / "child.py"
    path.write_text(code, encoding="utf-8")
    return [sys.executable, str(path)]


def gone(pid):
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        if system.used_mb(pid) == 0:  # 끝났지만 부모가 아직 거두지 않음
            return True
        time.sleep(.1)
    return False


def test_run_reads_json_lines_and_peak(tmp_path):
    seen = []
    code, last, _, peak = runner.run(script(tmp_path, "import time\nprint('잡음')\nprint('{\"done\":1,\"total\":2}',flush=True)\ntime.sleep(.4)\nprint('{\"ok\":true}')"),
                                     20, seen.append)
    assert code == 0 and last == {"ok": True} and seen[0] == {"done": 1, "total": 2} and peak > 0


@pytest.mark.skipif(sys.platform == "win32", reason="sleep 명령을 쓴다")
def test_stuck_drawing_and_its_ffmpeg_are_killed(tmp_path):
    pids = []
    code = ("import json,subprocess,time,os\np=subprocess.Popen(['sleep','60'])\n"
            "print(json.dumps({'started':True,'ffmpeg':p.pid,'me':os.getpid()}),flush=True)\ntime.sleep(60)")
    with pytest.raises(runner.JobError) as error:
        runner.run(script(tmp_path, code), 1.5, lambda r: pids.extend((r["me"], r["ffmpeg"])))
    assert error.value.code == "slow" and len(pids) == 2 and all(gone(p) for p in pids)


def test_memory_hog_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "MEMORY_STOP", 60)
    with pytest.raises(runner.JobError) as error:
        runner.run(script(tmp_path, "import time\nx=bytearray(120<<20)\nfor i in range(0,len(x),4096): x[i]=1\ntime.sleep(30)"), 20)
    assert error.value.code == "memory"


def test_crash_becomes_a_reason(tmp_path, monkeypatch):
    """그래픽 드라이버가 프로세스째 죽여도(JSON 답 없음) 까닭이 남고 임시 파일이 없다."""
    monkeypatch.setattr(runner, "run", lambda *a, **k: (-11, {"done": 3, "total": 60}, "Segmentation fault", 300))
    with pytest.raises(runner.JobError) as error:
        runner.draw(make_job(), tmp_path / "a.png", tmp_path / "out.mp4", tmp_path, None)
    assert error.value.code == "engine" and "-11" in str(error.value)
    assert not list(tmp_path.glob("out*"))


def test_bad_recipe_never_starts_a_process(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "run", lambda *a, **k: pytest.fail("띄우면 안 됨"))
    with pytest.raises(runner.JobError) as error:
        runner.draw(make_job(recipe={"version": 9}), tmp_path / "a.png", tmp_path / "out.mp4", tmp_path, None)
    assert error.value.code == "recipe"


def test_idle_program_loads_no_heavy_packages():
    """쉴 때 메모리 100MB 안쪽: numpy·OpenCV·GL은 그리는 프로세스에서만 부른다."""
    import subprocess
    code = f"import sys;sys.path.insert(0,{str(SCRIPTS)!r});import motion_agent;print(sorted({{'numpy','cv2','moderngl','onnxruntime'}}&set(sys.modules)))"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60).stdout.strip() == "[]"


# ---- 설치 파일(글자로만)
def test_powershell_files_keep_the_rules():
    install = (SCRIPTS / "install_motion_agent.ps1").read_bytes()
    run = (SCRIPTS / "run_motion_agent.ps1").read_bytes()
    assert install.startswith(b"\xef\xbb\xbf") and run.startswith(b"\xef\xbb\xbf")  # BOM이 없으면 Windows PowerShell 5.1이 한글을 깨뜨린다
    text = install.decode("utf-8-sig") + run.decode("utf-8-sig")
    assert "RunAs" not in text and "HKLM" not in text  # 관리자 권한 없이
    assert not re.search(r"-Recurse", text)  # 노트북에서 폴더째 지우지 않는다
    removed = re.findall(r"Remove-Item -LiteralPath (\S+)", text)
    assert set(removed) == {"$part", "$tmp.FullName"}  # 내가 받은 조각과 로그 임시 파일뿐


def test_packages_are_pinned_with_hashes():
    lines = (SCRIPTS / "motion" / "requirements.txt").read_text(encoding="utf-8").splitlines()
    names = [line for line in lines if line and not line.startswith(("#", " "))]
    assert all(re.fullmatch(r"[a-z0-9_-]+==[\w.]+ \\", line) for line in names) and len(names) >= 6
    assert "torch" not in " ".join(names)
