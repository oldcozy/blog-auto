"""옆 줄(이슈 #193): 숏폼이 Claude의 답을 기다리는 동안 다른 것도 묻고, 다른 편의 짧은 걸음이 밀리지 않게 한다. SHORTFORM_ASKS가 2 이상일 때만 돈다.

- 본 줄(worker.main): 숏폼이 아닌 일(차례 그대로) → 뮤즈 목소리 검사 → 목소리 맞추기 → 영상 묶기. Claude를 기다리지 않는다.
- 옆 줄(여기): 고르는 스레드 하나가 물을 것을 고르고, 묻는 것마다 스레드 하나. 고르는 곳이 하나라 같은 장면을 둘이 잡지 않는다.
  · 움직임(인형·사진·3D 편): 무엇을 겹치는지는 motion.picks_beside·doll.todo_beside가 정한다. 묻는 것이 적은 편부터.
  · 주제·조사·대본·검증·그림, 움직임의 그림 새로 그리기, 완성본 검수는 Codex를 부를 수 있어 모두 합쳐 한 번에 하나(alone).
    사용자가 기다리는 걸음이 먼저, 완성본 검수는 다른 물을 것이 없을 때만.
- 무엇을 묻는 중인지는 여기 메모리에만 둔다. DB의 상태 값은 그대로라, 워커가 죽었다 켜지면 남은 상태를 보고 다시 묻는다.
- 묻지 않는 때: 숏폼이 아닌 일을 하는 동안(그 일이 쓸 한도를 먼저 쓰지 않게), Codex 때문에 워커가 쉬는 동안, Claude가 한도·로그인으로 거절한
  뒤 10분(doll.rest, 모든 편), 메모리가 모자랄 때(적어도 하나는 계속). 물을 것이 있는데 못 묻는 사진·3D 편의 시계는 그동안 멈춘다.
- 잠그는 차례는 motion.py와 같다: 숏폼 → 걸음 → 장면 줄. 여기서는 한 번에 한 편의 줄만 잠근다."""

import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from app import turns
from app.ai import claude_code
from app.db import SessionLocal
from app.shortform import doll, final_review, jobs, motion

logger = logging.getLogger("worker")

CLAUDE_MB = 180  # 하나를 더 물을 때 늘어나는 메모리의 가장 큰 값(2.1.332, 사진 편 네 장면의 그림 20장 4MB를 보낼 때 실측 159. 실행 파일은 함께 쓴다)
SPARE_MB = 60
TICK = 1.0  # 고르는 간격(초). 답이 오면 바로 다시 고른다
START_GAP = 3.0  # 묻기 시작하는 간격(초): 앞의 것이 메모리를 다 쓴 뒤에 남은 것을 잰다


@dataclass(eq=False)
class Asking:
    """답을 기다리는 것 하나."""
    name: str
    shortform_id: int | None = None
    run_id: int | None = None
    rows: tuple = ()
    alone: bool = False
    thread: threading.Thread | None = None


@dataclass(eq=False)
class _Held:
    mb: int


def _read(path: str) -> int | None:
    try:
        return int(Path(path).read_text().split()[0])
    except (OSError, ValueError, IndexError):  # 한도 없음("max")·다른 환경
        return None


def free_mb() -> float | None:
    """이 컨테이너가 더 쓸 수 있는 메모리(MB): 컨테이너 상한까지 남은 것과 기계에 남은 것 가운데 작은 쪽. 모르면 None."""
    found = []
    limit, used = _read("/sys/fs/cgroup/memory.max"), _read("/sys/fs/cgroup/memory.current")
    try:
        if limit is not None and used is not None:
            stat = dict(line.split() for line in Path("/sys/fs/cgroup/memory.stat").read_text().splitlines())
            found.append((limit - used + int(stat.get("inactive_file", 0))) / 2**20)  # 파일을 읽어 둔 것은 언제든 비운다
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                found.append(int(line.split()[1]) / 1024)
    except (OSError, ValueError):
        pass
    return min(found) if found else None


@dataclass
class Side:
    limit: int  # 동시에 묻는 수
    beat: object  # beat(문구) → 묻는 동안 켜 둘 심장박동
    run_step: object  # run_step((숏폼, 상태), on_pause) → 실패(없으면 None). 걸음 하나를 끝까지
    ask: object = None  # ask(parts) → 답(시험용)
    free: object = free_mb
    gap: float = START_GAP
    asking: list = field(default_factory=list)

    def __post_init__(self):
        self._picking = threading.RLock()  # 고르는 동안
        self._cond = threading.Condition()  # 아래 값들
        self._stopped, self._woken, self._first = False, False, 0
        self._pause: tuple[float, str] | None = None
        self._pause_asked = float("-inf")
        self._held: list[_Held] = []
        self._making_room = False
        self._outside, self._waiting_seats = 0, 0  # 옆 줄 밖에서 Claude에게 묻는 수, 자리를 기다리는 수
        self._idle: tuple[float | None, int] = (None, 0)  # 무거운 일을 시작할 때 남은 메모리와 묻던 수
        self._last_start = float("-inf")
        self._clocks: dict[int, float] = {}  # 사진·3D 편의 걸음이 쓴 시간
        self._stalled: set[int] = set()  # 물을 것이 있는데 못 묻고 있는 걸음
        self._thread: threading.Thread | None = None
        self.most = 0  # 함께 물은 가장 많은 수(기록)

    # ---------- 켜고 끄기 ----------

    def start(self) -> "Side":
        turns.room, turns.seat, claude_code.on_refused = self.room, self.seat, self._refused
        self._thread = threading.Thread(target=self._loop, name="shortform-side", daemon=True)
        self._thread.start()
        return self

    def stop(self, wait: float = 10.0) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
        turns.room, turns.seat, claude_code.on_refused = turns.no_room, turns.no_seat, None
        until = time.monotonic() + wait
        if self._thread is not None:
            self._thread.join(wait)
        with self._cond:
            while self.asking and time.monotonic() < until:
                self._cond.wait(0.1)

    def _loop(self) -> None:
        while not self._stopped:
            try:
                self.step()
            except Exception:  # DB 일시 장애 등
                logger.exception("shortform side line error", extra={"stage": "shortform_side"})
            with self._cond:
                if not self._woken and not self._stopped:
                    self._cond.wait(TICK)
                self._woken = False

    def _wake(self) -> None:
        with self._cond:
            self._woken = True
            self._cond.notify_all()

    # ---------- 본 줄이 부르는 것 ----------

    @contextmanager
    def first(self):
        """본 줄이 숏폼이 아닌 일을 한다: 그동안 새로 묻지 않는다."""
        with turns.HEAVY:
            with self._cond:
                self._first += 1
            try:
                yield
            finally:
                with self._cond:
                    self._first -= 1
                    self._woken = True
                    self._cond.notify_all()

    @contextmanager
    def seat(self):
        """Claude 하나를 부르는 동안: 옆 줄의 물음은 이미 자리를 받았고, 그 밖의 것(묶기 안의 소리·주석, 클립 대본)은 빈자리를 기다린다.
        기다리는 동안 새로 묻지 않아 길어야 답 하나를 기다린다. 고르는 도중에 끼어들어 상한을 넘지 않게 _picking도 잡고 본다."""
        me = threading.current_thread()
        with self._cond:
            seated = any(one.thread is me and one.name != "render" for one in self.asking)
            self._waiting_seats += not seated
        if seated:
            yield
            return
        got = False
        try:
            while not got:
                with self._picking, self._cond:
                    if got := self._claudes() < self.limit or self._stopped:
                        self._outside += 1
                        self.most = max(self.most, self._claudes())
                if not got:
                    with self._cond:
                        self._cond.wait(0.2)
        finally:
            with self._cond:
                self._waiting_seats -= 1
        try:
            yield
        finally:
            with self._cond:
                self._outside -= 1
            self._wake()

    @contextmanager
    def room(self, mb: int):
        """메모리를 mb만큼 쓰는 일을 한다: 남은 것이 모자라면 새로 묻지 않고 묻던 것이 끝나길 기다린다(묻는 것이 없으면 그냥 한다)."""
        held = _Held(mb)
        with self._cond:
            self._making_room = True
            waited = time.monotonic()
            while self._claudes() and (left := self.free()) is not None and left < mb + SPARE_MB and not self._stopped:
                self._cond.wait(0.5)
            waited = time.monotonic() - waited
            self._making_room = False
            if not self._held:
                self._idle = (self.free(), self._claudes())
            self._held.append(held)
        if waited > 1:
            logger.info(f"heavy step waited {waited:.0f}s for memory", extra={"stage": "shortform_side"})
        try:
            yield
        finally:
            with self._cond:
                self._held.remove(held)
            self._wake()

    def start_render(self, work) -> None:
        """영상 묶기는 제 스레드에서: 그 안에서 Claude에게 소리를 묻는 동안(turns.HEAVY.let_go) 본 줄이 다른 편의 짧은 걸음을 한다."""
        def run():
            with turns.HEAVY:
                work()

        self._start(Asking("render"), run)

    @property
    def rendering(self) -> bool:
        with self._cond:
            return any(one.name == "render" for one in self.asking)

    def when_quiet(self, work) -> bool:
        """답을 기다리는 것이 하나도 없으면 work()를 한다(하는 동안 새로 묻지 않는다). 했으면 True."""
        with self._picking:
            with self._cond:
                if self.asking:
                    return False
            work()
            return True

    def want_pause(self, seconds: float, message: str) -> None:
        """AI가 거절해 쉬어야 한다(옆 줄·본 줄 어디서든): 본 줄이 다음 차례에, turns.HEAVY를 놓은 채 워커를 쉬게 한다. 그때까지 새로 묻지 않는다."""
        with self._cond:
            if self._pause is None or seconds > self._pause[0]:
                self._pause = (seconds, message)
            self._pause_asked = time.monotonic()

    def wanted_pause(self, rested: float) -> tuple[float, str] | None:
        """옆 줄이 부탁한 쉬기. rested(워커가 마지막으로 쉬고 난 때)보다 먼저 부탁한 것은 같은 까닭이니 지운다(두 번 쉬지 않게)."""
        with self._cond:
            if self._pause is not None and self._pause_asked <= rested:
                self._pause = None
                self._woken = True
                self._cond.notify_all()
            return self._pause

    # ---------- 고르기 ----------

    def _claudes(self) -> int:
        """지금 Claude(또는 Codex)에게 묻는 수. 옆 줄 밖의 것까지."""
        return sum(one.name != "render" for one in self.asking) + self._outside

    def _full(self) -> str:
        """지금 새로 묻지 않는 까닭. 비면 물어도 된다."""
        with self._cond:
            count = self._claudes()
            if self._stopped or self._first or self._pause is not None:
                return "held"
            if self._making_room or self._waiting_seats:
                return "room"
            if count >= self.limit:
                return "full"
            if time.monotonic() - self._last_start < self.gap:
                return "gap"
            if not count and not self._held:  # 적어도 하나는 계속
                return ""
            left = self.free()
            if left is None:
                return ""
            if self._held and self._idle[0] is not None:  # 무거운 일이 앞으로 쓸 것까지 뺀다
                left = min(left, self._idle[0] + CLAUDE_MB * (self._idle[1] - count) - sum(one.mb for one in self._held))
            return "" if left >= CLAUDE_MB + SPARE_MB else "memory"

    def step(self) -> None:
        """한 차례: 정리 → 시계 → 물을 수 있는 만큼 묻기 시작."""
        with self._picking:
            with SessionLocal() as session:
                motion.sweep(session)
                motion.clean_disk(session)
            self._hold_clocks()
            if doll.resting():  # Claude를 부르지 않는 일: 쉬는 동안 덤인 고치기는 넘긴다
                for pick in self._picks():
                    if pick.what == "skip":
                        motion.work_beside(pick)
            while not self._full() and self._start_one(self._picks()):
                pass
            self._mark_clocks(self._picks())

    def _busy(self) -> tuple[set, dict, bool]:
        with self._cond:
            asking = list(self.asking)
        loads: dict = {}
        for one in asking:
            if one.run_id is not None:
                loads[one.run_id] = loads.get(one.run_id, 0) + 1
        return {row for one in asking for row in one.rows}, loads, any(one.alone for one in asking)

    def _picks(self) -> list:
        """움직임에서 물을 수 있는 것들, 묻는 것이 적은 편부터."""
        busy, loads, _ = self._busy()
        with SessionLocal() as session:
            picks = motion.picks_beside(session, busy)
        return sorted(picks, key=lambda pick: (loads.get(pick.run_id, 0), pick.run_id))

    def _start_one(self, picks: list) -> bool:
        alone = self._busy()[2]
        if not alone:
            claimed = jobs.claim_next(only=jobs.ASK_QUEUED)
            if claimed:
                self._start(Asking("step", claimed[0], alone=True), lambda: self._step(claimed))
                return True
        for pick in () if doll.resting() else picks:
            if pick.kind == "redraw" and alone:
                continue
            self._start(Asking(pick.kind, pick.shortform_id, pick.run_id, pick.ids, alone=pick.kind == "redraw"),
                        lambda: motion.work_beside(pick, self.ask, self.beat, self._refused))
            return True
        if alone or doll.resting() or self._held or not final_review.anything():
            return False
        self._start(Asking("check", alone=True), lambda: final_review.process_next(self.beat, self.ask))
        return True

    def _refused(self) -> None:
        doll.rest()
        logger.warning("claude refused, shortform asks rest", extra={"stage": "shortform_side"})

    def _step(self, claimed: tuple[int, str]) -> None:
        failure = self.run_step(claimed, self.want_pause)
        if isinstance(failure, (claude_code.ClaudeLoginError, claude_code.ClaudeLimitError)):
            self._refused()

    def _start(self, one: Asking, work) -> None:
        def run():
            try:
                work()
            except Exception:  # 여기서 난 오류로 다른 줄을 멈추지 않는다
                logger.exception(f"shortform {one.name} failed", extra={"stage": "shortform_side"})
            finally:
                with self._cond:
                    self.asking.remove(one)
                self._wake()

        with self._cond:
            self.asking.append(one)
            if one.name != "render":
                self._last_start = time.monotonic()
                self.most = max(self.most, self._claudes())
            one.thread = threading.Thread(target=run, name=f"shortform-{one.name}", daemon=True)
        one.thread.start()

    # ---------- 시계 ----------

    def _hold_clocks(self) -> None:
        """앞 차례에 못 묻고 있던 걸음은 그새 지난 시간을 되돌린다."""
        with SessionLocal() as session:
            for run_id in self._stalled:
                motion.hold_clock(session, run_id, self._clocks[run_id])

    def _mark_clocks(self, picks: list) -> None:
        """물을 것이 남았는데 자리가 없고, 제 것도 묻는 중이 아닌 사진·3D 편을 적어 둔다."""
        _, loads, _ = self._busy()
        stalled = {pick.run_id for pick in picks if pick.kind != "doll" and not loads.get(pick.run_id)}
        with SessionLocal() as session:
            clocks = {run_id: motion.elapsed(session, run_id) for run_id in stalled}
        self._stalled, self._clocks = stalled, clocks  # 다 읽은 뒤 함께 바꾼다(읽다 DB가 끊기면 앞의 짝을 그대로)
