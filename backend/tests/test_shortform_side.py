"""숏폼이 Claude에게 겹쳐 묻기(이슈 #193, app/shortform/side.py): 무엇을 겹치고 무엇을 차례로 두는지, 그 사이의 그만두기·지우기·재시작·한도·시간 제한.

Claude는 답을 쥐고 있다가 시험이 놓아 줄 때 답한다(Gate). 고르는 스레드는 켜지 않고 side.step()으로 한 차례씩 돌린다(끝까지 가는 시험만 켠다)."""

import io
import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace

import pytest
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import delete, select

from app import models, ops, turns, worker, worker_state
from app.ai import claude_code, doll_look, pictures
from app.ai import doll as writer
from app.ai import motion as motion_writer
from app.ai import shortform as ai_shortform
from app.ai.base import AIQuotaError
from app.config import Settings, get_settings
from app.db import SessionLocal
from app.shortform import doll, final_review, jobs, motion, picture_review, providers
from app.shortform import side as side_module
from app.timeutil import as_utc, now
from tests import test_shortform_doll as dolls
from tests import test_shortform_motion as photos
from tests.test_shortform_doll import _env, client, renders  # noqa: F401  (픽스처 재사용)

M = models
LIMIT = claude_code.ClaudeLimitError("사용량 한도에 걸렸어요.")


class Call:
    def __init__(self, kind, text):
        self.kind, self.text, self.go, self.error = kind, text, threading.Event(), None
        self.scenes = [int(n) for n in re.findall(r"^\[(?:볼 )?장면 (\d+)\]", text, re.M)]


class Gate:
    """답을 쥐고 있는 가짜 Claude. calls는 물은 차례대로, let(번째)로 놓아 준다. open이면 바로 답한다."""

    def __init__(self):
        self.calls, self.lock, self.open, self.delay = [], threading.Lock(), False, 0.0
        self.places: dict[int, str] = {}  # 장면 → 곳(기본 home)
        self.doll, self.eyes = dolls.Claude(), dolls.Eyes()

    def write(self, parts) -> str:
        return self.answer("sheet" if any("[정할 것]" in p for p in parts) else "write", parts)

    def look(self, parts) -> str:
        return self.answer("look", parts)

    def photo(self, parts) -> str:
        return self.answer("review" if any("시험 그림입니다" in p for p in parts if isinstance(p, str)) else "plan", parts)

    def answer(self, kind, parts) -> str:
        call = Call(kind, "\n".join(p for p in parts if isinstance(p, str)))
        with self.lock:
            self.calls.append(call)
        if self.open:
            time.sleep(self.delay)
        else:
            assert call.go.wait(20), "놓아 주지 않은 답"
        if call.error:
            raise call.error
        with self.lock:
            if call.kind == "look":
                return self.eyes(parts)
            if call.kind == "sheet":
                answer = json.loads(self.doll(parts))
                answer["places"] = [*answer["places"], {"id": "yard", "kind": "yard"}]
                return json.dumps({**answer, "scenes": [{**s, "place": self.places.get(s["n"], "home")} for s in answer["scenes"]]})
            if call.kind == "write":
                return self.doll(parts)
            return json.dumps({"scenes": [{"n": n, **({"picture": "물", "recipe": photos.FLOW} if call.kind == "plan" else {"verdict": "ok", "score": 9})}
                                          for n in call.scenes]})

    def asked(self) -> list[tuple]:
        return [(call.kind, call.scenes) for call in self.calls]


def _until(true, seconds: float = 10.0) -> None:
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "기다려도 오지 않음"
        time.sleep(0.005)


class Line:
    """시험용 옆 줄: 한 차례씩 돌리고, 묻기 시작한 것이 Gate에 닿을 때까지 기다린다."""

    def __init__(self, gate, limit=3, **options):
        self.gate = gate
        self.side = worker.new_side(limit, **{"gap": 0.0, "free": lambda: None, **options})

    def step(self) -> list[tuple]:
        """한 차례. 이번에 새로 물은 것들(닿는 차례는 스레드마다 달라 정렬한다)."""
        before = len(self.gate.calls)
        running = len(self.side.asking)
        self.side.step()
        _until(lambda: len(self.gate.calls) - before >= len(self.side.asking) - running)
        return sorted(self.gate.asked()[before:])

    def let(self, kind: str = "", scenes: list | None = None, error: Exception | None = None) -> None:
        """쥐고 있는 답 하나(적은 것과 맞는 것)를 놓아 주고 저장이 끝날 때까지."""
        one, left = next(c for c in self.gate.calls if not c.go.is_set() and kind in ("", c.kind) and scenes in (None, c.scenes)), len(self.side.asking)
        one.error = error
        one.go.set()
        _until(lambda: len(self.side.asking) < left)


@pytest.fixture
def gate(monkeypatch):
    monkeypatch.setattr(writer.writer, "_fake", lambda: False)
    monkeypatch.setattr(picture_review, "on", lambda: True)
    monkeypatch.setattr(final_review, "anything", lambda: False)
    monkeypatch.setattr(motion, "_last_clean", float("-inf"))
    for name in ("process_post", "process_proofread", "process_store_lookup", "process_review", "process_collection", "process_clip"):
        monkeypatch.setattr(worker, name, lambda: False)  # 다른 시험 파일이 대기 줄에 남긴 글이 먼저 나가지 않게. 필요한 시험은 제 것으로 바꾼다
    made = Gate()
    for module, answer in ((writer, made.write), (doll_look, made.look), (motion_writer, made.photo)):
        monkeypatch.setattr(module, "_ask", answer)
    yield made
    for call in made.calls:  # 남은 스레드를 놓아 준다
        call.go.set()
    _until(lambda: not [t for t in threading.enumerate() if t.name.startswith("shortform-")])


@pytest.fixture
def program(client):  # noqa: F811
    """인형 장면과 사진 장면을 다 그리는 가짜 노트북."""
    made = dolls.Program(client)
    made.beat()

    def draw(limit: int = 99) -> list[tuple]:
        drawn = []
        while len(drawn) < limit:
            job, token = made.claim()
            if job is None:
                break
            (dolls.Program.send if "blocks" in job else photos.Program.send)(made, job, token)
            drawn.append((job["kind"], job["scene"]))
        return drawn

    made.draw = draw
    return made


def _doll(client, count: int) -> int:  # noqa: F811
    """대본을 승인한 인형 편(움직임 걸음이 열려 있다)."""
    sf_id = dolls._make(min(count, 6))
    if count > 6:
        with SessionLocal() as session:
            sf = session.get(M.Shortform, sf_id)
            sf.scenes = [{**sf.scenes[0], "n": n, "text": f"강아지가 가요 {n}"} for n in range(1, count + 1)]
            session.commit()
    dolls._act(client, sf_id, "approve-script")
    with SessionLocal() as session:
        if motion.open_run(session, sf_id) is None:
            assert worker.process_shortform() is True
    return sf_id


def _photo(client, count: int) -> int:  # noqa: F811
    sf_id = photos._make(client, count)
    photos._start(client, sf_id)
    return sf_id


def _run_of(sf_id: int) -> M.ShortformMotionRun:
    with SessionLocal() as session:
        run = motion.latest_run(session, sf_id)
        session.expunge_all()
        return run


# ---------- 이어짐: 무엇을 겹치고 무엇을 차례로 두나 ----------

def test_doll_scenes_of_one_place_are_written_in_order(client, gate, program):  # noqa: F811
    """등장인물표는 혼자, 설명은 앞 장면을 보고 이어 쓴다. 겹치는 것은 그 앞 시험 그림 보기와 다음 장면 쓰기."""
    _doll(client, 6)
    line = Line(gate)
    assert line.step() == [("sheet", gate.calls[0].scenes)] and line.step() == []
    line.let()
    assert line.step() == [("write", [1, 2, 3])] and line.step() == []  # 4는 3이 어떻게 끝나는지 보고 쓴다
    line.let()
    assert line.step() == [("write", [4, 5, 6])]
    assert "[바로 앞 장면 3의 설명" in gate.calls[-1].text and "아직 쓰는 중" not in gate.calls[-1].text
    assert program.draw() == [("preview", 1), ("preview", 2), ("preview", 3)]
    assert line.step() == [("look", [1, 2, 3])]


def test_next_scene_waits_while_the_one_before_is_being_judged(client, gate, program):  # noqa: F811
    """앞 장면의 시험 그림을 보는 중이면 다음 장면을 쓰지 않는다: 고치게 되면 끝나는 모습이 달라진다."""
    _doll(client, 6)
    line = Line(gate)
    line.step(), line.let(), line.step(), line.let()
    program.draw()
    assert line.step() == [("look", [1, 2, 3])] and line.step() == []
    gate.eyes.verdicts = {3: [{"ok": False, "problems": ["작아요"], "fix": "크게", "better": 2}]}
    line.let()
    assert line.step() == [("write", [3, 4, 5])]


def test_doll_scenes_start_apart_where_the_place_changes(client, gate, program):  # noqa: F811
    _doll(client, 6)
    gate.places = {4: "yard", 5: "yard", 6: "yard"}
    line = Line(gate)
    line.step(), line.let()
    assert line.step() == [("write", [1, 2, 3]), ("write", [4, 5, 6])]
    first, second = sorted(gate.calls[1:], key=lambda call: call.scenes)
    assert "아직 쓰는 중" not in first.text
    assert "바로 앞 장면 3은 아직 쓰는 중이고, 다른 곳(home)" in second.text and "일 3" in second.text


def test_place_change_waits_when_nobody_looks_at_the_pictures(client, gate, program, monkeypatch):  # noqa: F811
    """어긋난 것을 잡아 줄 눈이 꺼져 있으면 곳이 바뀌어도 앞 장면을 기다린다."""
    monkeypatch.setattr(picture_review, "on", lambda: False)
    _doll(client, 6)
    gate.places = {4: "yard", 5: "yard", 6: "yard"}
    line = Line(gate)
    line.step(), line.let()
    assert line.step() == [("write", [1, 2, 3])]


def test_new_people_are_met_one_answer_at_a_time(client, gate, program):  # noqa: F811
    """새 인물을 받는 동안에는 곳이 바뀌어도 하나씩: 두 답이 같은 사람을 다르게 지어내지 않게."""
    sf_id = _doll(client, 6)
    gate.places = {4: "yard", 5: "yard", 6: "yard"}
    line = Line(gate)
    line.step(), line.let()
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        sf.options = {**sf.options, doll.KEY: {**sf.options[doll.KEY], "open": True}}
        session.commit()
    assert line.step() == [("write", [1, 2, 3])]


def test_distant_fixes_overlap_but_neighbours_wait(client, gate, program):  # noqa: F811
    """고쳐 쓰기: 떨어진 장면은 함께, 답을 기다리는 장면에 닿은 장면은 그 답을 보고."""
    _doll(client, 6)
    line = Line(gate)
    line.step(), line.let(), line.step(), line.let(), line.step(), line.let()
    bad = {"ok": False, "problems": ["작아요"], "fix": "크게", "better": 2}
    gate.eyes.verdicts = {1: [bad], 3: [bad], 6: [bad]}
    program.draw()
    assert line.step() == [("look", [1, 2, 3]), ("look", [4, 5, 6])]
    line.let("look", [1, 2, 3])
    assert line.step() == [("write", [1])]  # 3은 보는 중인 4에 닿았다
    line.let("look", [4, 5, 6])
    assert line.step() == [("write", [3]), ("write", [6])]


def test_things_built_meanwhile_are_worn_when_saving(client, gate, program, monkeypatch):  # noqa: F811
    """함께 쓰던 다른 장면이 등장인물표의 물건을 바꿨으면, 저장할 때 지금 표의 모양으로 다시 입힌다."""
    sf_id = _doll(client, 6)
    gate.places = {4: "yard", 5: "yard", 6: "yard"}
    line = Line(gate)
    line.step(), line.let(), line.step()
    with SessionLocal() as session:
        sf = session.get(M.Shortform, sf_id)
        state = json.loads(json.dumps(sf.options[doll.KEY]))
        state["sheet"]["things"]["bowl"]["color"] = "blue"
        sf.options = {**sf.options, doll.KEY: state}
        session.commit()
    line.let("write", [4, 5, 6])
    colors = {n: row.recipe["blocks"]["things"][0]["color"] for n, row in photos._rows(sf_id).items() if row.recipe}
    assert colors == {4: "blue", 5: "blue", 6: "blue"}


def test_picture_after_a_place_change_waits_for_the_ending_before_it(client, gate, program):  # noqa: F811
    """곳이 바뀌는 데서 뒤 묶음(4~6)이 먼저 와도, 4의 그림은 3이 끝난 모습이 그려진 뒤에 나란히 본다."""
    _doll(client, 6)
    gate.places = {4: "yard", 5: "yard", 6: "yard"}
    line = Line(gate)
    line.step(), line.let(), line.step()
    line.let("write", [4, 5, 6])
    program.draw()
    assert line.step() == []
    line.let("write", [1, 2, 3])
    assert line.step() == []  # 써졌지만 아직 안 그려졌다
    program.draw()
    assert line.step() == [("look", [1, 2, 3]), ("look", [4, 5, 6])]
    line.let("look", [4, 5, 6])
    assert len(gate.eyes.pictures[-1]) == 6  # 장면마다 제 그림과 앞 장면이 끝난 모습


def test_photo_scenes_next_to_an_open_question_wait(client, gate, program):  # noqa: F811
    """사진 편: 이웃 장면의 카메라를 보고 정하므로 묻는 중인 장면의 바로 옆(5)은 나중에, 떨어진 것(6)은 함께."""
    _photo(client, 6)
    line = Line(gate)
    assert line.step() == [("plan", [1, 2, 3, 4]), ("plan", [6])]
    line.let(), line.let()
    assert line.step() == [("plan", [5])]
    assert "앞 장면" in gate.calls[-1].text and "뒤 장면" in gate.calls[-1].text


# ---------- 다른 편·다른 일 ----------

def test_two_shortforms_share_the_seats(client, gate, program):  # noqa: F811
    """묻는 것이 적은 편부터. 동시에 묻는 수를 넘지 않고, 같은 줄을 둘이 묻지 않는다."""
    first, second = _photo(client, 6), _photo(client, 6)
    line = Line(gate)
    line.step()
    counts = Counter(one.shortform_id for one in line.side.asking)
    assert len(line.side.asking) == 3 and set(counts) == {first, second} and line.step() == []
    rows = [row for one in line.side.asking for row in one.rows]
    assert len(rows) == len(set(rows))


def test_short_steps_of_others_do_not_wait_for_claude(client, gate, program, renders):  # noqa: F811
    """이슈의 2번: 인스타 편이 Claude를 기다리는 동안 강아지 편의 목소리·묶기가 끝난다."""
    _photo(client, 4)
    line = Line(gate)
    line.step()
    other = photos._make(client, 1)
    photos._act(client, other, "render", voice_mode="none", again=True, motion=False)
    assert worker.process_beside(line.side) is True  # 목소리
    assert photos._get(client, other)["status"] == "render_queued"
    assert worker.process_beside(line.side) is True  # 묶기는 제 스레드에서
    _until(lambda: not line.side.rendering)
    assert photos._get(client, other)["status"] == "final_review" and not gate.calls[0].go.is_set()


def test_other_work_goes_first_and_no_new_question_starts(client, gate, program, monkeypatch):  # noqa: F811
    """블로그 글 같은 숏폼이 아닌 일이 먼저고, 그 일을 하는 동안에는 새로 묻지 않는다(구독 한도를 먼저 쓰지 않게)."""
    _photo(client, 6)
    line, seen = Line(gate), []

    def post():
        seen.append(("post", line.step()))
        return True

    monkeypatch.setattr(worker, "process_post", post)
    assert worker.process_beside(line.side) is True
    assert seen == [("post", [])] and len(line.step()) == 2


def test_steps_with_codex_run_one_at_a_time(client, gate, program, monkeypatch):  # noqa: F811
    """대본·그림 걸음은 Codex를 부를 수 있어 함께 하지 않는다. 움직임을 묻는 것과는 겹친다."""
    _photo(client, 4)
    waiting, ran = threading.Event(), []

    def step(claimed, on_pause):
        ran.append(claimed)
        waiting.wait(10)

    claims = [(91, "research"), (92, "script")]
    monkeypatch.setattr(jobs, "claim_next", lambda only: claims.pop(0) if claims else None)
    line = Line(gate)
    line.side.run_step = step
    line.side.step()
    _until(lambda: ran and gate.calls)
    line.side.step()
    assert ran == [(91, "research")] and len(line.side.asking) == 2
    waiting.set()
    _until(lambda: len(line.side.asking) == 1)
    line.side.step()
    _until(lambda: len(ran) == 2)


def test_place_in_line_counts_only_the_same_line(client, monkeypatch):  # noqa: F811
    """화면의 '앞에 몇 개': 겹쳐 묻는 동안 목소리 걸음은 대본 걸음을 기다리지 않는다."""
    first, second = photos._make(client, 1), photos._make(client, 1)
    with SessionLocal() as session:
        for sf_id, status, ago in ((first, M.SF_RESEARCH_QUEUED, 60), (second, M.SF_VOICE_QUEUED, 0)):
            sf = session.get(M.Shortform, sf_id)
            sf.status, sf.queued_at = status, now() - timedelta(seconds=ago)
        session.commit()
        sf = session.get(M.Shortform, second)
        assert jobs.queue_ahead(session, sf) == 0
        monkeypatch.setattr(get_settings(), "shortform_asks", 1)
        assert jobs.queue_ahead(session, sf) == 1


# ---------- 도중에 바뀐 것 ----------

@pytest.mark.parametrize("how", ["back", "cancel", "delete"])
def test_answers_after_leaving_are_dropped(client, gate, program, how):  # noqa: F811
    """겹쳐 묻는 도중 되돌리기·그만두기·지우기: 두 답 모두 버리고, 다른 편은 그대로 간다."""
    sf_id, other = _photo(client, 6), _photo(client, 1)
    line = Line(gate)
    line.step()
    assert len(line.side.asking) == 3
    if how == "delete":
        assert client.delete(f"/api/shortforms/{sf_id}").status_code == 204
    else:
        photos._act(client, sf_id, how, **({"to": "voice"} if how == "back" else {}))
    for _ in range(3):
        line.let()
    assert line.step() == []
    with SessionLocal() as session:
        assert motion.open_run(session, sf_id) is None
    if how != "delete":
        assert not any(row.recipe for row in photos._rows(sf_id).values())
    assert photos._rows(other)[1].recipe


def test_dead_worker_asks_again_and_a_live_one_is_not_disturbed(client, gate, program):  # noqa: F811
    """워커가 죽었다 켜지면(기억이 빈 새 옆 줄) 답을 못 받은 장면을 다시 묻는다. 살아 있는 동안의 복구는 하는 중인 편을 건드리지 않는다."""
    sf_id = _photo(client, 6)
    line = Line(gate)
    line.step()
    assert line.side.when_quiet(lambda: pytest.fail("묻는 중에는 하지 않는다")) is False
    working = photos._make(client, 1)
    with SessionLocal() as session:
        session.get(M.Shortform, working).status = M.SF_VOICE_WORKING
        session.commit()
    worker.recover_interrupted(shortforms=False)
    assert photos._get(client, working)["status"] == M.SF_VOICE_WORKING
    again = Line(gate)
    assert again.step() == [("plan", [1, 2, 3, 4]), ("plan", [6])]
    worker.recover_interrupted()
    assert photos._get(client, working)["status"] == M.SF_VOICE_QUEUED
    assert set(photos._states(sf_id).values()) == {M.MOTION_PLAN}


@pytest.mark.parametrize("error", [LIMIT, claude_code.ClaudeLoginError("로그인이 풀렸어요.")])
def test_one_refusal_rests_every_shortform(client, gate, program, monkeypatch, error):  # noqa: F811
    """한도·로그인: 하나가 거절되면 다른 편까지 새로 묻지 않는다. 이미 온 답은 쓴다. 쉬고 나면 이어서."""
    doll_id, photo_id = _doll(client, 6), _photo(client, 4)
    gate.places = {4: "yard", 5: "yard", 6: "yard"}
    line = Line(gate)
    line.step()
    line.let("sheet")
    assert line.step() == [("write", [1, 2, 3]), ("write", [4, 5, 6])] and len(line.side.asking) == 3
    line.let("write", [1, 2, 3], error)
    assert doll.resting() and line.step() == []
    line.let("write"), line.let("plan")
    program.draw()
    assert line.step() == [] and line.step() == []
    states = photos._states(doll_id)
    assert {states[1], states[2], states[3]} == {M.MOTION_PLAN} and all(photos._rows(doll_id)[n].recipe for n in (4, 5, 6))
    assert str(error) in dolls._get(client, doll_id)["error"]  # 함께 묻던 답이 와도 알림은 남는다
    assert set(photos._states(photo_id).values()) == {M.MOTION_REVIEW}
    monkeypatch.setattr(doll, "_rest_until", 0.0)
    asked = line.step()
    assert ("write", [1, 2, 3]) in asked and ("review", [1, 2, 3, 4]) in asked


def test_photo_refusal_rests_too(client, gate, program):  # noqa: F811
    _photo(client, 4), _photo(client, 4), _photo(client, 4)
    line = Line(gate, limit=2)
    line.step()
    line.let(error=LIMIT)
    assert doll.resting() and line.step() == [] and len(gate.calls) == 2


def test_refusal_while_only_fixing_rests_too(client, gate, program):  # noqa: F811
    """고쳐 쓰던 장면뿐이라 모두 예전 것으로 가더라도, 한도에 걸렸으면 다른 편까지 쉰다."""
    doll_id = _doll(client, 3)
    line = Line(gate)
    line.step(), line.let(), line.step(), line.let()
    gate.eyes.verdicts = {2: [{"ok": False, "problems": ["작아요"], "fix": "크게", "better": 2}]}
    program.draw()
    line.step(), line.let()
    assert line.step() == [("write", [2])]
    _photo(client, 4)
    line.let(error=LIMIT)
    assert doll.resting() and line.step() == [] and photos._rows(doll_id)[2].recipe


@pytest.mark.parametrize("ask", [lambda: ai_shortform.claude_parts(["글"], "지시", 5), lambda: claude_code.run_text("글")])
def test_swallowed_refusal_is_still_heard(gate, monkeypatch, tmp_path, ask):
    """완성본 검수·주석·소리처럼 오류를 삼키고 가는 곳에서 난 한도도 옆 줄이 듣는다: 부르는 자리에서 알린다."""
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\ncat >/dev/null\necho 'usage limit reached' >&2\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setattr(get_settings(), "claude_bin", str(fake))
    monkeypatch.setattr(get_settings(), "claude_code_oauth_token", "test-token")
    side = worker.new_side(2, gap=0.0, free=lambda: None).start()
    try:
        with pytest.raises(claude_code.ClaudeLimitError):
            ask()
        assert doll.resting()
    finally:
        side.stop()
    monkeypatch.setattr(doll, "_rest_until", 0.0)
    with pytest.raises(claude_code.ClaudeLimitError):
        ask()
    assert not doll.resting()  # 옆 줄이 없으면(값 1) 예전 그대로


def test_final_check_refusal_rests(client, gate, program, renders, monkeypatch, tmp_path):  # noqa: F811
    """완성본 검수가 한도에 걸리면 검수는 '못 봄'으로 넘기고 모두 쉰다."""
    sf_id = photos._make(client, 1)
    photos._act(client, sf_id, "render", voice_mode="none", again=True, motion=False)
    assert worker.process_shortform() and worker.process_shortform()
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\ncat >/dev/null\necho 'usage limit reached' >&2\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setattr(get_settings(), "claude_bin", str(fake))
    monkeypatch.setattr(get_settings(), "claude_code_oauth_token", "test-token")
    monkeypatch.setattr(final_review.opening, "change", lambda video: 99.0)
    monkeypatch.setattr(final_review.opening, "sheet", lambda video: b"x")
    line = Line(gate)
    monkeypatch.setattr(claude_code, "on_refused", line.side._refused)
    monkeypatch.setattr(final_review, "anything", lambda: True)
    line.side.step()
    _until(lambda: not line.side.asking)
    assert doll.resting()


def test_main_line_rests_without_holding_the_heavy_lock(client, gate, program, monkeypatch):  # noqa: F811
    """블로그 글이 한도에 걸려 워커가 쉬는 동안에도 영상 묶기는 turns.HEAVY를 다시 잡아 끝난다(배포가 기다리지 않게)."""
    line, free = Line(gate), []

    def pause(seconds, message):
        with ThreadPoolExecutor(1) as pool:  # 다른 스레드(묶기)가 잡을 수 있는가
            free.append((seconds, message, pool.submit(turns.HEAVY._lock.acquire, timeout=0.5).result()))
        turns.HEAVY._lock.release()
        assert line.step() == []  # 쉬는 동안 새로 묻지 않는다
        monkeypatch.setattr(worker, "_rested", time.monotonic())

    class Job(worker._AIJob):
        name, stage = "글", "draft"
        started_message, heartbeat = "", (None, "글 쓰는 중")

        def prepare(self, session):
            return True

        def call(self):
            raise AIQuotaError("한도")

        def locked(self, session, log):
            return object()

        def is_stale(self, session, row):
            return False

        def requeue(self, row, failure):
            pass

    _photo(client, 4)
    jobs_left = [Job(1, "post-1")]
    monkeypatch.setattr(worker, "_pause", pause)
    monkeypatch.setattr(worker, "process_post", lambda: bool(jobs_left) and worker._run_guarded(jobs_left.pop()))
    assert worker.process_beside(line.side) is True and line.step() == []
    assert worker.process_beside(line.side) is True
    assert free == [(worker.QUOTA_PAUSE_SECONDS, "한도", True)]
    worker.process_beside(line.side)
    assert len(free) == 1 and len(line.step()) == 1


def test_codex_refusal_rests_the_worker_once(client, gate, program, monkeypatch):  # noqa: F811
    """옆 줄의 Codex 한도·로그인은 본 줄이 한 번만 쉰다. 같은 까닭으로 늦게 온 부탁은 지운다."""
    rested = []

    def pause(seconds, message):
        rested.append((seconds, message))
        monkeypatch.setattr(worker, "_rested", time.monotonic())

    monkeypatch.setattr(worker, "_pause", pause)
    _photo(client, 4)
    line = Line(gate)
    line.side.want_pause(60, "로그인")
    line.side.want_pause(1800, "한도")
    assert line.step() == []  # 쉴 때까지 새로 묻지 않는다
    assert worker.process_beside(line.side) is True and rested == [(1800, "한도")]
    worker.process_beside(line.side)
    assert len(rested) == 1 and len(line.step()) == 1


# ---------- 시계 ----------

def test_clock_stops_while_a_shortform_waits_for_a_seat(client, gate, program):  # noqa: F811
    """자리가 없어 못 묻는 편의 시간은 세지 않고, 제 답을 기다리는 편의 시간은 센다."""
    first, second = _photo(client, 4), _photo(client, 4)
    line = Line(gate, limit=1)
    line.step()
    assert [one.shortform_id for one in line.side.asking] == [first]
    with SessionLocal() as session:  # 100초가 지난 셈
        for run in session.scalars(select(M.ShortformMotionRun)).all():
            run.started_at = as_utc(run.started_at) - timedelta(seconds=100)
        session.commit()
    line.step()
    with SessionLocal() as session:
        spent = [motion.elapsed(session, _run_of(sf_id).id) for sf_id in (first, second)]
    assert spent[0] >= 100 and spent[1] < 5


def test_time_limit_still_ends_an_episode_while_asking(client, gate, program, monkeypatch):  # noqa: F811
    """묻는 도중 시간이 다 되면 그 편은 끝나고, 늦게 온 답은 버린다."""
    sf_id = _photo(client, 4)
    line = Line(gate)
    line.step()
    with SessionLocal() as session:
        run = session.get(M.ShortformMotionRun, _run_of(sf_id).id)
        run.started_at = as_utc(run.started_at) - timedelta(minutes=get_settings().shortform_motion_budget_minutes + 30)
        session.commit()
    line.step()
    ended = photos._states(sf_id)
    assert M.MOTION_PLAN not in ended.values()
    line.let()
    assert photos._states(sf_id) == ended


def test_clock_reading_failure_does_not_stop_the_line(client, gate, program, monkeypatch):  # noqa: F811
    """시계를 읽다 DB가 끊겨도 다음 차례에 이어 간다."""
    _photo(client, 4), _photo(client, 4)
    line = Line(gate, limit=1)

    def broken(session, run_id):
        raise OSError("DB 끊김")

    with monkeypatch.context() as patch:
        patch.setattr(motion, "elapsed", broken)
        with pytest.raises(OSError):
            line.side.step()
    _until(lambda: gate.calls)
    line.let()
    assert len(line.step()) == 1


# ---------- 메모리·보내기·자물쇠 ----------

def test_asks_outside_the_line_take_a_seat(client, gate, program):  # noqa: F811
    """묶기 안의 소리·주석과 클립 대본도 함께 세어 SHORTFORM_ASKS를 넘지 않는다. 기다리는 동안 옆 줄이 먼저 앉지 않는다."""
    _photo(client, 6), _photo(client, 4)
    line = Line(gate, limit=2)
    line.step()
    seated, leave = threading.Event(), threading.Event()

    def outside():
        with line.side.seat():
            seated.set()
            leave.wait(10)

    thread = threading.Thread(target=outside)
    thread.start()
    assert not seated.wait(0.3) and line.step() == []
    line.let()
    assert seated.wait(5) and line.step() == [] and line.side.most == 2
    leave.set()
    thread.join()
    assert len(line.step()) == 1


def test_asking_thread_does_not_take_a_second_seat(client, gate, program, monkeypatch):  # noqa: F811
    """옆 줄의 물음은 이미 제 자리가 있다: 하나뿐인 자리를 두 번 기다리다 멈추지 않는다."""
    _photo(client, 1)
    line, real = Line(gate, limit=1), gate.photo

    def photo(parts):
        with line.side.seat():
            return real(parts)

    monkeypatch.setattr(motion_writer, "_ask", photo)
    assert line.step() == [("plan", [1])]
    line.let()


def test_low_memory_asks_one_at_a_time(client, gate, program):  # noqa: F811
    _photo(client, 6)
    left = [side_module.CLAUDE_MB + side_module.SPARE_MB - 1]
    line = Line(gate, free=lambda: left[0])
    assert len(line.step()) == 1 and line.step() == []  # 적어도 하나는 계속
    left[0] += 1
    assert len(line.step()) == 1


def test_heavy_step_takes_its_room(client, gate, program):  # noqa: F811
    """메모리를 많이 쓰는 일은 자리가 날 때까지 묻던 것을 기다리고, 하는 동안 그 몫을 뺀다."""
    _photo(client, 6)
    left = [700.0]
    line = Line(gate, free=lambda: left[0])
    line.step()
    assert len(gate.calls) == 2
    left[0] = 300.0
    entered, leave = threading.Event(), threading.Event()

    def heavy():
        with line.side.room(420):
            entered.set()
            leave.wait(10)

    thread = threading.Thread(target=heavy)
    thread.start()
    assert not entered.wait(0.3) and line.step() == []
    line.let()
    left[0] = 520.0
    assert entered.wait(5) and line.step() == []  # 520 - 420은 하나를 더 물을 자리가 아니다
    leave.set()
    thread.join()
    line.let()
    assert line.step()


def test_uploads_are_spaced(monkeypatch):
    sending, slept = turns._Sending(), []
    monkeypatch.setattr(turns.time, "sleep", slept.append)
    monkeypatch.setattr(turns.time, "monotonic", lambda: 100.0)
    assert [sending(turns.UPLOAD_BYTES), sending(turns.UPLOAD_BYTES * 2), sending(1)] == [0.0, 1.0, 3.0] and slept == [1.0, 3.0]


def test_heavy_lock_is_free_while_waiting_for_an_answer():
    heavy, order = turns._Heavy(), []

    def other():
        with heavy:
            order.append("other")

    thread = threading.Thread(target=other)
    with heavy:
        thread.start()
        time.sleep(0.05)
        assert order == []
        with heavy.let_go():
            thread.join(5)
        order.append("mine")
    with heavy.let_go():  # 잡지 않은 스레드는 그냥 지나간다
        pass
    assert order == ["other", "mine"]


def test_deploy_still_sees_the_worker_busy():
    """여럿 가운데 하나라도 묻는 중이면 배포가 기다린다: '대기'나 '일시 정지'로 덮어쓰지 않는다."""
    def state():
        with SessionLocal() as session:
            return worker_state.read(session), ops.busy_jobs(session)["워커"]

    with SessionLocal() as session:
        session.execute(delete(M.WorkerState))
        session.commit()
    first, second = worker._Heartbeat(None, "하나"), worker._Heartbeat(None, "둘")
    with first:
        with second:
            assert state()[0]["message"] == "하나 · 둘"
        worker._Heartbeat.rest(M.WORKER_IDLE)
        worker._Heartbeat.rest(M.WORKER_PAUSED, "쉬는 중")
        assert state()[0]["state"] == M.WORKER_WORKING and state()[1] == 1
    worker._Heartbeat.rest(M.WORKER_IDLE)
    assert state()[0]["state"] == M.WORKER_IDLE and state()[1] == 0


# ---------- 설정 ----------

@pytest.mark.parametrize("asks", [0, 7])
def test_asks_setting_range(asks):
    with pytest.raises(ValidationError):
        Settings(shortform_asks=asks)


def test_three_asks_unless_told(monkeypatch):
    """운영 .env에 적지 않아도 3으로 시작한다(메모리를 재 보고 2에서 올렸다, #217). 줄이려면 SHORTFORM_ASKS로."""
    monkeypatch.delenv("SHORTFORM_ASKS", raising=False)
    assert Settings(_env_file=None).shortform_asks == 3
    monkeypatch.setenv("SHORTFORM_ASKS", "2")
    assert Settings(_env_file=None).shortform_asks == 2


@pytest.mark.parametrize("asks, line", [(1, "process_one"), (2, "process_beside")])
def test_one_ask_keeps_the_old_line(monkeypatch, asks, line):
    """1이면 옆 줄 없이 지금까지의 고리 그대로. 로그인·올리기 줄은 늘 함께 켠다."""
    class Stop(BaseException):
        pass

    def stop(*_args):
        raise Stop

    started, runners = [], []

    def runner(name):  # 진짜 스레드는 띄우지 않는다: 남으면 뒤에 도는 시험의 'uploading' 줄을 가로챈다
        return lambda *a, **k: SimpleNamespace(start=lambda: runners.append(name))

    monkeypatch.setattr(worker.codex_login, "LoginRunner", runner("login"))
    monkeypatch.setattr(worker, "UploadRunner", runner("upload"))
    monkeypatch.setattr(get_settings(), "shortform_asks", asks)
    monkeypatch.setattr(worker, "new_side", lambda limit: SimpleNamespace(start=lambda: started.append(limit) or "side"))
    monkeypatch.setattr(worker, line, stop)
    with pytest.raises(Stop):
        worker.main()
    assert started == ([] if asks == 1 else [asks])
    assert runners == ["login", "upload"]


# ---------- 보내는 그림 ----------

def test_pictures_are_packed_small_at_the_same_size(tmp_path):
    noise = Image.effect_noise((1536, 1365), 40).convert("RGB")
    old = io.BytesIO()
    noise.save(old, "JPEG", quality=85)
    packed = pictures.pack(noise)
    assert pictures.media_type(packed) == "image/webp" and pictures.media_type(old.getvalue()) == "image/jpeg"
    assert Image.open(io.BytesIO(packed)).size == noise.size and len(packed) < len(old.getvalue())


def test_codex_gets_a_lighter_copy_of_the_same_size(tmp_path):
    source, bad = tmp_path / "a.png", tmp_path / "bad.png"
    Image.effect_noise((1080, 1920), 40).convert("RGB").save(source)
    bad.write_bytes(b"x")
    light = providers._lighter(source, tmp_path)
    assert light.stat().st_size < source.stat().st_size / 2 and Image.open(light).size == (1080, 1920)
    assert providers._lighter(bad, tmp_path) == bad


# ---------- 끝까지 ----------

@dolls.needs_ffmpeg
def test_all_the_way_with_threads(client, gate, program, renders, monkeypatch):  # noqa: F811
    """스레드를 켜고 인형 편과 사진 편을 함께 끝까지. 같은 장면을 둘이 묻지 않고, 넘치게 묻지 않는다."""
    monkeypatch.setattr(side_module, "TICK", 0.02)
    gate.open, gate.delay = True, 0.05
    gate.places = {n: "yard" for n in range(5, 9)}
    doll_id, photo_id = _doll(client, 8), _photo(client, 6)
    clashes, real = [], motion.work_beside

    def watched(pick, *args):
        with side._cond:
            rows = [row for one in side.asking for row in one.rows]
        if len(rows) != len(set(rows)):
            clashes.append(rows)
        return real(pick, *args)

    monkeypatch.setattr(motion, "work_beside", watched)
    side = worker.new_side(3, gap=0.0, free=lambda: None).start()
    try:
        def done():
            program.draw(1)
            worker.process_beside(side)
            return dolls._get(client, doll_id)["status"] == "voice_wait" and photos._get(client, photo_id)["status"] == "final_review"

        _until(done, 60)
    finally:
        side.stop()
    assert not clashes and side.most == 3
    assert all(row.recipe for row in photos._rows(photo_id).values())
    assert Counter(n for call in gate.calls if call.kind == "write" for n in call.scenes) == {n: 1 for n in range(1, 9)}
