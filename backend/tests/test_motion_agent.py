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
from urllib.parse import unquote
from types import SimpleNamespace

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
                if path.startswith("after/"):
                    return self.reply(b"inside", kind="image/jpeg")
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


def test_block_jobs_tell_how_long_they_took_and_what_went_differently(app, agent, monkeypatch):
    from urllib.parse import unquote
    notes = [f"acts[{i}](walk): 시간이 모자라 {i}0%만 가요. end를 늦춰 주세요" for i in range(30)]

    def draw(job, image, out, state, model, on_progress=None, cancelled=None, note=None, limit=None):
        assert job["seed"] == 5 and job["quality"] == "draft"
        Path(out).write_bytes(b"finished video")
        return {**INFO, "frames": 60, "prepare": 3.5, "draw": 90.0, "warnings": notes}
    monkeypatch.setattr(runner, "draw", draw)
    app.jobs.append({**make_job(), "recipe": None, "blocks": {"version": 1}, "seed": 5, "quality": "draft"})
    agent.step()
    headers = app.sent("result/")[1]
    assert (headers["X-Prepare-Seconds"], headers["X-Draw-Seconds"], headers["X-Frame-Seconds"]) == ("3.50", "90.00", "1.500")
    assert len(headers["X-Scene-Notes"]) <= 4000
    told = json.loads(unquote(headers["X-Scene-Notes"]))
    assert len(told) > 3 and told == notes[:len(told)]
    assert not app.paths("source/")


def test_picture_jobs_still_deliver_without_times(app, agent, monkeypatch):
    app.jobs.append(make_job())
    drawing(monkeypatch)
    agent.step()
    headers = app.sent("result/")[1]
    assert headers["X-Draw-Seconds"] == "0.00" and "X-Scene-Notes" not in headers


def test_every_fault_of_a_block_scene_reaches_the_app(app, agent, monkeypatch):
    """고칠 점 목록은 Claude에게 가므로 1600자에서 자르지 않는다. 토큰은 여전히 가린다."""
    faults = [f"acts[{i}](grab): dog가 'bowl'에서 {i}.0m 떨어져 있어요. 앞에 walk를 넣어 주세요 {TOKEN if i == 3 else ''}" for i in range(60)]

    def draw(*_, **__):
        raise runner.JobError("recipe", " / ".join(faults))
    monkeypatch.setattr(runner, "draw", draw)
    app.jobs.append({**make_job(), "blocks": {"version": 1}})
    agent.step()
    said = json.loads(app.sent("fail/")[2])
    assert said["code"] == "recipe" and "acts[59](grab)" in said["detail"] and TOKEN not in said["detail"] and len(said["detail"]) <= 8000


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


def test_after_picture_is_fetched_only_when_asked(app, agent, monkeypatch):
    """속이 드러나는 장면이면 뒤 그림도 받아 그리는 쪽에 넘기고, 끝나면 지운다. 예전 앱의 일에는 after가 없다."""
    drawing(monkeypatch)
    fake, seen = runner.draw, []

    def draw(job, *args, **kwargs):
        seen.append(Path(job["after_file"]).read_bytes() if job.get("after_file") else None)
        return fake(job, *args, **kwargs)
    monkeypatch.setattr(runner, "draw", draw)
    app.jobs += [make_job(after=True, closeup=False), make_job(after=False), make_job()]
    for _ in range(3):
        agent.step()
    assert seen == [b"inside", None, None] and app.paths("after/") == ["after/job-1"]
    assert app.sent("after/")[1]["X-Claim-Token"] == "claim-1"
    assert not list((agent.dir / "work").iterdir())


def test_effect_the_picture_could_not_take_is_told(app, agent, monkeypatch):
    """그림에 맞는 자리가 없어 건너뛴 효과의 이름을 결과와 함께 알린다(#145). 다른 경고는 싣지 않는다."""
    warnings = ["effects[1](reveal): 그 자리에서 앞뒤 그림이 다른 곳이 없어 건너뜀", "그림이 작아요"]
    monkeypatch.setitem(INFO, "warnings", warnings)
    app.jobs.append(make_job())
    drawing(monkeypatch)
    agent.step()
    assert app.sent("result/")[1]["X-Skipped-Effects"] == "reveal"


def test_why_the_cars_went_less_is_told(app, agent, monkeypatch):
    """물체의 거리를 줄이거나 세운 까닭도 알린다(#171). 다른 효과의 경고는 싣지 않고, 없으면 비운다."""
    monkeypatch.setitem(INFO, "warnings", ["effects[0](move): 도로를 알아보지 못해 거리를 줄임", "그림이 작아요",
                                           "effects[2](reveal): 그 자리에서 앞뒤 그림이 다른 곳이 없어 건너뜀", "effects[0](move): 도로 안에서 갈 곳이 없어 1개를 세워 둠"])
    drawing(monkeypatch)
    app.jobs.append(make_job(kind="preview"))
    agent.step()
    sent = app.sent("result/")[1]
    assert sent["X-Move-Notes"].isascii() and sent["X-Skipped-Effects"] == "reveal"
    assert unquote(sent["X-Move-Notes"]).split("\n") == ["도로를 알아보지 못해 거리를 줄임", "도로 안에서 갈 곳이 없어 1개를 세워 둠"]
    assert motion_agent.move_notes(None) == "" and len(unquote(motion_agent.move_notes([f"effects[0](move): {i} " + "가" * 90 for i in range(9)]))) <= 400


def test_missing_after_picture_is_told(app, agent, monkeypatch):
    drawing(monkeypatch)
    app.jobs.append(make_job(after=True))
    app.answers["after/"] = [422]
    agent.step()
    assert json.loads(app.sent("fail/")[2])["code"] == "source"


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
    code = (f"import sys;sys.path.insert(0,{str(SCRIPTS)!r})\nfrom motion import system\n"
            "import json,subprocess,time,os\np=subprocess.Popen(['sleep','60'])\n"
            "print(json.dumps({'started':True,'watch':[p.pid,system.born(p.pid)],'me':os.getpid()}),flush=True)\ntime.sleep(60)")
    with pytest.raises(runner.JobError) as error:
        runner.run(script(tmp_path, code), 1.5, lambda r: pids.extend((r["me"], r["watch"][0])))
    assert error.value.code == "slow" and len(pids) == 2 and all(gone(p) for p in pids)


@pytest.mark.skipif(sys.platform == "win32", reason="실행기를 흉내 낸다")
def test_memory_counts_the_real_python_behind_a_launcher(tmp_path):
    """Windows venv의 python.exe는 진짜 파이썬을 띄우는 실행기라, 그것만 재면 깊이 계산이 4MB로 나왔다."""
    inner = (f"import sys;sys.path.insert(0,{str(SCRIPTS)!r})\nfrom motion import system\nimport json,time\n"
             "print(json.dumps({'watch':system.me()}),flush=True)\nx=bytearray(150<<20)\nfor i in range(0,len(x),4096): x[i]=1\ntime.sleep(.8)")
    outer = f"import subprocess,sys\nsys.exit(subprocess.call([sys.executable,'-c',{inner!r}]))"
    assert runner.run(script(tmp_path, outer), 20)[3] > 150


HOG = f"""import sys;sys.path.insert(0,{str(SCRIPTS)!r})
from motion import system
import json,time
print(json.dumps({{'watch':system.me()}}),flush=True)
x=bytearray(120<<20)
for i in range(0,len(x),4096): x[i]=1
time.sleep(30)"""  # 스스로 번호를 알린다: Windows venv의 python.exe는 실행기라 그것만 재면 못 잡는다


def test_memory_hog_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "MEMORY_STOP", 60)
    with pytest.raises(runner.JobError) as error:
        runner.run(script(tmp_path, HOG), 20)
    assert error.value.code == "memory" and not isinstance(error.value, runner.LowMemory)


def test_low_laptop_memory_stops_the_job(tmp_path, monkeypatch):
    """내가 적게 쓰더라도 노트북 전체가 모자라면 멈춘다. 잠깐 출렁인 것은 넘긴다."""
    monkeypatch.setattr(runner.system, "free_mb", iter([300, 300, 900, *[900] * 500]).__next__)
    assert runner.run(script(tmp_path, "import time;time.sleep(1.2)"), 20)[0] == 0
    monkeypatch.setattr(runner.system, "free_mb", lambda: 350)
    begun = time.monotonic()
    with pytest.raises(runner.LowMemory) as error:
        runner.run(script(tmp_path, "import time;time.sleep(30)"), 20)
    assert error.value.code == "memory" and "350MB" in str(error.value) and time.monotonic() - begun < 10


def test_low_memory_in_depth_does_not_go_on_drawing(tmp_path, monkeypatch):
    """깊이를 재다 노트북 메모리가 바닥나면 입체감만 빼고 이어 그리지 않고 일을 멈춘다."""
    def low(*_, **__):
        raise runner.LowMemory("memory", "여유 없음")
    (tmp_path / "a.png").write_bytes(b"x")
    (tmp_path / "m.onnx").write_bytes(b"x")
    monkeypatch.setattr(runner, "run", low)
    with pytest.raises(runner.LowMemory):
        runner.depth_file(tmp_path / "a.png", tmp_path / "depth", tmp_path / "m.onnx")


@pytest.mark.parametrize("remote", [True, False])
def test_selftest_explains_remote_desktop(monkeypatch, tmp_path, capsys, remote):
    monkeypatch.setattr(motion_agent.system, "remote_session", lambda: remote)
    monkeypatch.setattr(motion_agent.subprocess, "run", lambda *_, **__: SimpleNamespace(stdout="", stderr="cannot create context"))
    assert motion_agent.selftest(SimpleNamespace(state_dir=tmp_path, model=None, small=False, limit=None)) == 1
    out = capsys.readouterr().out
    assert "cannot create context" in out and ("원격 데스크톱" in out) == remote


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


# ---- 검토에서 나온 것
def test_other_program_with_reused_number_is_left_alone(tmp_path):
    """ffmpeg가 끝난 뒤 그 번호를 다른 프로그램이 쓰고 있어도 끄지 않는다(시작한 때로 가린다)."""
    import subprocess
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        said = json.dumps({"ok": True, "watch": [other.pid, 12345]})
        assert runner.run(script(tmp_path, f"print({said!r})"), 20)[0] == 0
        assert other.poll() is None
        system.stop(other.pid, system.born(other.pid))
        assert other.wait(10) != 0
    finally:
        other.kill()


def test_locked_leftover_does_not_hide_the_reason(tmp_path, monkeypatch):
    """Windows에서 끈 ffmpeg가 파일을 아직 잡고 있어도 진짜 까닭(slow)이 앱에 간다."""
    def slow(*args, **kwargs):
        raise runner.JobError("slow", "느림")

    def locked(self, missing_ok=False):
        raise PermissionError(32, "사용 중")
    monkeypatch.setattr(runner, "run", slow)
    monkeypatch.setattr(Path, "unlink", locked)
    with pytest.raises(runner.JobError) as error:
        runner.draw(make_job(), tmp_path / "a.png", tmp_path / "out.mp4", tmp_path, None)
    assert error.value.code == "slow"


def test_long_silent_setup_is_not_called_stuck(tmp_path, monkeypatch):
    """물체 오리기·컴파일처럼 그리기 전에 말이 없는 시간은 멈춘 것이 아니다. 그리다가 조용해지면 멈춘 것이다."""
    monkeypatch.setattr(runner, "STALL", .5)
    assert runner.run(script(tmp_path, "import time\ntime.sleep(1.2)\nprint('{\"ok\":true}')"), 20)[1] == {"ok": True}
    with pytest.raises(runner.JobError) as error:
        runner.run(script(tmp_path, "import time\nprint('{\"done\":1,\"total\":9}',flush=True)\ntime.sleep(20)"), 20)
    assert error.value.code == "slow"


@pytest.mark.parametrize("answer", ["html", 500, 400])
def test_strange_answers_do_not_end_the_program(app, agent, monkeypatch, answer):
    """오류 쪽지(HTML)나 500 한 번에 꺼지면 실행기가 다음 로그인까지 다시 켜지 않는 일이 있었다."""
    if answer == "html":
        real, first = agent.api.post, [True]

        def post(path, data=None):
            if first and first.pop():
                return json.loads("<html>")
            return real(path, data)
        monkeypatch.setattr(agent.api, "post", post)
    else:
        app.answers["heartbeat"] = [answer]
    turns = []

    def sleep(seconds):
        turns.append(seconds)
        if len(turns) == 2:
            raise KeyboardInterrupt
    monkeypatch.setattr(motion_agent.time, "sleep", sleep)
    with pytest.raises(KeyboardInterrupt):
        agent.serve()
    assert turns == [2, motion_agent.IDLE_POLL] and app.paths("claim")


@pytest.mark.parametrize("code, told", [(500, True), (404, False), (409, False)])
def test_source_failure_is_told(app, agent, code, told):
    app.jobs.append(make_job())
    app.answers["source/"] = [code]
    agent.step()
    assert bool(app.paths("fail/")) is told
    if told:
        assert json.loads(app.sent("fail/")[2])["code"] == "source"


def test_claim_carries_the_promised_fields(app, agent):
    agent.step()
    body = json.loads(app.sent("claim")[2])
    assert body["protocol_version"] == 1 and re.fullmatch(r"[0-9a-f]{32}", body["request_id"])


@pytest.mark.parametrize("name, broken, code", [
    ("NVIDIA GeForce GTX 1050/PCIe/SSE2", False, 0), ("Intel(R) UHD Graphics 630", False, 3), ("Intel(R) UHD Graphics 630", True, 1)])
def test_selftest_shouts_when_not_nvidia(monkeypatch, tmp_path, capsys, name, broken, code):
    """노트북에는 그래픽이 두 개다. 내장 그래픽으로 그리면 다른 것이 안 되더라도 꼭 크게 알린다."""
    found = json.dumps({"renderer": name, "version": "4.6", "exe": "x.exe", "ffmpeg": "ok", "ffmpeg_ok": True})

    def probe(args, **_):
        Path(args[-1]).write_bytes(b"png")
        return SimpleNamespace(stdout=found, stderr="")

    def draw(*_, **__):
        if broken:
            raise runner.JobError("engine", "안 그려짐")
        return {"frames": 30, "fps": 40, "peak_mb": 500}
    monkeypatch.setattr(motion_agent.subprocess, "run", probe)
    monkeypatch.setattr(motion_agent.runner, "depth_file", lambda *_: (tmp_path / "d.npy", 300))
    monkeypatch.setattr(motion_agent.runner, "draw", draw)
    (tmp_path / "m.onnx").write_bytes(b"x")
    args = SimpleNamespace(state_dir=tmp_path, model=tmp_path / "m.onnx", small=False, limit=None)
    assert motion_agent.selftest(args) == code
    assert ("NVIDIA 그래픽이 아니라 'Intel" in capsys.readouterr().out) == (code != 0)


@pytest.mark.parametrize("error", [runner.JobError("engine", "블록 안 됨"), OSError("디스크")])
def test_selftest_passes_when_only_block_scenes_fail(monkeypatch, tmp_path, capsys, error):
    """블록 장면만 안 되면 알리고 통과한다. 여기서 실패로 끝내면 설치기가 멀쩡한 프로그램을 꺼 둔다."""
    found = json.dumps({"renderer": "NVIDIA GeForce GTX 1050", "version": "4.6", "exe": "x.exe", "ffmpeg": "ok", "ffmpeg_ok": True})

    def draw(job, *_, **__):
        if job.get("blocks"):
            raise error
        return {"frames": 30, "fps": 40, "peak_mb": 500}
    monkeypatch.setattr(motion_agent.subprocess, "run", lambda args, **_: Path(args[-1]).write_bytes(b"png") and SimpleNamespace(stdout=found, stderr=""))
    monkeypatch.setattr(motion_agent.runner, "depth_file", lambda *_: (tmp_path / "d.npy", 300))
    monkeypatch.setattr(motion_agent.runner, "draw", draw)
    (tmp_path / "m.onnx").write_bytes(b"x")
    assert motion_agent.selftest(SimpleNamespace(state_dir=tmp_path, model=tmp_path / "m.onnx", small=True, limit=None)) == 0
    said = capsys.readouterr().out
    assert "[블록]     안 됨(engine)" in said and "블록 장면만 안 돼요" in said


@pytest.mark.parametrize("error", [OverflowError("너무 큼"), RecursionError("끝없음"), AttributeError("없음")])
def test_anything_that_goes_wrong_is_reported(app, agent, monkeypatch, error):
    """생각 못 한 고장도 앱에 알린다. 알리지 않으면 같은 일이 끝없이 돌아온다."""
    app.jobs.append(make_job())
    drawing(monkeypatch, error)
    agent.step()
    body = json.loads(app.sent("fail/")[2])
    assert body["code"] == "engine" and type(error).__name__ in body["detail"]
