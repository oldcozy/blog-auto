"""블록 장면(scripts/motion/blocks, 이슈 #177).

앞쪽은 그래픽 없이 돈다: 형식 검사, 시간표 → 관절, 카메라, 프로그램 연결. 맨 뒤 '실제로 그리기'는 moderngl과 OpenGL이 있을 때만(CI에는 없다,
까닭은 test_motion_engine.py 맨 위).
"""

import copy
import hashlib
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
    assert len(SAMPLES) == 8
    for spec in [scene.EXAMPLE, *(s["scene"] for s in SAMPLES.values())]:
        clean, problems, warnings = scene.check(spec)
        assert not problems and not warnings
        assert scene.normalize(clean) == clean and scene.scene_hash(clean) == scene.scene_hash(scene.normalize(spec))


def test_night_evening_field_and_street_samples_are_clean():
    rows = json.loads((SCRIPTS / "motion" / "samples" / "blocks" / "sets" / "sets.json").read_text(encoding="utf-8"))
    assert {(r["scene"]["set"]["kind"], r["scene"]["set"]["time"]) for r in rows} == {("room", "night"), ("yard", "evening"), ("field", "day"), ("street", "day")}
    for row in rows:
        _, show, camera = draw.prepare(row["scene"], row["seconds"])
        assert not show.warnings and all("너무 작아요" in w for w in camera.warnings), row["name"]
        assert bool(camera.warnings) == (row["name"] in ("night", "field")), row["name"]  # 멀리서 잡은 견본(#186)


def listed(name):
    return json.loads((SCRIPTS / "motion" / "samples" / "blocks" / "sets" / f"{name}.json").read_text(encoding="utf-8"))


NEW_PLACES = ("rooftop", "hallway", "bathroom", "kitchen", "office", "meeting", "elevator", "alley")


@pytest.mark.parametrize("name", ["places", "foods", "faces"])
def test_new_samples_are_clean(name):
    rows = listed(name)
    for row in rows:
        clean, problems, warnings = scene.check(row["scene"])
        assert not problems and not warnings, row["name"]
        _, show, camera = draw.prepare(clean, row["seconds"])
        assert not show.warnings and not camera.warnings, row["name"]
    if name == "places":
        assert [r["scene"]["set"]["kind"] for r in rows] == list(NEW_PLACES)
    if name == "faces":
        assert {a["mood"] for r in rows for a in r["scene"]["acts"] if a["do"] == "feel"} == set(scene.MOODS)


@pytest.mark.parametrize("changes, words", [
    ({"set": {"kind": "cave"}}, ("set", "cave")),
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
def test_a_hero_too_small_for_most_of_the_scene_is_told():
    """메인이 본 장면들(#186): 인물이 화면 높이의 4분의 1뿐이고 아래는 빈 바닥이었다."""
    def told(camera, acts=({"who": "man", "do": "talk"}, {"who": "far", "do": "wave"})):
        spec = {"version": 1, "set": {"kind": "room"}, "cast": [{"id": "man", "kind": "adult", "at": [-1.6, 0]}, {"id": "far", "kind": "adult", "at": [1.6, 0]}],
                "acts": list(acts), "camera": camera}
        return [w for w in draw.prepare(spec, 4)[2].warnings if "너무 작아요" in w]

    wide, close = {"look": ["man", "far"], "size": "all"}, {"look": "man", "size": "knee"}
    small = told([wide])
    assert len(small) == 1 and "주인공(man)" in small[0] and "100%" in small[0]  # 말하는 이가 주인공이다
    assert not told([close])
    assert not told([wide, {**close, "start": .3}])  # 멀리서 시작했어도 곧 다가가면 된다
    late = told([wide, {**close, "start": .8}])
    assert late and "77%" in late[0]
    assert "주인공(man)" in told([wide], [{"who": "man", "do": "nod"}, {"who": "far", "do": "look", "to": "front"}])[0]  # 보기만 하는 이는 주인공이 아니다


@pytest.mark.parametrize("name", SAMPLES)
def test_heroes_are_inside_the_screen_and_above_the_captions(name):
    show = show_of(name)
    camera = shots.Camera(show)
    assert all("너무 작아요" in w for w in camera.warnings) and bool(camera.warnings) == (name in ("3_together", "7_hose"))  # 멀리서 잡은 견본(#186)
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
        kit = show.kit(t)
        low, high = solid.bounds(kit.array()[np.isin(kit.owners, plan["look"])])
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
    names = {n: getattr(solid, n) for n in ("MATTE", "WOOD", "METAL", "FUR", "GLOW", "GRASS", "TILE", "ROAD", "CLOTH", "PILE", "GRAIN", "SKIN", "KNIT", "DENIM", "HAIR", "GLAZE", "LEAF", "CRUMB", "WATER", "PUFF", "WALLTILE", "BRICK", "CITY", "NOODLE")}
    assert sorted(names.values()) == list(range(24))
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


# ---------------------------------------------------------------- 시간에 따라 바뀌는 것
# 엔진 1에서 뜬 값: 견본 → (정리한 설명의 해시, 가운데 때의 [조각 수, 자리의 합, 눈 자리])
BEFORE = {"1_carry": ("3221e9ed89c350ae", [207, 212.2299, 0.0559, 0.5552, 2.0965]),
         "2_wary": ("dd8b29ae7f7f5841", [189, 80.6466, -0.2638, 0.5738, 1.6739]),
         "3_together": ("0a9325130627c79b", [234, 153.0928, 0.1539, 0.6888, 3.8237]),
         "4_clink": ("4cef45c994905bf7", [145, 60.3068, -1.3265, 0.5849, 1.7164]),
         "5_rest": ("8652c76ba5553fc4", [124, 67.7923, 0.1237, 0.6673, 3.4418])}


@pytest.mark.parametrize("name", BEFORE)
def test_old_scenes_read_and_look_as_before(name):
    """새 문법이 생겨도 옛 설명은 정리한 꼴까지 그대로고, 씨앗값이 없거나 0이면 몸짓·카메라도 그대로다."""
    clean = scene.normalize(SAMPLES[name]["scene"])
    assert hashlib.sha256(json.dumps(clean, sort_keys=True).encode()).hexdigest()[:16] == BEFORE[name][0]
    seconds = SAMPLES[name]["seconds"]
    show, t = Show(clean, seconds, 0), .55 * seconds
    count, total, *eye = BEFORE[name][1]
    assert len(show.kit(t)) == count
    assert np.abs(show.kit(t, static=False).array()[:, 12:15]).sum() == pytest.approx(total, abs=.02)
    assert shots.Camera(show).view(t).eye == pytest.approx(eye, abs=.005)


# 엔진 2에서 뜬 값: 인물을 뺀 조각의 수와 크기·자리·빛깔의 합, 눈 자리
BEFORE_3 = {"6_flood": ("f82dc94d07336949", [122, 1112.837, -0.1936, 1.4398, 5.1508]),
            "7_hose": ("60597fce5218f7d1", [488, 5035.214, 3.3259, 1.1243, 2.5228]),
            "8_noodles": ("acab869345b44b7e", [105, 708.428, -0.2219, 1.0001, 1.9171]),
            "night": ("1d24bc2f8c9fbcc5", [88, 625.795, -0.6160, 1.0417, 2.2199]),
            "evening": ("c596008bf73f9614", [392, 4642.930, -1.7723, 0.8861, 2.4543]),
            "field": ("92e57b0ec81a56fd", [270, 3589.257, 0.3965, 0.6547, 3.9115]),
            "street": ("a695083772bec2b5", [319, 6189.999, 3.6062, 2.0729, 0.8489])}


@pytest.mark.parametrize("name", BEFORE_3)
def test_scenes_of_engine_2_keep_their_sets_things_and_camera(name):
    """곳·음식·표정이 생겨도 옛 설명의 세트·장식·물건·카메라는 그대로다."""
    sample = SAMPLES.get(name) or next(r for r in listed("sets") if r["name"] == name)
    clean = scene.normalize(sample["scene"])
    assert hashlib.sha256(json.dumps(clean, sort_keys=True).encode()).hexdigest()[:16] == BEFORE_3[name][0]
    show, t = Show(clean, sample["seconds"], 0), .55 * sample["seconds"]
    kit, (count, total, *eye) = show.kit(t), BEFORE_3[name][1]
    rows = kit.array()[[o not in show.roles for o in kit.owners]]
    assert len(rows) == count and np.abs(rows[:, [3, 7, 11, 12, 13, 14, 16, 17, 18]]).sum() == pytest.approx(total, abs=.05)
    assert shots.Camera(show).view(t).eye == pytest.approx(eye, abs=.005)


def prop(kind="ball", **more):
    return small(things=[{"id": "it", "kind": kind, "at": "center", **more}], cast=[{"id": "dog", "kind": "dog", "at": "back left"}], acts=[{"who": "dog", "do": "wag", "start": 0}], camera=[{"look": "dog"}])


PART = {"shape": "rod", "size": [.1, .4, .1], "at": [0, .2, 0]}


@pytest.mark.parametrize("spec, words", [
    (prop(moves=[{"start": .5, "end": .2, "grow": 2}]), ("things[0].moves[0]", "end")),
    (prop(moves=[{"start": 0, "end": 1}]), ("moves[0]", "shift")),
    (prop(moves=[{"start": 0, "end": 1, "to": "left", "shift": [1, 0, 0]}]), ("moves[0]", "하나만")),
    (prop(moves=[{"start": 0, "end": 1, "shift": [1, 0]}]), ("moves[0].shift", "세 숫자")),
    (prop(moves=[{"start": 0, "end": 1, "to": "moon"}]), ("moves[0].to", "moon")),
    (prop(moves=[{"start": 0, "end": 1, "grow": 2, "pace": "zoom"}]), ("moves[0].pace", "zoom")),
    (prop(sway="fly"), ("sway.how", "fly")),
    (prop(show=[.8, .2]), ("show", "뒤")),
    (prop("build", parts=[{**PART, "moves": [{"start": 0, "end": 1, "to": "left"}]}]), ("parts[0].moves[0]", "shift")),
    (prop("window", moves=[{"start": 0, "end": 1, "to": "left"}]), ("moves", "벽")),
    ({**prop(), "set": {"kind": "room", "flood": {"color": "red"}}}, ("set.flood", "height")),
    ({**prop(), "set": {"kind": "room", "flood": "deep"}}, ("set.flood",)),
])
def test_wrong_changes_say_where(spec, words):
    clean, problems, _ = scene.check(spec)
    assert clean is None and any(all(w in p for w in words) for p in problems), problems


def test_changes_are_kept_only_when_written():
    clean = scene.normalize(prop(moves=[{"start": .5, "end": 1, "grow": 2}, {"start": 0, "end": .4, "shift": [0, 1, 0]}], sway="float", show=[0, .9], lift=1))
    thing = clean["things"][0]
    assert [m["start"] for m in thing["moves"]] == [0, .5] and thing["moves"][1]["grow"] == [2, 2, 2] and thing["sway"] == {"how": "float", "size": .5}
    assert scene.normalize(clean) == clean
    plain = scene.normalize(prop())["things"][0]
    assert not {"moves", "sway", "show", "lift"} & set(plain) and "flood" not in scene.normalize(prop())["set"]


def owned(show, name, t):
    kit = show.kit(t, static=False)
    return kit.array()[np.array(kit.owners) == name]


def test_things_move_grow_and_fall_as_written():
    show = Show(scene.normalize(prop("box", lift=2, moves=[{"start": .2, "end": .5, "to": "right", "pace": "fall"}, {"start": .6, "end": .9, "grow": [1, 3, 1]}])), 5)
    spots = np.array([show.item("it", t)[:3, 3] for t in (0, .9, 2.5, 5)])
    assert spots[0] == pytest.approx([0, 2, 0], abs=1e-6) and spots[1] == pytest.approx(spots[0])
    assert spots[2][1] == pytest.approx(0, abs=1e-6) and spots[2][0] > .8 and spots[3] == pytest.approx(spots[2])
    low, high = (np.array(v) for v in zip(*[(solid.bounds(owned(show, "it", t))[0].min(0), solid.bounds(owned(show, "it", t))[1].max(0)) for t in (2.6, 5)]))
    assert low[1][1] == pytest.approx(low[0][1], abs=.01)  # 밑은 바닥에 붙어 있고
    assert high[1][1] == pytest.approx(3 * high[0][1], rel=.05)  # 키만 세 배
    assert high[1][0] - low[1][0] == pytest.approx(high[0][0] - low[0][0], rel=.05)


def test_a_part_grows_from_its_own_end():
    """기울인 기둥이 밑을 붙인 채 제 쪽으로 길어진다(물줄기·호스)."""
    spec = prop("build", face="front", parts=[{**PART, "turn": [0, 0, -90], "at": [0, .5, 0], "moves": [{"start": 0, "end": 1, "grow": [1, 4, 1]}]}, {"shape": "ball", "size": [.1, .1, .1]}])
    show = Show(scene.normalize(spec), 3)
    first, last = (owned(show, "it", t)[0] for t in (0, 3))
    ends = [(r[12:15] - r[4:7] * r[7], r[12:15] + r[4:7] * r[7]) for r in (first, last)]
    assert ends[1][0] == pytest.approx(ends[0][0], abs=1e-6)
    assert np.linalg.norm(ends[1][1] - ends[1][0]) == pytest.approx(4 * np.linalg.norm(ends[0][1] - ends[0][0]))


def test_things_appear_and_vanish():
    show = Show(scene.normalize(prop(show=[.4, .7])), 5)
    assert [len(owned(show, "it", t)) > 0 for t in (0, 1.9, 2.5, 3.4, 3.6, 5)] == [False, False, True, True, False, False]


@pytest.mark.parametrize("name", ["6_flood", "7_hose", "8_noodles"])
def test_changing_things_do_not_jump(name):
    """프레임 사이에 조각이 튀거나 갑자기 생기지 않는다: 새로 나온 조각은 아주 작게 시작하고, 이어지는 물건의 테두리는 조금씩만 달라진다."""
    show, before = show_of(name), {}
    for t in np.arange(1.0, 5.5, 1 / 30):
        kit = show.kit(t, static=False)
        rows, owners = kit.array(), np.array(kit.owners)
        for item in show.items:
            mine = rows[(owners == item) & (rows[:, [3, 7, 11]].max(1) > .03)]  # 불티·물방울처럼 아주 작은 것은 뺀다
            if not len(mine):
                before.pop(item, None)
                continue
            low, high = solid.bounds(mine)
            box = np.concatenate([low.min(0), high.max(0)])
            if item in before:
                fast = np.abs(box - before[item]).max() * 30
                assert fast < (12 if show.items[item].spec["kind"] in ("stream", "can") else 3.5), (item, t, fast)
            before[item] = box


def test_everyone_on_the_boat_goes_with_it():
    """물이 차오르면 배가 뜨고, 탄 사람과 고양이가 함께 오르고 함께 간다."""
    show = show_of("6_flood")
    for who in ("man", "cat"):
        gaps = []
        for t in np.linspace(0, show.seconds, 40):
            deck = show.deck("boat", t)
            foot = show.root_matrix(show.roles[who], t)[:3, 3]
            gaps.append(np.linalg.inv(deck) @ [*foot, 1])
        assert np.ptp(np.array(gaps)[:, :3], axis=0).max() < .01, who
    way = np.array([show.root(show.roles["man"], t) [:4] for t in (0, show.seconds)])
    assert way[1][0] - way[0][0] > .9 and way[1][3] - way[0][3] > .3
    boat = show.item("boat", show.seconds)
    assert boat[1, 3] == pytest.approx(show.water(show.seconds) - .11, abs=.08)


def test_getting_off_and_on_a_moving_thing_does_not_jump():
    spec = {"version": 1, "set": {"kind": "yard"}, "things": [{"id": "boat", "kind": "boat", "at": [-1, 0], "sway": "float", "moves": [{"start": 0, "end": 1, "shift": [1.2, 0, 0]}]}],
            "cast": [{"id": "man", "kind": "adult", "at": {"on": "boat"}}, {"id": "kid", "kind": "child", "at": [1.2, 1.2]}],
            "acts": [{"who": "man", "do": "turn", "to": "right", "start": .05, "end": .2}, {"who": "man", "do": "walk", "to": "front left", "start": .4, "end": .8},
                     {"who": "kid", "do": "walk", "to": {"on": "boat"}, "start": .1, "end": .6}], "camera": [{"look": ["man", "kid"]}]}
    show = Show(scene.normalize(spec), 8)
    for who in ("man", "kid"):
        way = np.array([show.root_matrix(show.roles[who], t)[:3, 3] for t in frames(show)])
        assert np.linalg.norm(np.diff(way, axis=0), axis=1).max() * 30 < 3.2, who
    assert show.aboard(show.roles["man"], 1) == "boat" and not show.aboard(show.roles["man"], 7)
    assert show.aboard(show.roles["kid"], 7) == "boat"


def test_what_is_put_down_on_the_boat_rides_along():
    spec = {"version": 1, "set": {"kind": "yard"}, "things": [{"id": "boat", "kind": "boat", "at": [-.8, 0], "moves": [{"start": .5, "end": 1, "shift": [1.5, 0, 0]}]}, {"id": "apple", "kind": "apple", "at": {"on": "boat", "side": "left"}}],
            "cast": [{"id": "man", "kind": "adult", "at": {"on": "boat", "side": "left"}}],
            "acts": [{"who": "man", "do": "grab", "what": "apple", "start": 0, "end": .15}, {"who": "man", "do": "drop", "start": .2, "end": .4}], "camera": [{"look": "man"}]}
    show = Show(scene.normalize(spec), 7)
    assert show.aboard(show.roles["man"]) == "boat"  # 집고 놓느라 내리지 않는다
    a, b = (show.item("apple", t)[:3, 3] for t in (3.4, 7))
    assert b[0] - a[0] == pytest.approx(1.5, abs=.02) and b[1] == pytest.approx(a[1], abs=.02)


# ---- 물
@pytest.mark.parametrize("kind", scene.SETS)
def test_water_fills_any_set_and_the_camera_stays_above(kind):
    spec = small(set={"kind": kind, "flood": {"height": .6, "start": 0, "end": .8, "color": "red"}}, things=[], cast=[{"id": "man", "kind": "adult", "at": "center"}], acts=[{"who": "man", "do": "wave", "start": 0}], camera=[{"look": "man", "height": "low"}])
    _, show, camera = draw.prepare(spec, 4)
    level = [show.water(t) for t in frames(show)]
    assert level[0] == 0 and level[-1] == pytest.approx(.6) and np.diff(level).min() >= 0 and np.diff(level).max() < .02
    row = next(r for r in show.kit(4).array() if round(r[19]) == solid.WATER and r[3] > 100)  # 욕조의 물이 아니라 세트를 채운 물
    assert row[13] + row[7] == pytest.approx(.6)
    assert all(camera.view(t).eye[1] > show.water(t) + .1 for t in np.linspace(0, 4, 20))


def test_what_nobody_will_see_is_told():
    """방을 채우려던 큰 물 상자가 말없이 카메라 뒤로 사라지지 않는다."""
    water = {"id": "water", "kind": "build", "at": "center", "parts": [{"shape": "box", "size": [6, .5, 6], "at": [0, .25, z], "color": "sky"} for z in (-5, 0, 5)]}
    show = Show(scene.normalize(small(things=[water], acts=[{"who": "dog", "do": "wag", "start": 0}])), 3)
    assert any("water" in w and "set.flood" in w for w in show.warnings)
    assert show.item("water", 0)[2, 3] == pytest.approx(0)  # 앞으로 밀지 않는다
    _, show, camera = draw.prepare(small(cast=[{"id": "dog", "kind": "dog", "at": "left"}, {"id": "cat", "kind": "cat", "at": [0, 5.5]}], acts=[{"who": "dog", "do": "wag", "start": 0}]), 3)
    assert any("'cat'" in w and "화면" in w for w in camera.warnings) and not any("'dog'" in w for w in camera.warnings)
    deep = small(set={"kind": "room", "flood": {"height": 1.2, "from": 1.2}}, things=[], cast=[{"id": "man", "kind": "adult", "at": "center"}, {"id": "cat", "kind": "cat", "at": "left"}], acts=[], camera=[{"look": ["man", "cat"]}])
    assert any("'cat'" in w and "물에 잠겨" in w for w in draw.prepare(deep, 3)[2].warnings)


def test_big_things_do_not_take_the_window_down():
    big = {"id": "sea", "kind": "build", "at": "center", "parts": [{"shape": "box", "size": [5, .3, 5], "at": [0, .15, 0], "color": "sky"}]}
    plain, filled = (Show(scene.normalize(small(things=things, acts=[{"who": "dog", "do": "wag", "start": 0}])), 2) for things in ([], [big]))

    def walls(show):
        return sum(r[13] > 1.2 and abs(r[14] - show.stage.back) < .2 for r in show.stage.kit.rows)
    assert walls(filled) == walls(plain)


# ---- 흐르는 것
def test_a_stream_reaches_what_it_is_aimed_at_and_stops():
    spec = small(things=[{"id": "pot", "kind": "pot", "at": "right"}, {"id": "water", "kind": "stream", "at": [-.3, 0], "lift": 1.1, "to": {"in": "pot"}, "arc": .2, "show": [.2, .7]}], acts=[{"who": "dog", "do": "look", "to": "water", "start": 0}])
    show = Show(scene.normalize(spec), 5)
    assert [len(owned(show, "water", t)) > 0 for t in (.9, 1.2, 3, 4.95)] == [False, True, True, False]
    reach = [np.abs(owned(show, "water", t)[:, 12] - show.item("pot", 0)[0, 3]).min() for t in (1.05, 3)]
    assert reach[0] > .5 and reach[1] < .1


def shower(acts=(), x=0.0, **water):
    """사람 머리 위에서 떨어지는 물."""
    return Show(scene.normalize(small(things=[{"id": "water", "kind": "stream", "at": [x, 0], "lift": 1.9, "to": {"on": "man"}, **water}], cast=[{"id": "man", "kind": "adult", "at": "center", "face": "front"}], acts=list(acts), camera=[{"look": "man"}])), 4)


def test_a_stream_above_a_head_falls_straight_and_splits_on_it():
    """물줄기가 얼굴 앞으로 휘거나 고개를 따라다니지 않는다."""
    show = shower([{"who": "man", "do": "shake", "start": 0}, {"who": "man", "do": "nod", "start": 0}])
    for t in np.linspace(.2, 3.9, 9):
        rows = owned(show, "water", t)
        top = max(r[13] + r[7] for r in owned(show, "man", t))
        falling = rows[(rows[:, 13] > top + .08) & (rows[:, 7] > 1.15 * rows[:, 3])]
        assert len(falling) > 5 and np.hypot(falling[:, 12], falling[:, 14]).max() < .05, t  # 곧은 줄기
        low = rows[(rows[:, 13] < 1.3) & (rows[:, 13] > .9)]
        assert len(low) > 6 and np.hypot(low[:, 12], low[:, 14]).min() > .12, t  # 머리 속을 지나지 않고 둘레로 흘러내린다
        assert (low[:, 12] < -.1).any() and (low[:, 12] > .1).any(), t
        front = low[(low[:, 14] > .12) & (np.abs(low[:, 12]) < .08)]
        assert not len(front), t  # 얼굴은 가리지 않는다


def test_a_stream_passes_when_the_person_steps_aside():
    show = shower([{"who": "man", "do": "walk", "to": [2, 0], "start": .2, "end": .7}])
    through = [(np.abs(owned(show, "water", t)[:, 13] - .5) < .1).any() and np.hypot(*owned(show, "water", t)[np.abs(owned(show, "water", t)[:, 13] - .5) < .1][:, [12, 14]].T).min() < .06 for t in (.3, 3.8)]
    assert through == [False, True]


def test_water_comes_out_of_the_tap_and_the_shower_head():
    for kind, high in (("shower", 1.6), ("sink", .9), ("washbasin", .75)):
        spec = small(set={"kind": "bathroom"}, things=[{"id": "tap", "kind": kind, "at": "center"}, {"id": "water", "kind": "stream", "at": {"on": "tap"}}], acts=[{"who": "dog", "do": "wag", "start": 0}])
        show = Show(scene.normalize(spec), 3)
        rows, tap = owned(show, "water", 2), show.item("tap", 0)
        assert rows[:, 13].max() > high and np.abs(rows[:, 13].max() - (tap @ [*props.SPOUT[kind], 1])[1]) < .1
        assert rows[:, 13].min() > (.4 if kind != "shower" else -.1), kind


def test_things_put_in_broth_stay_in_sight():
    """물이나 국물이 든 그릇에 넣은 것이 겉 아래로 사라지지 않는다. 얹은 마른 면도 물 위에 있다."""
    for kind in ("pot", "bowl", "bathtub", "water_tank"):
        spec = small(things=[{"id": "pot", "kind": kind, "at": "right", "fill": "water"}, {"id": "bit", "kind": "coin", "at": {"in": "pot"}}], acts=[{"who": "dog", "do": "wag", "start": 0}])
        show = Show(scene.normalize(spec), 2)
        kit = show.kit(1)
        rows = kit.array()[np.array(kit.owners) == "bit"]
        assert (rows[:, 13] + rows[:, 7]).max() > props.LIQUID_TOP[kind], kind
    pot = props.make({**scene.normalize(prop("pot", fill="water", topping=["noodle_block"]))["things"][0]}).array()
    water, dry = pot[pot[:, 19] == solid.MATTE], pot[pot[:, 19] == solid.NOODLE]
    assert (dry[:, 13] + dry[:, 7]).max() > (water[:, 13] + water[:, 7]).max() + .01


def test_every_vessel_shows_its_fill_and_its_topping():
    """물탱크에 물과 건더기를 함께 적으면 물이 사라지고, 양동이는 비고, 욕조는 건더기를 버리던 것(이슈 #187 검토 4)."""
    def made(kind, **more):
        return props.make(scene.normalize(prop(kind, **more))["things"][0]).array()

    def color(rows, name):
        return rows[np.abs(rows[:, 16:19] - solid.rgb(name)).max(1) < 1e-6]
    for kind in ("bowl", "pot", "bucket", "bathtub", "water_tank"):
        empty = made(kind)
        for fill in ("water", "broth", "ramen", "kimchi"):
            plain, topped = made(kind, fill=fill), made(kind, fill=fill, topping=["kimchi", "noodle_block"])
            assert not np.array_equal(plain, empty) and len(topped) > len(plain), (kind, fill)
            assert (topped[:, 19] == solid.NOODLE).sum() > 1, (kind, fill)
        level = [color(made(kind, fill="water", **more), props.FILL["water"])[:, 13].max() for more in ({}, {"topping": ["noodle_block"]})]
        assert level[0] == level[1], kind
        dry = made(kind, fill="water", topping=["noodle_block"])
        dry = dry[dry[:, 19] == solid.NOODLE]
        assert (dry[:, 13] + dry[:, 7]).max() > level[0] + .01, kind


# ---- 받칠 곳 없이 떠 있는 것
def floating(what="bottle", acts=(), **more):
    return Show(scene.normalize(small(things=[{"id": "table", "kind": "table", "at": [.9, 0]}, {"id": "it", "kind": what, "at": [.6, .1], "lift": 1.2, **more}], cast=[{"id": "man", "kind": "adult", "at": [0, .1], "face": "right"}], acts=list(acts), camera=[{"look": "man"}])), 5)


GRAB = {"who": "man", "do": "grab", "what": "it", "start": .3, "end": .6}


def test_a_thing_to_hold_does_not_hang_in_the_air():
    show = floating(acts=[GRAB])
    assert show.item("it", 0)[1, 3] == pytest.approx(show.items["table"].top) and any("떠 있어" in w and "table" in w for w in show.warnings)
    show = floating(acts=[{"who": "man", "do": "reach", "to": {"by": "it"}, "start": 0}], at=[-.6, 0])
    assert show.item("it", 4)[1, 3] == 0 and any("바닥" in w for w in show.warnings)  # 가까운 탁자가 없으면 바닥


def test_a_bottle_poured_from_the_air_is_lifted_only_while_reached_for():
    """공중에서 기울여 붓던 병(이슈 #187 장면 2): 처음과 끝에는 탁자에 서 있고, 손을 뻗은 동안 적은 자리에서 기운다."""
    show = floating(acts=[{"who": "man", "do": "reach", "to": {"by": "it"}, "start": .1, "end": .9}], moves=[{"start": 0, "end": .12, "turn": [0, 0, -110]}, {"start": .85, "end": 1, "turn": [0, 0, 0]}])
    top = show.items["table"].top
    for t in (0, .5, 4.6, 5):
        m = show.item("it", t)
        assert m[1, 3] == pytest.approx(top, abs=1e-6) and m[1, 1] == pytest.approx(1), t
    for t in (2, 3):
        m = show.item("it", t)
        assert m[:3, 3] == pytest.approx([.6, 1.2, .1], abs=1e-6) and m[1, 1] < -.3, t
    assert any("떠 있어" in w and "reach" in w for w in show.warnings)


@pytest.mark.parametrize("more, acts", [
    ({}, []),  # 아무도 다루지 않는 것(하늘의 비행선)은 뜻대로 떠 있다
    ({"sway": "float"}, [GRAB]), ({"moves": [{"start": 0, "end": .25, "shift": [0, -.5, 0]}]}, [GRAB]),
])
def test_things_meant_to_fly_stay_up(more, acts):
    show = floating(acts=acts, **more)
    assert show.item("it", 0)[1, 3] > 1.1 and not any("떠 있어" in w for w in show.warnings)


def test_a_lifted_thing_resting_on_a_shelf_is_left_alone():
    ledge = {"id": "ledge", "kind": "build", "at": [.6, .1], "parts": [{"shape": "box", "size": [.5, .5, .3], "at": [0, .25, 0]}]}
    show = Show(scene.normalize(small(things=[ledge, {"id": "it", "kind": "cup", "at": [.6, .1], "lift": .5}], cast=[{"id": "man", "kind": "adult", "at": [0, .1], "face": "right"}], acts=[GRAB], camera=[{"look": "man"}])), 5)
    assert show.item("it", 0)[1, 3] == pytest.approx(.5) and not show.warnings


def test_a_thing_put_in_a_basket_goes_with_the_basket():
    """놓은 뒤에 받치던 것이 들려 가도 허공에 남지 않는다."""
    spec = small(things=[{"id": "basket", "kind": "basket", "at": [.7, 0]}, {"id": "apple", "kind": "apple", "at": [.2, .4]}], cast=[{"id": "man", "kind": "adult", "at": [.1, 0], "face": "right"}],
                 acts=[{"who": "man", "do": "grab", "what": "apple", "start": 0, "end": .15}, {"who": "man", "do": "drop", "to": {"in": "basket"}, "start": .17, "end": .35}, {"who": "man", "do": "grab", "what": "basket", "start": .4, "end": .55},
                       {"who": "man", "do": "walk", "to": [-1.5, .5], "start": .58, "end": .95}], camera=[{"look": "man"}])
    show = Show(scene.normalize(spec), 8)
    away = [np.linalg.norm(show.item("apple", t)[:3, 3] - show.item("basket", t)[:3, 3]) for t in (4, 5, 6, 7.5)]
    assert max(away) < .3 and show.item("basket", 7.5)[1, 3] > .3


DOORBELL = {"kind": "build", "parts": [{"shape": "box", "size": [.12, .18, .04], "at": [0, .09, 0]}, {"shape": "ball", "size": [.05, .05, .03], "at": [0, .1, .02], "color": "red"}]}


@pytest.mark.parametrize("place, thing, high", [
    ("hallway", {**DOORBELL, "at": [.4, -2.4]}, 1.2), ("room", {**DOORBELL, "at": "back"}, 1.2), ("elevator", {**DOORBELL, "at": [1.65, .2], "face": "left"}, 1.1),
    ("room", {"kind": "clock", "at": "back"}, 1.4), ("room", {"kind": "phone", "at": [.4, -2.45]}, 1.2),
    ("room", {"kind": "apple", "at": [.4, .2], "sway": "wobble"}, 1.2), ("room", {"kind": "apple", "at": [.4, .2], "sway": "shake"}, 1.2), ("room", {"kind": "gift", "at": [.4, .2], "show": [.3, 1]}, 1.2),
])
def test_things_on_a_wall_or_meant_to_hover_are_not_dropped(place, thing, high):
    """초인종·엘리베이터 단추·벽시계에 손을 뻗는다고 그것이 바닥에 떨어지지 않는다(이슈 #187 검토 1)."""
    spec = small(set={"kind": place}, things=[{"id": "it", "lift": high, **thing}], cast=[{"id": "man", "kind": "adult", "at": {"by": "it"}}], acts=[{"who": "man", "do": "reach", "to": {"by": "it"}, "start": .2, "end": .7}], camera=[{"look": "man"}])
    show = Show(scene.normalize(spec), 4)
    assert abs(show.item("it", 2)[1, 3] - high) < .1 and not any("떠 있어" in w for w in show.warnings)


@pytest.mark.parametrize("who, thing, lift", [("adult", "ramen_bag", .65), ("adult", "pot", .65), ("child", "cup", .5), ("dog", "bone", .4)])
def test_a_thing_grabbed_at_once_in_front_of_someone_is_in_hand_from_the_start(who, thing, lift):
    """"이미 들고 있음"을 at 곁 + lift + 0초 grab으로 적은 것(이슈 #187 검토 2): 바닥에서 주워 올리지 않는다."""
    spec = small(things=[{"id": "it", "kind": thing, "at": {"by": "me"}, "lift": lift}], cast=[{"id": "me", "kind": who, "at": "left", "face": "right"}],
                 acts=[{"who": "me", "do": "walk", "to": "right", "start": 0, "end": .5}, {"who": "me", "do": "grab", "what": "it", "start": 0, "end": .1}, {"who": "me", "do": "drop", "start": .6, "end": .8}], camera=[{"look": "me"}])
    show = Show(scene.normalize(spec), 6)
    role = show.roles["me"]
    for t in np.linspace(0, 3.4, 18):
        x, z = show.root(role, t)[:2]
        spot = show.item("it", t)[:3, 3]
        assert spot[1] > .2 * role.body.size and np.hypot(spot[0] - x, spot[2] - z) < .75 * role.body.size, t
    assert show.root(role, 3)[0] > .8 and show.item("it", 6)[1, 3] < .05  # 걸음도 밀리지 않고, 내려놓으면 바닥에 있다
    assert not show.warnings


def test_a_floating_thing_far_from_the_hand_is_still_put_down():
    show = floating(acts=[{**GRAB, "start": 0, "end": .4}], at=[1.6, .1])
    assert show.item("it", 0)[1, 3] == pytest.approx(show.items["table"].top)


def test_a_built_stove_holds_what_was_floating_behind_it():
    """build로 지은 가스레인지·탁자도 받침이다: 봉지가 그 뒤 바닥으로 떨어지지 않는다(이슈 #187 검토 2)."""
    stove = {"id": "stove", "kind": "build", "at": [1.0, -.8], "parts": [{"shape": "box", "size": [1.0, .8, .6], "at": [0, .4, 0]}, {"shape": "box", "size": [1.04, .04, .64], "at": [0, .82, 0], "color": "dark gray"}]}
    spec = small(things=[stove, {"id": "it", "kind": "ramen_bag", "at": [1.0, -1.35], "lift": 1.2}], cast=[{"id": "man", "kind": "adult", "at": [.2, -.8], "face": "right"}], acts=[{**GRAB, "start": .3, "end": .7}], camera=[{"look": "man"}])
    show = Show(scene.normalize(spec), 5)
    assert show.item("it", 0)[1, 3] == pytest.approx(.84, abs=.01) and any("stove" in w for w in show.warnings)


def test_people_stand_beside_a_huge_tank_not_in_it():
    spec = small(things=[{"id": "tank", "kind": "water_tank", "at": [0, -.5], "fill": "broth"}, {"id": "it", "kind": "noodle_block", "at": [-1.6, .3]}], cast=[{"id": "man", "kind": "adult", "at": [-1.9, .3], "face": "right"}],
                 acts=[{**GRAB, "start": 0, "end": .2}, {"who": "man", "do": "walk", "to": {"by": "tank", "side": "left"}, "start": .22, "end": .5}, {"who": "man", "do": "drop", "to": {"in": "tank"}, "start": .55, "end": .9}], camera=[{"look": ["man", "tank"]}])
    show = Show(scene.normalize(spec), 6)
    man = show.roles["man"]
    c = show.item("tank", 0)[:3, 3]
    assert min(np.hypot(*(np.array(show.root(man, t)[:2]) - c[[0, 2]])) for t in np.linspace(0, 6, 25)) > .7
    assert np.hypot(*(show.item("it", 6)[:3, 3] - c)[[0, 2]]) < .6
    assert show.item("it", 6)[1, 3] > .9 * props.LIQUID_TOP["water_tank"]  # 국물 겉에 떠 있다


# ---- 표정과 차림
def person(acts=(), **looks):
    return Show(scene.normalize(small(things=[], cast=[{"id": "man", "kind": "adult", "at": "center", "face": "front", **looks}], acts=list(acts), camera=[{"look": "man"}])), 4)


def curl(show, t):
    return show.pose("man", t)[1]["grin"] + show.pose("man", t)[1]["happy"]


def test_a_face_is_calm_until_told_and_keeps_its_mood_while_talking():
    assert all(curl(person([{"who": "man", "do": "talk", "start": 0}]), t) == 0 for t in (0, 2, 4))
    show = person([{"who": "man", "do": "feel", "mood": "angry", "start": 0}, {"who": "man", "do": "talk", "start": .2}, {"who": "man", "do": "feel", "mood": "smile", "start": .6}])
    assert curl(show, 0) == curl(show, 1.7) == -1 and show.pose("man", 1.7)[1]["frown"] > 1
    assert curl(show, 3.5) == pytest.approx(1) and show.pose("man", 3.5)[1]["frown"] == pytest.approx(0)
    show = person([{"who": "man", "do": "feel", "mood": "worry", "start": .1, "end": .5}])
    assert curl(show, 0) == 0 and curl(show, 1.5) < -.5 and curl(show, 3.5) == pytest.approx(0)


@pytest.mark.parametrize("kind", ["adult", "child", "dog", "cat"])
def test_every_mood_draws_a_different_face(kind):
    faces = {}
    for mood in scene.MOODS:
        show = Show(scene.normalize(small(things=[], cast=[{"id": "it", "kind": kind, "at": "center"}], acts=[{"who": "it", "do": "feel", "mood": mood, "start": 0}], camera=[{"look": "it"}])), 2)
        faces[mood] = show.kit(1.3).array()
        assert np.isfinite(faces[mood]).all()
    names = list(faces)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            assert faces[a].shape != faces[b].shape or np.abs(faces[a] - faces[b]).max() > .003, (a, b)


@pytest.mark.parametrize("looks", [{"old": True}, {"beard": "full"}, {"beard": "goatee"}, {"beard": "mustache"}, {"brows": "white"}, {"hair": "perm"}, {"hair": "chignon"}, {"outfit": "suit"}, {"outfit": "pajamas"}, {"helmet": "yellow"}, {"badge": True}, {"apron": "red"}])
def test_new_looks_change_the_person_and_are_written_only_when_given(looks):
    plain, dressed = person(), person(**looks)
    assert not set(scene.LATER) & set(plain.scene["cast"][0]) and set(looks) <= set(dressed.scene["cast"][0])
    a, b = plain.kit(1).array(), dressed.kit(1).array()
    assert a.shape != b.shape or np.abs(a - b).max() > .05
    if "helmet" in looks:  # 머리카락이 안전모를 뚫지 않는다
        assert not any(r[19] == solid.HAIR and r[13] > 1.3 for r in b)


def test_unknown_moods_and_toppings_say_where():
    for changes, words in (({"acts": [{"who": "dog", "do": "feel", "mood": "smug", "start": 0}]}, ("acts[0]", "mood", "smug")), ({"acts": [{"who": "dog", "do": "feel", "start": 0}]}, ("acts[0]", "mood")),
                           ({"things": [{"id": "ball", "kind": "pot", "fill": "ramen", "topping": ["gold"]}]}, ("topping", "gold")), ({"things": [{"id": "ball", "kind": "pot", "fill": "ramen", "topping": 3}]}, ("topping", "목록"))):
        problems = scene.check(small(**changes))[1]
        assert any(all(w in p for w in words) for p in problems), problems


# ---- 곳
@pytest.mark.parametrize("kind", NEW_PLACES)
def test_new_places_are_furnished_and_step_aside_for_the_story(kind):
    def made(**more):
        return Show(scene.normalize(small(set={"kind": kind, **more}, things=[], acts=[{"who": "dog", "do": "wag", "start": 0}])), 2)
    full, bare = made(), made(decor=False)
    assert len(full.static) > len(bare.static) + 30  # 물건이 놓여 있고 끌 수 있다
    near = [r for r in full.static.rows[len(bare.static):] if r[14] > 1.2 and r[13] < .7]
    assert len(near) >= 4 or kind == "rooftop"  # 화면 아래쪽에 올 앞바닥도 비지 않는다
    spec = small(set={"kind": kind}, things=[{"id": "box", "kind": "table", "at": "back"}], cast=[{"id": "man", "kind": "adult", "at": "back left"}], acts=[{"who": "man", "do": "walk", "to": "right", "start": 0, "end": .8}], camera=[{"look": "man"}])
    show = Show(scene.normalize(spec), 4)
    for t in np.linspace(0, 4, 9):  # 장식 속을 지나가지 않는다
        x, z = show.root(show.roles["man"], t)[:2]
        assert not any(abs((x - b[0]) * np.cos(b[2]) - (z - b[1]) * np.sin(b[2])) < b[3] and abs((x - b[0]) * np.sin(b[2]) + (z - b[1]) * np.cos(b[2])) < b[4] for b in show._fixed), (kind, t)


def test_one_wall_of_the_elevator_is_left_out_when_the_camera_is_behind_it():
    stage = sets.make(scene.normalize(small(set={"kind": "elevator"}))["set"])
    rows = stage.kit.array()
    front, side, inside = (len(stage.seen(rows, np.array(eye))) for eye in ((0, 1.2, 5), (4, 1.2, 4), (0, 1.2, 0)))
    assert front == inside == len(rows) and side < len(rows) - 10


def wide_open(show, camera, t, name):
    """카메라에서 그 인물까지, 카메라에만 보이는 벽·천장(GHOST)에 막히지 않은 몫."""
    kit, view = show.kit(t), camera.view(t)
    mine = kit.array()[np.array(kit.owners) == name]
    rows = show.stage.seen(kit.array(), view.eye)
    walls = rows[rows[:, 15].astype(int) // 8 % 2 == solid.GHOST]
    hit, _ = tree.cast(walls[walls[:, [3, 7, 11]].max(1) > .4], view.eye, mine[:, 12:15] - view.eye)
    return float((hit > .97).mean())


@pytest.mark.parametrize("kind", ["room", "shop", *(k for k in NEW_PLACES if k not in ("rooftop", "alley"))])
def test_no_wall_or_ceiling_hides_the_people_from_any_height(kind):
    """욕실·복도·사무실을 위(top)에서 찍으면 카메라가 천장 밖으로 나가 빈 화면이 되던 것(이슈 #187 검토 3)."""
    for look, size, height, side in ((["man", "pal"], "all", "top", "auto"), (["man", "pal"], "all", "high", "right"), ("man", "full", "top", "left"), (["man", "pal"], "all", "eye", "left")):
        spec = small(set={"kind": kind}, things=[], cast=[{"id": "man", "kind": "adult", "at": "left"}, {"id": "pal", "kind": "adult", "at": "right"}], acts=[], camera=[{"look": look, "size": size, "height": height, "from": side}])
        _, show, camera = draw.prepare(spec, 2)
        assert wide_open(show, camera, 1, "man") > .95 and not any("가려질" in w for w in camera.warnings), (size, height, side)


def test_inside_the_room_every_wall_is_still_there():
    for kind in ("room", "hallway", "office"):
        stage = sets.make(scene.normalize(small(set={"kind": kind}))["set"])
        rows, tall = stage.kit.array(), stage.limit[3] + .3
        assert len(stage.seen(rows, np.array([0, tall - .02, 5]))) == len(rows) > len(stage.seen(rows, np.array([0, tall + .1, 5]))), kind


def test_a_very_tall_thing_can_be_filmed():
    for size in ("knee", "full", "detail"):
        spec = small(set={"kind": "alley"}, things=[{"id": "pole", "kind": "utility_pole", "at": "center", "size": 1.98}], cast=[], acts=[], camera=[{"look": "pole", "size": size, "height": "top"}])
        _, show, camera = draw.prepare(spec, 2)
        assert np.isfinite(camera.view(1).eye).all()


def test_a_night_studio_is_dark_and_far_cameras_do_not_fade_people():
    def rays(**more):
        return sets.make(scene.normalize(small(set={"kind": "studio", **more}))["set"]).light
    night, day = rays(time="night", wall="navy", floor="gray"), rays(floor="gray")
    assert night["haze"].max() < .2 and day["haze"].min() > .5  # 안개의 빛깔이 어둡다
    assert day["haze_far"] == 11.0
    assert paint.clear(11.0, 9.0) > 20 and paint.clear(11.0, 4.0) == 11.0 and paint.clear(38.0, 1e4) == 38.0


def test_flowing_things_can_come_from_a_head():
    spec = small(things=[{"id": "steam", "kind": "smoke", "at": {"on": "dog"}}, {"id": "spit", "kind": "stream", "at": {"on": "dog"}, "to": "right"}], acts=[{"who": "dog", "do": "wag", "start": 0}])
    show = Show(scene.normalize(spec), 4)
    for t in (0, 2, 4):
        root, _ = show.pose("dog", t)
        assert np.hypot(*(show.item("steam", t)[:3, 3] - root[:3, 3])[[0, 2]]) < .6 and show.item("steam", t)[1, 3] > .4
        assert np.isfinite(show.kit(t).array()).all()


# ---- 앉아 먹기·높은 곳
def test_seated_people_eat_where_they_sit_and_keep_looking():
    spec = {"version": 1, "set": {"kind": "room"},
            "things": [{"id": "table", "kind": "table", "at": "center"}, {"id": "c1", "kind": "chair", "at": {"by": "table", "side": "left"}, "face": "table"}, {"id": "c2", "kind": "chair", "at": {"by": "table", "side": "right"}, "face": "table"},
                       {"id": "bowl", "kind": "bowl", "at": {"on": "table", "side": "left"}, "fill": "rice"}, {"id": "soup", "kind": "bowl", "at": {"on": "table", "side": "right"}, "fill": "soup"}],
            "cast": [{"id": "man", "kind": "adult", "at": {"on": "c1"}, "pose": "sit"}, {"id": "kid", "kind": "child", "at": {"on": "c2"}, "pose": "sit"}],
            "acts": [{"who": "man", "do": "look", "to": "kid", "start": 0}, {"who": "man", "do": "eat", "what": "bowl", "start": .1, "end": .9}, {"who": "kid", "do": "eat", "what": "soup", "start": .2, "end": 1}],
            "camera": [{"look": ["man", "kid"]}]}
    show = Show(scene.normalize(spec), 5)
    man, kid = show.roles["man"], show.roles["kid"]
    assert man.pose == kid.pose == "chair" and not man.trips and not kid.trips and not show.warnings
    for t in np.linspace(0, 5, 11):
        root, p = show.pose("man", t)
        face = root[:3, :3] @ man.body.frames(p)[2][:3, 0]
        assert face @ [1, 0, 0] > .6, t  # 상대(오른쪽)를 본다
    hands = np.array([show.pose("man", t)[1]["hands"] for t in np.linspace(1.2, 4, 30)])
    assert np.ptp(hands[..., 1], axis=0).max() > .1  # 손이 그릇과 입 사이를 오간다


def test_a_pot_on_the_counter_can_be_seen_touched_and_taken():
    spec = small(things=[{"id": "counter", "kind": "counter", "at": "back"}, {"id": "pot", "kind": "pot", "at": {"on": "counter"}}], cast=[{"id": "mom", "kind": "adult", "at": {"by": "pot"}}],
                 acts=[{"who": "mom", "do": "look", "to": "pot", "start": 0}, {"who": "mom", "do": "reach", "to": "pot", "start": .1, "end": .4}, {"who": "mom", "do": "grab", "what": "pot", "start": .5, "end": .8}], camera=[{"look": ["mom", "pot"]}])
    _, show, camera = draw.prepare(spec, 5)
    assert not show.warnings and not camera.warnings and show.item("pot", 0)[1, 3] == pytest.approx(.8)
    root, p = show.pose("mom", 1.3)
    hand = solid.put(root, p["hands"][show._hand(show.roles["mom"], root, show._centre("pot", 1.3))] * show.roles["mom"].body.size)
    assert hand[1] > .75 and np.linalg.norm(hand - show._centre("pot", 1.3)) < .35
    assert show._holder("pot", 4.9) == "mom"
    for t in (0, 2.5, 5):
        spot = camera.view(t).spot(show._centre("pot", t))[0][0]
        assert 0 < spot[0] < 1 and 0 < spot[1] < .55


# ---- 씨앗값·초안과 고화질
def test_the_seed_changes_only_the_small_motions():
    clean, seconds = scene.normalize(SAMPLES["6_flood"]["scene"]), SAMPLES["6_flood"]["seconds"]
    a, b, c = Show(clean, seconds, 7), Show(clean, seconds, 7), Show(clean, seconds, 8)
    for t in (0, 2.2, 5):
        assert np.array_equal(a.kit(t).array(), b.kit(t).array())
        far = np.abs(a.root_matrix(a.roles["man"], t)[:3, 3] - c.root_matrix(c.roles["man"], t)[:3, 3]).max()
        assert 0 < far < .3
    assert np.array_equal(shots.Camera(a).view(3).eye, shots.Camera(b).view(3).eye)


def test_runner_passes_quality_and_seed_and_reports_times(monkeypatch, tmp_path):
    sent = {}

    def run(argv, limit, on_line=None, cancelled=None):
        sent.update(json.loads(Path(argv[-1]).read_text(encoding="utf-8")))
        (tmp_path / "x.mp4").write_bytes(b"v")
        return 0, {"ok": True, "renderer": "g", "frames": 30, "seconds": 9, "fps": 4, "recipe_hash": "h", "warnings": [], "prepare": 1.5, "draw": 7.5}, "", 300
    monkeypatch.setattr(runner, "run", run)
    info = runner.draw(block_job(kind="final", quality="draft", seed=41), None, tmp_path / "x.mp4", tmp_path, None)
    assert (sent["quality"], sent["seed"]) == ("draft", 41) and (info["prepare"], info["draw"]) == (1.5, 7.5)
    runner.draw(block_job(kind="final"), None, tmp_path / "x.mp4", tmp_path, None)
    assert sent["seed"] == 0


# ---------------------------------------------------------------- 실제로 그리기(moderngl·OpenGL이 있을 때)
@pytest.fixture(scope="module")
def gl():
    pytest.importorskip("moderngl")
    try:
        return engine.open_context()
    except engine.RenderError as exc:
        pytest.skip(str(exc))


def test_scenes_of_engine_2_are_drawn_the_same(gl):
    """엔진 2가 그린 견본(baselines/blocks_engine2.png: 견본 여덟과 밤·저녁·들판·길의 가운데 때)과 견준다. 사람의 입(담담해짐)과 앞치마의 배 말고는 같아야 한다."""
    import cv2
    old = cv2.imread(str(Path(__file__).parent / "baselines" / "blocks_engine2.png"))[:, :, ::-1].astype(int)
    painter = paint.Painter(gl, 180, 320, "draft")
    for n, sample in enumerate([*SAMPLES.values(), *listed("sets")]):
        _, show, camera = draw.prepare(sample["scene"], sample["seconds"])
        new = painter.picture(*draw.moment(show, camera, .55 * sample["seconds"]), show.stage.light).astype(int)
        was = old[n // 6 * 320:n // 6 * 320 + 320, n % 6 * 180:n % 6 * 180 + 180]
        assert (np.abs(new - was).max(2) > 12).mean() < .008, n  # 앞치마 견본이 그래픽카드에 따라 .003~.0055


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


def test_draft_and_high_quality_show_the_same_moment(gl):
    """크기와 품질이 달라도 같은 설명·씨앗값이면 같은 때의 구도와 동작이 같다."""
    import cv2
    sample = SAMPLES["6_flood"]
    pictures = []
    for wide, quality in ((180, "draft"), (360, "normal")):
        _, show, camera = draw.prepare(sample["scene"], sample["seconds"], 11)
        picture = paint.Painter(gl, wide, wide * 16 // 9, quality).picture(*draw.moment(show, camera, 3.1), show.stage.light)
        pictures.append(cv2.GaussianBlur(cv2.resize(picture, (180, 320), interpolation=cv2.INTER_AREA), (0, 0), 2).astype(float))
    assert np.abs(pictures[0] - pictures[1]).mean() < 5


def test_water_smoke_and_fire_are_drawn(gl, tmp_path):
    import cv2
    colors = {}
    for name, u in (("6_flood", .6), ("7_hose", .45)):
        draw.render(SAMPLES[name]["scene"], SAMPLES[name]["seconds"], 180, 320, 30, "still", tmp_path / f"{name}.jpg", ctx=gl, quality="draft", at=u)
        colors[name] = cv2.imread(str(tmp_path / f"{name}.jpg")).astype(int)
    soup = colors["6_flood"][240:]
    assert ((soup[..., 2] > soup[..., 0] + 60) & (soup[..., 2] > soup[..., 1] + 20)).mean() > .7  # 아래는 온통 국물
    fire = colors["7_hose"]
    assert ((fire[..., 2] > 200) & (fire[..., 1] > 130) & (fire[..., 0] < 120)).mean() > .01
