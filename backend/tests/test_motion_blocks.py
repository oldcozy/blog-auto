"""블록 장면(scripts/motion/blocks, 이슈 #177).

앞쪽은 그래픽 없이 돈다: 형식 검사, 시간표 → 관절, 카메라, 프로그램 연결. 맨 뒤 '실제로 그리기'는 moderngl과 OpenGL이 있을 때만(CI에는 없다,
까닭은 test_motion_engine.py 맨 위).
"""

import copy
import json
from pathlib import Path
import sys

import numpy as np
import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import motion_agent  # noqa: E402
from motion import engine, runner  # noqa: E402
from motion.blocks import draw, glsl, paint, props, scene, sets, shots, solid, tree  # noqa: E402
from motion.blocks.play import Show  # noqa: E402

SAMPLES = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((SCRIPTS / "motion" / "samples" / "blocks").glob("*.json"))}
SHOWS = {}


def show_of(name):
    """견본의 시간표(시험마다 다시 짜지 않게 한 번만)."""
    if name not in SHOWS:
        sample = SAMPLES[name]
        SHOWS[name] = Show(scene.normalize(sample["scene"]), sample["seconds"])
    return SHOWS[name]


def small(**changes):
    out = {"version": 1, "set": {"kind": "room"}, "things": [{"id": "ball", "kind": "ball", "at": "right"}], "cast": [{"id": "dog", "kind": "dog", "at": "left"}],
           "acts": [{"who": "dog", "do": "walk", "to": {"by": "ball"}, "start": 0, "end": .5}], "camera": [{"look": "dog"}]}
    return {**out, **changes}


# ---------------------------------------------------------------- 형식
def test_samples_and_example_are_clean():
    assert len(SAMPLES) == 5
    for spec in [scene.EXAMPLE, *(s["scene"] for s in SAMPLES.values())]:
        clean, problems, warnings = scene.check(spec)
        assert not problems and not warnings
        assert scene.normalize(clean) == clean and scene.scene_hash(clean) == scene.scene_hash(scene.normalize(spec))


def test_night_evening_field_and_street_samples_are_clean():
    rows = json.loads((SCRIPTS / "motion" / "samples" / "blocks" / "sets" / "sets.json").read_text(encoding="utf-8"))
    assert {(r["scene"]["set"]["kind"], r["scene"]["set"]["time"]) for r in rows} == {("room", "night"), ("yard", "evening"), ("field", "day"), ("street", "day")}
    for row in rows:
        _, show, camera = draw.prepare(row["scene"], row["seconds"])
        assert not show.warnings and not camera.warnings, row["name"]


@pytest.mark.parametrize("changes, words", [
    ({"set": {"kind": "moon"}}, ("set", "moon")),
    ({"cast": [{"id": "dog", "kind": "dragon", "at": "left"}]}, ("cast[0]", "dragon")),
    ({"acts": [{"who": "cat", "do": "walk", "to": "right", "start": 0}]}, ("acts[0]", "cat")),
    ({"acts": [{"who": "dog", "do": "fly", "start": 0}]}, ("acts[0]", "fly")),
    ({"acts": [{"who": "dog", "do": "walk", "start": 0}]}, ("acts[0]", "to")),
    ({"acts": [{"who": "dog", "do": "wave", "start": 0}]}, ("acts[0]", "wave")),
    ({"acts": [{"who": "dog", "do": "drop", "what": "ball", "start": 0}]}, ("acts[0]", "grab")),
    ({"acts": [{"who": "dog", "do": "walk", "to": "right", "start": "일찍"}]}, ("acts[0]", "start")),
    ({"camera": [{"look": "nobody"}]}, ("camera[0]", "nobody")),
])
def test_wrong_values_say_where(changes, words):
    """어디가 왜 틀렸는지 한국어로. Claude에게 그대로 돌려줄 수 있어야 한다."""
    clean, problems, _ = scene.check(small(**changes))
    assert clean is None
    assert any(all(w in p for w in words) for p in problems), problems
    assert all(any("가" <= c <= "힣" for c in p) for p in problems)


@pytest.mark.parametrize("bad", [None, [], "x", {}, {"version": 1, "set": 3, "cast": "dog", "acts": [None], "camera": {}}])
def test_garbage_does_not_crash(bad):
    assert scene.check(bad)[1]


def test_hash_follows_the_scene():
    a, b = small(), small(set={"kind": "yard"})
    assert scene.scene_hash(scene.normalize(a)) != scene.scene_hash(scene.normalize(b))


def test_every_thing_can_be_made():
    assert set(props.MAKERS) == set(scene.THINGS)


def test_docs_carry_the_text_for_claude():
    """2단계 지시문이 가져다 쓸 설명은 코드에서 만든다. 문서의 것이 옛것이 되지 않게."""
    root = SCRIPTS.parent
    for path in (root / "docs" / "tasks" / "shortform-motion.md", SCRIPTS / "motion" / "README.md"):
        assert scene.describe() in path.read_text(encoding="utf-8").replace("\r\n", "\n"), path.name


# ---------------------------------------------------------------- 시간표 → 몸
def frames(show, fps=30, start=0.0, end=None):
    return np.arange(start, end or show.seconds, 1 / fps)


@pytest.mark.parametrize("name", SAMPLES)
def test_planted_feet_do_not_slide(name):
    show, seen = show_of(name), 0
    for role in show.roles.values():
        for trip in role.trips:
            for i in range(len(role.first["feet"])):
                last = None
                for t in np.arange(trip.t0, trip.t1, 1 / 60):
                    x, z, _, up, _ = trip.foot(i, t)
                    if up <= 1e-6 and last:
                        assert np.hypot(x - last[0], z - last[1]) < 1e-6
                        seen += 1
                    last = (x, z) if up <= 1e-6 else None
    assert seen or not any(r.trips for r in show.roles.values())


@pytest.mark.parametrize("name", SAMPLES)
def test_bodies_move_smoothly_and_stay_above_the_floor(name):
    """이어지는 곳에서 튀지 않는다: 몸·머리의 빠르기와 빠르기의 변화에 한도를 둔다. 어느 조각도 바닥 밑으로 가지 않는다."""
    show, before = show_of(name), {}
    for t in frames(show):
        kit = show.kit(t, static=False)
        rows, owners, parts = kit.array(), np.array(kit.owners), np.array(kit.parts)
        low, _ = solid.bounds(rows)
        assert np.isfinite(rows).all()
        for who in show.roles:
            mine = owners == who
            assert low[mine, 1].min() > -.03, (who, t)
            root, p = show.pose(who, t)
            size = show.roles[who].body.size
            spots = np.array([solid.put(root, m[:3, 3] * size) for m in (show.roles[who].body.frames(p)[0], show.roles[who].body.frames(p)[2])])
            way = show.roles[who].body.frames(p)[2][:3, 0]
            if who in before:
                old, speed, old_way = before[who]
                now = (spots - old) * 30
                assert np.linalg.norm(now, axis=1).max() < 3.5, (who, t)  # m/s
                assert np.degrees(np.arccos(np.clip(way @ old_way, -1, 1))) < 25, (who, t)  # 한 프레임에 머리가 도는 각도
                assert speed is None or np.linalg.norm(now - speed, axis=1).max() < 2.2, (who, t)
                speed = now
            else:
                speed = None
            before[who] = spots, speed, way
        assert (parts != "").any()


def test_the_bite_stays_in_the_mouth_and_then_where_it_was_dropped():
    show = show_of("1_carry")
    grab, drop = (at for at, _, _ in show.items["bite"].holds)
    dog = show.roles["dog"]
    for t in np.linspace(grab + .35, drop - .02, 25):
        root, p = show.pose("dog", t)
        mouth = solid.put(root, dog.body.mouth(p) * dog.body.size)
        thing = solid.put(show.item("bite", t), (0, show.items["bite"].middle, 0))
        assert np.linalg.norm(mouth - thing) < .02
    rest = [show.item("bite", t)[:3, 3] for t in np.linspace(drop + .4, show.seconds, 6)]
    assert np.ptp(rest, axis=0).max() < 1e-9
    assert 0 <= rest[0][1] < .05  # 바닥(깔개) 위
    mom = show.roles["mom"]
    assert np.hypot(rest[0][0] - mom.x, rest[0][2] - mom.z) < 1.0  # 가족 발치
    assert np.linalg.norm(show.item("bite", 0)[:3, 3] - rest[0]) > 1.2


def test_far_walks_turn_into_runs_and_then_get_shorter():
    def dog(seconds):
        show = Show(scene.normalize(small(things=[], acts=[{"who": "dog", "do": "walk", "to": "right", "start": 0, "end": 1}])), seconds)
        return show, show.roles["dog"].trips[0]
    calm, fast, short = dog(6), dog(1.8), dog(.7)
    assert not calm[1].run and fast[1].run
    assert calm[0].roles["dog"].x == pytest.approx(fast[0].roles["dog"].x, abs=.02)
    assert short[0].roles["dog"].x < fast[0].roles["dog"].x - .3
    assert any("시간이 모자라" in w for w in short[0].warnings)


def test_walks_around_the_furniture():
    spec = small(things=[{"id": "table", "kind": "table", "at": "center"}], acts=[{"who": "dog", "do": "walk", "to": "right", "start": 0, "end": 1}])
    show = Show(scene.normalize(spec), 7)
    table = show._blocks()[0]
    trip = show.roles["dog"].trips[0]
    away = np.abs(trip.track[:, :2] - table[:2])
    assert not ((away[:, 0] < min(table[3:]) * .95) & (away[:, 1] < min(table[3:]) * .95)).any()


def test_too_far_to_bite_says_what_to_add():
    spec = small(acts=[{"who": "dog", "do": "grab", "what": "ball", "start": 0, "end": .2}])
    with pytest.raises(scene.SceneError) as caught:
        Show(scene.normalize(spec), 4)
    assert "acts[0](grab)" in str(caught.value) and "walk" in str(caught.value)


def test_people_hand_things_over_and_sit():
    spec = {"version": 1, "set": {"kind": "shop"}, "things": [{"id": "table", "kind": "table", "at": "back"}, {"id": "gift", "kind": "gift", "at": {"on": "table"}}, {"id": "chair", "kind": "chair", "at": "right"}],
            "cast": [{"id": "man", "kind": "adult", "at": {"by": "table"}, "face": "table"}, {"id": "kid", "kind": "child", "at": "front left"}],
            "acts": [{"who": "man", "do": "grab", "what": "gift", "start": 0, "end": .15}, {"who": "man", "do": "walk", "to": {"by": "kid"}, "start": .16, "end": .45},
                     {"who": "man", "do": "give", "what": "gift", "to": "kid", "start": .46, "end": .62}, {"who": "man", "do": "walk", "to": {"by": "chair"}, "start": .63, "end": .88},
                     {"who": "man", "do": "sit", "on": "chair", "start": .88, "end": 1}],
            "camera": [{"look": ["man", "kid"]}]}
    show = Show(scene.normalize(spec), 9)
    assert [show._holder("gift", t) for t in (0, 3, 8.9)] == [None, "man", "kid"]
    root, p = show.pose("kid", 8.9)
    assert np.linalg.norm(show.item("gift", 8.9)[:3, 3] - root[:3, 3]) < .8
    assert show.roles["man"].pose == "chair"


# ---- 멈추거나 죽지 않는다
@pytest.mark.parametrize("kind", scene.SETS)
@pytest.mark.parametrize("colors", [{"wall": "blue"}, {"floor": "green"}, {"wall": "#ddeeff", "floor": "#223344"}])
def test_every_set_takes_wall_and_floor_colors(kind, colors):
    show = Show(scene.normalize(small(set={"kind": kind, **colors})), 2)
    assert np.isfinite(show.kit(1).array()).all()


@pytest.mark.parametrize("who, do", [("dog", "look"), ("man", "look"), ("man", "reach")])
def test_things_in_a_bowl_someone_holds_can_be_looked_at(who, do):
    """든 그릇 속의 물건을 바라보거나 손을 뻗어도 서로의 자세를 끝없이 묻지 않는다."""
    spec = small(things=[{"id": "bowl", "kind": "bowl", "at": [.1, 0]}, {"id": "snack", "kind": "bone", "at": {"in": "bowl"}}],
                 cast=[{"id": "man", "kind": "adult", "at": [.1, -.45]}, {"id": "dog", "kind": "dog", "at": [1.0, 0], "face": "man"}],
                 acts=[{"who": "man", "do": "grab", "what": "bowl", "start": 0, "end": .4}, {"who": who, "do": do, "to": "snack", "start": .5, "end": 1}], camera=[{"look": ["man", "dog"]}])
    show = Show(scene.normalize(spec), 4)
    assert show._carrier("snack", 3.5) == ("man", "bowl")
    assert np.isfinite(show.kit(3.5).array()).all()


@pytest.mark.parametrize("changes, words", [
    ({"acts": [{"who": "dog", "do": "eat", "what": "mom", "start": 0}]}, ("acts[0]", "mom")),
    ({"acts": [{"who": "mom", "do": "grab", "what": "dog", "start": 0}]}, ("acts[0]", "dog")),
    ({"acts": [{"who": "mom", "do": "pet", "to": [0, 0], "start": 0}]}, ("acts[0]", "to")),
    ({"things": [{"id": "ball", "kind": "ball", "at": [10 ** 400, 0]}]}, ("things[0]",)),
    ({"things": [{"id": "ball", "kind": "ball", "at": "right", "size": 10 ** 400}]}, ("things[0]", "size")),
    ({"acts": [{"who": "dog", "do": "wag", "start": 10 ** 400}]}, ("acts[0]", "start")),
])
def test_what_used_to_pass_and_then_crash_is_told_first(changes, words):
    spec = small(cast=[{"id": "dog", "kind": "dog", "at": "left"}, {"id": "mom", "kind": "adult", "at": [-.5, 0]}], **{"acts": [{"who": "dog", "do": "wag", "start": 0}], **changes})
    clean, problems, warnings = scene.check(spec)
    said = problems or warnings
    assert any(all(w in p for w in words) for p in said), said
    if clean:
        Show(scene.normalize(spec), 3)


@pytest.mark.parametrize("where", ["_solo", "pose"])
def test_surprises_become_something_to_fix(monkeypatch, where, tmp_path):
    """생각 못 한 고장도 한국어 고칠 점(recipe)이 된다. 메모리가 모자란 것은 그대로 둔다."""
    def broken(*_, **__):
        raise ZeroDivisionError("x")
    monkeypatch.setattr(Show, where, broken)
    with pytest.raises(scene.SceneError) as caught:
        Show(scene.normalize(small()), 3)
    assert "풀지 못했어요" in str(caught.value)
    with pytest.raises(engine.RenderError) as caught:
        draw.prepare(small(), 3)
    assert caught.value.code == "recipe"

    def full(*_, **__):
        raise MemoryError
    monkeypatch.setattr(Show, where, full)
    with pytest.raises(MemoryError):
        draw.prepare(small(), 3)


# ---- 걷기·눈길·앉기
def spins(show):
    """걸음마다 (돈 각도, 간 거리, 꼭 돌아야 하는 각도)."""
    for role in show.roles.values():
        for trip in role.trips:
            x, z, yaw = trip.track[:, 0], trip.track[:, 1], np.degrees(trip.track[:, 2])
            yield np.abs(np.diff(yaw)).sum(), np.hypot(x[-1] - x[0], z[-1] - z[0]), abs((yaw[-1] - yaw[0] + 180) % 360 - 180), np.abs(np.diff(yaw)).max() / (trip.t1 - trip.t0) * (len(yaw) - 1)


@pytest.mark.parametrize("to", [[.07, 0], [-.07, 0], [0, .07], [0, -.07], [.2, -.2]])
@pytest.mark.parametrize("kind", ["dog", "adult"])
def test_a_small_step_does_not_turn_around(kind, to):
    """7cm를 가려고 한 바퀴 돌지 않는다: 옆걸음·뒷걸음."""
    spec = small(things=[], cast=[{"id": "dog", "kind": kind, "at": [0, 0], "face": "front"}], acts=[{"who": "dog", "do": "walk", "to": to, "start": 0, "end": 1}])
    show = Show(scene.normalize(spec), 3)
    (turned, gone, needed, _), = spins(show)
    assert gone == pytest.approx(np.hypot(*to), abs=.03) and turned < needed + 5


def test_random_walks_turn_no_more_than_they_must():
    """무작위 장면: 짧게 옮길 때는 방향이 바뀌는 만큼만, 멀리 가도 한 바퀴를 넘게 돌지 않고, 한 프레임에 홱 돌지도 않는다."""
    dice, seen = np.random.default_rng(7), 0
    for _ in range(40):
        a, b, c = dice.uniform(-1, 1, (3, 2)).round(2)
        far = dice.uniform(.05, 1.2)
        b = a + (b - a) / max(np.linalg.norm(b - a), .01) * far
        faces = dice.choice(["left", "right", "front", "back"], 1)[0]
        spec = small(things=[], cast=[{"id": "dog", "kind": str(dice.choice(["dog", "adult", "child"])), "at": a.tolist(), "face": str(faces)}],
                     acts=[{"who": "dog", "do": "walk", "to": b.round(2).tolist(), "start": 0, "end": .5}, {"who": "dog", "do": "walk", "to": c.tolist(), "start": .5, "end": 1}])
        for turned, gone, needed, fastest in spins(Show(scene.normalize(spec), 7)):
            assert turned < 300 and fastest < 420, (spec, turned)
            if gone < .25:
                assert turned < needed + 25, (spec, turned, needed)
            seen += 1
    assert seen > 50


def head_turns(show, who, start=0.0):
    """프레임마다 머리가 도는 각도."""
    ways = []
    for t in frames(show, start=start):
        root, p = show.pose(who, t)
        ways.append(root[:3, :3] @ show.roles[who].body.frames(p)[2][:3, 0])
    ways = np.array(ways)
    return np.degrees(np.arccos(np.clip((ways[1:] * ways[:-1]).sum(1), -1, 1)))


@pytest.mark.parametrize("kind", ["dog", "adult"])
def test_the_head_does_not_snap_when_something_passes_behind(kind):
    spec = small(things=[{"id": "bone", "kind": "bone", "at": [0, .25]}] if kind == "dog" else [], cast=[{"id": "one", "kind": kind, "at": [0, 0], "face": "front"}, {"id": "cat", "kind": "cat", "at": [-1.6, -.9]}],
                 acts=[{"who": "one", "do": "look", "to": "cat", "start": 0}, {"who": "cat", "do": "walk", "to": [1.6, -.9], "start": .15, "end": .95}], camera=[{"look": "one"}])
    if kind == "dog":  # 입에 문 것도 튀지 않는다
        spec["acts"].insert(0, {"who": "one", "do": "grab", "what": "bone", "start": 0, "end": .14})
    show = Show(scene.normalize(spec), 7)
    assert head_turns(show, "one", 2).max() < 12
    if kind == "dog":
        spots = np.array([show.item("bone", t)[:3, 3] for t in frames(show, start=2)])
        assert np.linalg.norm(np.diff(spots, axis=0), axis=1).max() < .05


def test_getting_up_does_not_snap_the_head():
    for kind in ("adult", "child"):
        spec = small(things=[], cast=[{"id": "one", "kind": kind, "at": "back", "pose": "lie"}], acts=[{"who": "one", "do": "walk", "to": "right", "start": 0, "end": .7}], camera=[{"look": "one"}])
        assert head_turns(Show(scene.normalize(spec), 6), "one").max() < 25


@pytest.mark.parametrize("seat", ["cushion", "pet_bed"])
@pytest.mark.parametrize("who", ["dog", "child"])
def test_leaving_a_cushion_does_not_drop(seat, who):
    spec = small(things=[{"id": "seat", "kind": seat, "at": "left"}], cast=[{"id": "one", "kind": who, "at": {"on": "seat"}, "pose": "sit"}],
                 acts=[{"who": "one", "do": "walk", "to": "right", "start": .2, "end": .8}], camera=[{"look": "one"}])
    show = Show(scene.normalize(spec), 5)
    high = np.array([show.root(show.roles["one"], t)[3] for t in frames(show)])
    assert high[0] > .03 and high[-1] < .005 and np.abs(np.diff(high)).max() < .04


# ---- 물건을 들고 놓는 차례
def crew(acts, **more):
    return small(things=[{"id": "ball", "kind": "ball", "at": [0, .1]}], cast=[{"id": "man", "kind": "adult", "at": [-.35, .1], "face": "ball"}, {"id": "kid", "kind": "child", "at": [.35, .1], "face": "ball"}],
                 acts=acts, camera=[{"look": ["man", "kid"]}], **more)


def test_holds_are_kept_in_order_of_time():
    """적은 차례가 뒤바뀌어도 시각 순서로 든다."""
    acts = [{"who": "man", "do": "grab", "what": "ball", "start": 0, "end": .2}, {"who": "man", "do": "give", "what": "ball", "to": "kid", "start": .3, "end": .5}, {"who": "kid", "do": "drop", "what": "ball", "start": .7, "end": .9}]
    a, b = (Show(scene.normalize(crew(rows)), 8) for rows in (acts, acts[::-1]))
    for show in (a, b):
        holds = [at for at, _, _ in show.items["ball"].holds]
        assert holds == sorted(holds)
        assert [show._holder("ball", t) for t in (0, 2, 5, 7.9)] == [None, "man", "kid", None]


def test_two_hands_on_one_thing_is_told():
    acts = [{"who": "man", "do": "grab", "what": "ball", "start": 0, "end": .4}, {"who": "kid", "do": "grab", "what": "ball", "start": .1, "end": .5}]
    with pytest.raises(scene.SceneError) as caught:
        Show(scene.normalize(crew(acts)), 6)
    assert "ball" in str(caught.value) and "man" in str(caught.value) and "acts[1]" in str(caught.value)


def test_a_walk_that_is_too_short_is_told_as_such():
    """이미 walk가 있으면 'walk를 넣으라'가 아니라 늦추거나 가까이 하라고, 얼마나 가는지도 함께 말한다."""
    spec = small(things=[{"id": "ball", "kind": "ball", "at": [1.4, 0]}], cast=[{"id": "dog", "kind": "dog", "at": [-1.4, 0]}],
                 acts=[{"who": "dog", "do": "walk", "to": {"by": "ball"}, "start": 0, "end": .12}, {"who": "dog", "do": "grab", "what": "ball", "start": .15, "end": .4}])
    with pytest.raises(scene.SceneError) as caught:
        Show(scene.normalize(spec), 4)
    said = str(caught.value)
    assert "end를 늦추거나" in said and "가까운 곳" in said and "시간이 모자라" in said and "%만 가요" in said
    assert "walk를 넣" not in said


# ---------------------------------------------------------------- 살아 있는 몸짓
def alone(kind, *acts, pose="stand", seconds=6, **more):
    """혼자 있는 한 명의 시간표."""
    who = {"id": "me", "kind": kind, "at": "center", "pose": pose, **more}
    return Show(scene.normalize(small(things=[], cast=[who], acts=[{"who": "me", **a} for a in acts], camera=[{"look": "me"}])), seconds)


@pytest.mark.parametrize("kind, pose", [("dog", "stand"), ("dog", "lie"), ("cat", "sit"), ("adult", "stand"), ("child", "sit"), ("dog", "sleep")])
def test_nobody_is_ever_a_statue(kind, pose):
    """시키는 일이 없어도 숨 쉬고 조금씩 움직인다. 그렇다고 돌아다니지는 않는다."""
    show = alone(kind, pose=pose)
    rows = np.array([show.kit(t, static=False).array()[:, [12, 13, 14, 3, 7, 11]] for t in np.arange(0, 6, .1)])  # 자리와 크기
    for start in range(0, len(rows) - 5, 5):  # 어느 반 초를 봐도
        assert np.ptp(rows[start:start + 6], axis=0).max() > .001, start
    assert np.ptp(rows[:, 0], axis=0).max() < .03  # 몸통은 제자리
    if pose != "sleep":
        open_ = np.array([show.pose("me", t)[1]["blink"] for t in np.arange(0, 6, 1 / 60)])
        assert open_.min() < .15 and (open_ > .99).mean() > .85  # 가끔 짧게 감는다


def test_ears_and_hair_come_half_a_beat_late():
    """걷다 멈추면 매달린 것은 앞으로 쏠렸다가 돌아온다. 걷는 동안 출렁임도 몸보다 늦다."""
    for kind, more in (("dog", {"ears": "floppy"}), ("adult", {"hair": "long"})):
        show = alone(kind, {"do": "walk", "to": "right", "start": 0, "end": .5}, seconds=8, **more)
        stop = show.roles["me"].trips[0].t1
        after = np.array([show.pose("me", stop + t)[1]["flap"] for t in np.arange(0, 2, .05)])
        still = show.pose("me", 7.5)[1]["flap"]
        assert np.abs(after[2:14] - still).max() > .03, kind
        assert np.abs(after[-6:] - still).max() < .01, kind


@pytest.mark.parametrize("kind", ["dog", "adult"])
def test_sitting_down_presses_and_comes_back(kind):
    show = alone(kind, {"do": "sit", "start": .1, "end": .3})
    rest = show.roles["me"].poses[-1][2]["y"]
    ys = np.array([show.pose("me", 1.8 + t)[1]["y"] for t in np.arange(-.1, 2.5, 1 / 30)])
    assert .008 < rest - ys.min() < .05
    assert abs(ys[-1] - rest) < .003


def test_paws_flatten_when_they_land():
    show = show_of("1_carry")
    trip = show.roles["dog"].trips[0]
    presses = np.array([show.pose("dog", t)[1]["press"] for t in np.arange(trip.t0, trip.t1, 1 / 60)])
    assert (presses.max(0) > .5).all() and presses.min() >= 0 and (presses == 0).mean() > .5
    assert not np.any(show.pose("dog", trip.t1 + .5)[1]["press"])


@pytest.mark.parametrize("name", ["5_rest", "far", "standing"])
def test_petting_moves_closer_instead_of_folding_sideways(name):
    """팔이 닿지 않으면 허리를 꺾지 않고 다가가서 쓰다듬는다."""
    if name == "5_rest":
        show, who = show_of(name), "mom"
    else:
        pose, x = ("sit", .55) if name == "far" else ("stand", .8)
        show, who = Show(scene.normalize(small(things=[], cast=[{"id": "dog", "kind": "dog", "at": [-.3, .1], "pose": "sit", "face": "front"}, {"id": "kid", "kind": "adult", "at": [x, 0], "pose": pose, "face": "front"}],
                                                acts=[{"who": "kid", "do": "pet", "to": "dog", "start": .1, "end": 1}])), 6), "kid"
    _, t0, t1, _ = next(o for o in show.roles[who].overlays if o[0] == "pet")
    role, dog, near = show.roles[who], show.roles["dog"], []
    for t in np.linspace(t0 + .7, t1 - .5, 15):
        root, p = show.pose(who, t)
        spine = root[:3, :3] @ role.body.frames(p)[0][:3, 1]
        lean = np.degrees(np.arccos(np.clip(spine[1], -1, 1)))
        assert lean < (32 if p["y"] < .3 else 50), (t, lean)
        kit = show.kit(t, static=False)
        rows, owners, parts = kit.array(), np.array(kit.owners), np.array(kit.parts)
        head = rows[(owners == "dog") & (parts == "head")][:, 12:15]
        hands = [solid.put(root, np.asarray(h) * role.body.size) for h in p["hands"]]
        near.append(min(np.linalg.norm(head - h, axis=1).min() for h in hands))
    assert np.median(near) < .2 * dog.body.size, near


def test_a_seated_friend_does_not_slide_into_the_cushion():
    show = Show(scene.normalize(small(things=[{"id": "bed", "kind": "pet_bed", "at": [-.1, .1]}], cast=[{"id": "dog", "kind": "dog", "at": {"on": "bed"}, "pose": "lie"}, {"id": "kid", "kind": "child", "at": [.75, -.05], "pose": "sit", "face": "dog"}],
                                      acts=[{"who": "kid", "do": "pet", "to": "dog", "start": .1, "end": .9}])), 5)
    bed, kid = show.items["bed"], show.roles["kid"]
    here = solid.put(np.linalg.inv(bed.rest), (kid.x, 0, kid.z))
    assert max(abs(here[0]) - bed.high[0], abs(here[2]) - bed.high[2]) > -.2


def test_hands_are_mittens_with_a_thumb():
    show = alone("adult")
    kit = show.kit(1.0, static=False)
    rows = kit.array()
    root, p = show.pose("me", 1.0)
    for hand in p["hands"]:
        spot = solid.put(root, np.asarray(hand) * show.roles["me"].body.size)
        mine = (np.linalg.norm(rows[:, 12:15] - spot, axis=1) < .09) & (np.round(rows[:, 19]) == solid.SKIN)
        assert mine.sum() >= 2  # 손바닥과 엄지


def test_the_bite_is_half_inside_the_mouth():
    show = show_of("1_carry")
    grab, drop = (at for at, _, _ in show.items["bite"].holds)
    dog, bite = show.roles["dog"], show.items["bite"]
    for t in np.linspace(grab + .35, drop - .02, 9):
        root, p = show.pose("dog", t)
        head = root @ solid.chain(dog.body.frames(p)[2])
        ahead, lip = head[:3, 0] / np.linalg.norm(head[:3, 0]), solid.put(root, dog.body.mouth(p) * dog.body.size)
        kit = show.kit(t, static=False)
        crumbs = kit.array()[np.array(kit.owners) == "bite"][:, 12:15] if "bite" in kit.owners else np.array([solid.put(show.item("bite", t), (x, bite.middle, 0)) for x in (bite.low[0], bite.high[0])])
        far = (crumbs - lip) @ ahead
        assert far.min() < -.01 and far.max() < .09 * dog.body.size + .02, (t, far)


# ---------------------------------------------------------------- 카메라
@pytest.mark.parametrize("name", SAMPLES)
def test_heroes_are_inside_the_screen_and_above_the_captions(name):
    show = show_of(name)
    camera = shots.Camera(show)
    assert not camera.warnings
    left, right, front, top = show.stage.limit
    for u in np.linspace(0, 1, 13):
        t = u * show.seconds
        plan = [s for s in show.scene["camera"] if s["start"] * show.seconds <= t + 1e-6][-1]
        view = camera.view(t)
        assert left < view.eye[0] < right and view.eye[2] < front and .05 < view.eye[1] < top
        kit = show.kit(t, static=False)
        rows, owners, parts = kit.array(), np.array(kit.owners), np.array(kit.parts)
        for who in plan["look"]:
            if who not in show.roles:
                continue
            spot, deep = view.spot(rows[(owners == who) & (parts == "head")][:, 12:15])
            assert deep.min() > 0
            assert spot[:, 0].min() > -.02 and spot[:, 0].max() < 1.02, (who, t, spot.min(0), spot.max(0))
            assert spot[:, 1].min() > 0 and spot[:, 1].max() < .5, (who, t, spot.min(0), spot.max(0))  # 자막 띠는 화면 높이 50~65%


@pytest.mark.parametrize("name", SAMPLES)
def test_heroes_fill_the_phone_screen(name):
    """휴대폰으로 보는 화면이라 주인공(여럿이면 함께)이 크게 찬다. 장면의 앞·가운데·끝 모두."""
    show = show_of(name)
    camera = shots.Camera(show)
    for u in (0, .5, 1):
        t = u * show.seconds
        plan = [s for s in show.scene["camera"] if s["start"] * show.seconds <= t + 1e-6][-1]
        kit = show.kit(t, static=False)
        low, high = solid.bounds(kit.array()[np.isin(kit.owners, [n for n in plan["look"] if n in show.roles])])
        corners = np.concatenate([np.stack([(low, high)[i][:, 0], (low, high)[j][:, 1], (low, high)[k][:, 2]], 1) for i in (0, 1) for j in (0, 1) for k in (0, 1)])
        wide, tall = np.ptp(camera.view(t).spot(corners)[0], axis=0)
        assert (wide > .72) if plan["size"] == "all" else (wide > .62 or tall > .42), (t, plan["size"], wide, tall)


@pytest.mark.parametrize("name", SAMPLES)
def test_only_what_is_behind_the_heroes_blurs(name):
    """주인공은 어느 때나 또렷하고, 방의 뒷벽은 흐리다."""
    show = show_of(name)
    camera = shots.Camera(show)
    for t in np.linspace(0, show.seconds, 25):
        plan = [s for s in show.scene["camera"] if s["start"] * show.seconds <= t + 1e-6][-1]
        view, kit = camera.view(t), show.kit(t, static=False)
        mine = np.isin(kit.owners, [n for n in plan["look"] if n in show.roles])
        heroes = kit.array()[mine & (np.array(kit.parts) == "head") if plan["size"] == "face" else mine][:, 12:15]  # 얼굴만 찍을 때 엉덩이는 살짝 흐려도 된다
        deep = ((heroes - view.eye) @ view.ahead).max()
        soft = lambda z: min(paint.SOFT_FAR * max(1 - view.focus / z, 0), paint.SOFT_MOST) * 1920  # noqa: E731  화면의 점
        assert soft(deep) < 1.0, (t, deep, view.focus)
        wall = ((np.array([view.eye[0] * 0, 1.0, -2.5]) - view.eye) @ view.ahead)
        assert soft(wall) > 1.5 or wall < deep + .6, (t, wall)


@pytest.mark.parametrize("name", SAMPLES)
def test_what_is_put_in_front_stays_below_the_captions(name):
    """아래를 채우려고 앞에 둔 흐린 물건은 자막 띠(65%)와 주인공을 가리지 않는다."""
    show = show_of(name)
    camera = shots.Camera(show)
    for t in np.linspace(0, show.seconds, 25):
        rows, view = camera.front(t), camera.view(t)
        if not len(rows):
            continue
        assert (rows[:, 15] >= 16).all()  # 흐리게 그리는 표시
        spot, deep = view.spot(rows[:, 12:15])
        inside = (deep > 0) & (np.abs(spot[:, 0] - .5) < .5)
        assert not inside.any() or spot[inside, 1].min() > .65, (t, spot[inside].min(0))


def test_the_front_is_filled_only_when_it_is_empty():
    counts = {name: [len(s.front) for s in shots.Camera(show_of(name)).shots] for name in SAMPLES}
    assert sum(any(c) for c in counts.values()) >= 3, counts
    bare = copy.deepcopy(SAMPLES["3_together"]["scene"])
    bare["set"]["decor"] = False
    assert not any(len(s.front) for s in shots.Camera(Show(scene.normalize(bare), 5)).shots)


def test_camera_moves_away_from_what_hides_the_hero():
    """소파가 앞을 막으면 다른 쪽이나 위에서 본다."""
    spec = small(things=[{"id": "sofa", "kind": "sofa", "at": [0, .6], "face": "back"}], cast=[{"id": "dog", "kind": "dog", "at": [0, -.7]}], acts=[], camera=[{"look": "dog", "size": "full"}])
    spec["acts"] = [{"who": "dog", "do": "wag", "start": 0}]
    show = Show(scene.normalize(spec), 3)
    view = shots.Camera(show).view(1)
    kit = show.kit(1)
    rows, owners = kit.array(), np.array(kit.owners)
    aims = rows[owners == "dog"][:, 12:15]
    hit, _ = tree.cast(rows[owners != "dog"], view.eye, aims - view.eye, ghosts=False)
    assert (hit < .97).mean() < .35


def test_boxes_are_found_quickly_and_rightly():
    """나무(BVH)를 타고 찾은 것이 하나씩 다 본 것과 같다."""
    rng, kit = np.random.default_rng(3), solid.Kit()
    for _ in range(60):
        m = solid.chain(solid.move(*rng.uniform(-2, 2, 3)), solid.turn("y", rng.uniform(0, 3)))
        kit.box(m, rng.uniform(.05, .3, 3), (1, 1, 1), .02)
    rows, eye, ways = kit.array(), np.array([0, 0, 6.0]), np.c_[rng.uniform(-2, 2, (80, 2)), np.full(80, -6.0)]
    far, which = tree.cast(rows, eye, ways)
    alone = np.array([tree.cast(rows[i:i + 1], eye, ways)[0] for i in range(len(rows))])
    assert np.allclose(np.minimum(far, 1e9), np.minimum(alone.min(0), 1e9), atol=1e-3)
    assert (which[far < 1e8] == alone.argmin(0)[far < 1e8]).mean() > .95


# ---------------------------------------------------------------- 프로그램 연결
def block_job(**changes):
    return {"id": "b1", "blocks": SAMPLES["4_clink"]["scene"], "seconds": 1, "width": 108, "height": 192, "fps": 30, "kind": "still", **changes}


def test_runner_sends_block_jobs_to_the_block_engine(monkeypatch, tmp_path):
    sent = {}

    def run(argv, limit, on_line=None, cancelled=None):
        sent.update(json.loads(Path(argv[-1]).read_text(encoding="utf-8")), hard=limit)
        (tmp_path / "x.mp4").write_bytes(b"v")
        return 0, {"ok": True, "renderer": "g", "frames": 30, "seconds": 1, "fps": 9, "recipe_hash": "h", "warnings": []}, "", 300
    monkeypatch.setattr(runner, "run", run)
    info = runner.draw(block_job(kind="final"), None, tmp_path / "x.mp4", tmp_path, None)
    assert info["recipe_hash"] == "h" and info["peak_mb"] == 300
    assert sent["blocks"]["cast"][0]["id"] == "dog" and "image" not in sent
    assert sent["hard"] >= sent["limit"] + 60  # 켜고 저장할 여유. 식히느라 쉰 시간은 그때그때 늘린다(아래 시험)
    assert not list(tmp_path.glob("*.job.json"))


def test_runner_reports_what_to_fix(tmp_path):
    bad = copy.deepcopy(SAMPLES["4_clink"]["scene"])
    bad["acts"][0]["what"] = "plate"
    with pytest.raises(runner.JobError) as caught:
        runner.draw(block_job(blocks=bad), None, tmp_path / "x.jpg", tmp_path, None)
    assert caught.value.code == "recipe" and "plate" in str(caught.value)


def test_local_block_shows_problems(tmp_path, capsys):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(small(camera=[{"look": "nobody"}])), encoding="utf-8")
    assert motion_agent.main(["--state-dir", str(tmp_path / "s"), "--local-block", str(path), "3"]) == 1
    assert "nobody" in capsys.readouterr().out


def test_resting_to_cool_down_extends_the_time_limit(monkeypatch):
    """그리는 쪽이 식히느라 쉬면 지켜보는 쪽도 그만큼 기다린다."""
    code = "import json,time\nfor _ in range(4):\n    time.sleep(.5)\n    print(json.dumps({'rested': .5}), flush=True)\nprint(json.dumps({'ok': True}))"
    assert runner.run([sys.executable, "-c", code], 1.2)[1] == {"ok": True}
    with pytest.raises(runner.JobError) as caught:
        runner.run([sys.executable, "-c", code.replace("'rested'", "'done'")], 1.2)
    assert caught.value.code == "slow"
    clock, told = [100.0], []
    heats = iter([90, 85, 80, 70])
    monkeypatch.setattr(draw.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(draw.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(draw.system, "gpu_heat", lambda: next(heats))
    cooler = draw.Cooler(told.append)
    cooler.check()
    assert not told
    clock[0] += draw.HEAT_EVERY + 1
    cooler.check()
    assert cooler.rested == sum(told) == 12


@pytest.mark.parametrize("cost", [
    lambda y: 2e-6 if y < 900 else 1.5e-3,  # 하늘은 싸고 바닥은 비싸다
    lambda y: 1.5e-3 if y < 900 else 2e-6,
    lambda y: 2e-5,
    lambda y: 8e-3 if 400 < y < 440 else 1e-6,
])
def test_no_strip_holds_the_graphics_card_for_long(cost):
    """첫 장부터 어느 띠도 DRAW_MOST를 넘지 않는다. 화면이 멎거나 Windows가 그래픽을 껐다 켜지 않게."""
    pace, h = np.full(paint.PLACES, np.nan), 1920
    for picture in range(3):
        y, before, worst, count = 0, max(h // 480, 1), 0, 0
        while y < h:
            n = min(paint.Painter._strip(pace, y, h, before), h - y)
            took = sum(cost(row) for row in range(y, y + n))
            pace[y * paint.PLACES // h:(y + n - 1) * paint.PLACES // h + 1] = took / n
            y, before, worst, count = y + n, n, max(worst, took), count + 1
        assert worst < paint.DRAW_MOST, picture
        assert count < h


def test_shader_powers_never_see_a_negative():
    """음수의 거듭제곱은 그래픽마다 다르게 나온다(검은 점)."""
    import re
    source = "\n".join(v for v in vars(glsl).values() if isinstance(v, str))
    calls = re.findall(r"pow\((.{0,12})", source)
    assert calls and all(c.startswith(("max(", "abs(", "length(", "spec,", "h.t/", "c,")) for c in calls), calls


def test_shader_knows_every_material():
    """그림 셰이더가 번호로 고르는 겉감과 solid.py의 번호가 어긋나지 않는다."""
    import re
    names = {n: getattr(solid, n) for n in ("MATTE", "WOOD", "METAL", "FUR", "GLOW", "GRASS", "TILE", "ROAD", "CLOTH", "PILE", "GRAIN", "SKIN", "KNIT", "DENIM", "HAIR", "GLAZE", "LEAF", "CRUMB")}
    assert sorted(names.values()) == list(range(18))
    used = {int(n) for n in re.findall(r"mat==(\d+)", glsl.FINISH)}
    assert used == set(names.values())
    for sample in SAMPLES.values():
        show = Show(scene.normalize(sample["scene"]), sample["seconds"])
        assert set(np.round(show.kit(0).array()[:, 19]).astype(int)) <= used


def test_sunlight_falls_through_the_window_only_when_there_is_sun():
    for kind, time, on in (("room", "day", True), ("room", "evening", True), ("room", "night", False), ("shop", "day", True), ("yard", "day", False), ("street", "evening", False)):
        assert (sets.light(kind, time, "warm", kind in ("room", "shop"))["beam"][3] > 0) == on, (kind, time)


def test_program_tells_the_app_it_can_draw_blocks_and_restarts_for_new_code():
    agent = motion_agent.Agent.__new__(motion_agent.Agent)
    agent.renderer, agent.job = "", ""
    assert agent.state()["blocks"] == scene.BLOCKS
    assert "play.py" in {row[0] for row in motion_agent.code_stamp()}


# ---------------------------------------------------------------- 실제로 그리기(moderngl·OpenGL이 있을 때)
@pytest.fixture(scope="module")
def gl():
    pytest.importorskip("moderngl")
    try:
        return engine.open_context()
    except engine.RenderError as exc:
        pytest.skip(str(exc))


def test_draws_a_dog_in_a_warm_room(gl, tmp_path):
    import cv2
    sample = SAMPLES["4_clink"]
    info = draw.render(sample["scene"], sample["seconds"], 180, 320, 30, "still", tmp_path / "a.jpg", ctx=gl, quality="draft")
    picture = cv2.imread(str(tmp_path / "a.jpg")).astype(float)
    assert info.frames == 1 and picture.shape == (320, 180, 3)
    blue, green, red = (picture[..., i] for i in range(3))
    assert 90 < picture.mean() < 220 and red.mean() > blue.mean() + 15  # 밝고 따뜻하게
    assert ((red > 170) & (green > 90) & (green < 175) & (blue < 90))[:160].mean() > .03  # 주황 털이 자막 위에
    assert (picture.max(2) < 12).mean() < .02  # 세트 밖 빈 곳이 없다


def test_still_things_do_not_flicker(gl):
    """시각이 달라도 멈춘 곳의 색은 그대로다(무작위 점을 쓰지 않는다)."""
    spec = small(things=[{"id": "box", "kind": "box", "at": "center"}], cast=[{"id": "dog", "kind": "dog", "at": "back left"}], acts=[{"who": "dog", "do": "wag", "start": 0}],
                 camera=[{"look": "box", "size": "full", "move": "still"}])
    _, show, camera = draw.prepare(spec, 2)
    painter = paint.Painter(gl, 180, 320, "draft")
    a, b = (painter.picture(show.kit(t).array(), camera.view(t), show.stage.light).astype(int) for t in (.9, .9 + 1 / 30))
    change = np.abs(a - b).max(2)[190:]  # 아래쪽 바닥
    assert np.percentile(change, 99) <= 2


def test_video_through_the_real_child_process(gl, tmp_path):
    import cv2
    info = runner.draw(block_job(kind="final", fps=4, quality="draft"), None, tmp_path / "x.mp4", tmp_path, None)
    video = cv2.VideoCapture(str(tmp_path / "x.mp4"))
    assert info["frames"] == 4 and int(video.get(cv2.CAP_PROP_FRAME_COUNT)) == 4
    video.release()


def test_the_background_blurs_and_the_hero_does_not(gl):
    spec = SAMPLES["4_clink"]
    _, show, camera = draw.prepare(spec["scene"], spec["seconds"])
    painter = paint.Painter(gl, 360, 640, "draft")
    rows, view = draw.moment(show, camera, 2.0)
    soft = painter.picture(rows, view, show.stage.light).astype(int)
    view.focus = 1e4
    sharp = painter.picture(rows, view, show.stage.light).astype(int)
    kit = show.kit(2.0, static=False)
    heads = kit.array()[(np.array(kit.owners) == "dog") & (np.array(kit.parts) == "head")][:, 12:15]
    x, y = (view.spot(heads)[0].mean(0) * (360, 640)).astype(int)
    change = np.abs(soft - sharp).max(2)
    assert change[y - 12:y + 12, x - 12:x + 12].max() <= 1  # 얼굴은 그대로
    assert (change > 6).mean() > .02  # 뒤의 책장·벽은 달라진다


def test_patterns_do_not_shimmer_when_far(gl):
    """작은 화면(먼 것)에서는 털·천 무늬가 옅어져 카메라가 조금 움직여도 지글거리지 않는다."""
    spec = SAMPLES["3_together"]
    _, show, camera = draw.prepare(spec["scene"], spec["seconds"])
    painter = paint.Painter(gl, 180, 320, "draft")
    rows, view = draw.moment(show, camera, 1.0)
    a = painter.picture(rows, view, show.stage.light).astype(int)
    view.lens = (view.lens[0] + 2 * .5 / 320, view.lens[1])  # 반 점만큼 옆으로
    b = painter.picture(rows, view, show.stage.light).astype(int)
    assert np.abs(a - b).max(2).mean() < 6
