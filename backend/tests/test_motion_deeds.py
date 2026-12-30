"""행동 하나로 적는 붓기·넣기·쌓기·문 두드리기와 2판의 구도(이슈 #191). 그래픽 없이 돈다."""

import itertools
import json
import math
from pathlib import Path
import sys

import numpy as np
import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
pytest.importorskip("cv2")

from motion.blocks import draw, pools, scene, solid  # noqa: E402
from motion.blocks.play import Show  # noqa: E402

TABLE = {"id": "table", "kind": "table", "at": "center"}
POT = {"id": "pot", "kind": "pot", "at": {"on": "table"}}
SECONDS = 5


def spec(things=(), cast=(("dad", "left"),), acts=(), version=2, camera=(), kind="room"):
    people = [{"id": c[0], "kind": c[2] if len(c) > 2 else "adult", "at": c[1]} if isinstance(c, tuple) else c for c in cast]
    return {"version": version, "set": {"kind": kind}, "things": list(things), "cast": people, "acts": list(acts), "camera": list(camera)}


def play(**more):
    return Show(scene.normalize(spec(**more)), SECONDS)


def filmed(**more):
    _, show, camera = draw.prepare(spec(**more), SECONDS)
    return show, camera


def times(a=0.0, b=SECONDS, fps=20):
    return np.arange(a, b + 1e-9, 1 / fps)


def rows_of(show, name, t):
    kit = show.kit(t)
    return kit.array()[np.array(kit.owners) == name]


def face(show, name, t, eye):
    """얼굴이 눈 쪽을 보는 정도(1: 똑바로, 0: 옆모습, -1: 뒤통수)."""
    root, p = show.pose(name, t)
    to = eye - root[:3, 3]
    return float(root[:3, :3] @ show.roles[name].body.frames(p)[2][:3, 0] @ to / np.linalg.norm(to))


# ---------------------------------------------------------------- 붓기
def pouring(what="bottle", to=POT, **act):
    return dict(things=[TABLE, to, {"id": "it", "kind": what, "at": "left"}], acts=[{"who": "dad", "do": "pour", "what": "it", "to": to["id"], "start": .1, "end": .8, **act}])


@pytest.mark.parametrize("what", ["bottle", "cup", "bucket", "pot"])
@pytest.mark.parametrize("to", [POT, {"id": "pot", "kind": "water_tank", "at": "center"}, {"id": "pot", "kind": "cup", "at": {"on": "table"}, "size": 1.5}])
def test_water_runs_from_the_mouth_of_what_is_held_into_the_vessel(what, to):
    things = pouring(what, to)
    if to["kind"] == "water_tank":
        things["things"] = things["things"][1:]
    show = play(**things)
    a, b = show._streams[0]["span"]
    assert b - a > .5
    for t in times(a + .5, b - .05, 8):
        assert show._holder("it", t) == "dad"
        mouth = solid.put(show.item("it", t), show.spout("it")[0])
        flow = rows_of(show, "it", t)
        flow = flow[(flow[:, 19] == solid.WATER) & (np.linalg.norm(flow[:, 12:15] - mouth, axis=1) > 0)]
        rim, inner = show.rim("pot", t), show._inner("pot")
        assert len(flow) > 8 and np.linalg.norm(flow[:, 12:15] - mouth, axis=1).min() < .06, t  # 입에서 나온다
        low = flow[flow[:, 13].argmin(), 12:15]
        assert math.hypot(low[0] - rim[0], low[2] - rim[2]) < inner and low[1] < rim[1], t  # 안으로 떨어진다
        assert flow[:, 13].max() < mouth[1] + .75, t  # 천장에서 쏟아지지 않는다
        # 그릇의 벽을 뚫지 않는다: 가장자리 아래의 물은 모두 안쪽에 있다
        under = flow[flow[:, 13] < rim[1] - .02]
        assert (np.hypot(under[:, 12] - rim[0], under[:, 14] - rim[2]) < inner * 1.06).all(), t


@pytest.mark.parametrize("fill", [None, "water"])
def test_the_vessel_starts_low_and_rises_while_poured_into(fill):
    to = {**POT, **({"fill": fill} if fill else {})}
    show = play(**pouring(to=to))
    a, b = show._streams[0]["span"]
    levels = [show.pool("pot", t).level for t in times()]
    assert levels == sorted(levels) and levels[0] <= pools.LEFT and levels[-1] == pytest.approx(1)  # 처음부터 차 있다고 적었어도 차오르는 것이 보인다
    assert show.pool("pot", a).level == levels[0] and .1 < show.pool("pot", (a + b) / 2 + .2).level - levels[0] < .9
    tops = [rows_of(show, "pot", t) for t in (0, SECONDS)]
    wet = [rows[rows[:, 19] == solid.WATER][:, 13] for rows in tops]
    assert (len(wet[0]) == 0 or wet[0].max() < wet[1].max() - .05) and len(wet[1])


def test_noodles_poured_from_the_bag_fall_as_a_block_and_the_bag_stays_in_hand():
    show = play(**pouring("ramen_bag", {**POT, "fill": "water"}))
    a, _ = show._streams[0]["span"]
    assert show.pool("pot", a).solid == "" and show.pool("pot", SECONDS).solid == "noodles"
    falling = [len(rows_of(show, "it", t)) for t in times(a - .1, a + .6)]
    assert max(falling) > falling[0] and show._holder("it", SECONDS) == "dad"


def test_makes_decides_what_the_vessel_ends_with():
    show = play(**pouring(makes="ramen"))
    end = show.pool("pot", SECONDS)
    assert (end.liquid, end.solid) == ("broth", "noodles") and show.pool("pot", 0) == pools.Pool()


@pytest.mark.parametrize("acts, what, words", [
    ([{"who": "dad", "do": "pour", "what": "it", "to": "table"}], "bottle", "담을 수 없어요"),
    ([{"who": "dad", "do": "pour", "what": "it", "to": "pot"}], "apple", "add"),
    ([{"who": "dad", "do": "add", "what": "it", "to": "mom"}], "apple", "인물"),
    ([{"who": "dad", "do": "knock", "to": "table"}], "apple", "문이 아니에요"),
    ([{"who": "dad", "do": "pour", "to": "pot"}], "bottle", "들고 있는 것이 없어요"),
    ([{"who": "dad", "do": "pour", "what": "it", "to": "it"}], "cup", "그 자신"),
])
def test_what_cannot_be_done_is_said_in_words(acts, what, words):
    _, problems, _ = scene.check(spec([TABLE, POT, {"id": "it", "kind": what}], cast=[("dad", "left"), ("mom", "right")], acts=acts))
    assert problems and any(words in p for p in problems), problems


# ---------------------------------------------------------------- 넣기
@pytest.mark.parametrize("to, fill, what, ends", [
    (POT, "water", "ramen_bag", ("water", "noodles")), (POT, "broth", "noodle_block", ("broth", "noodles")), (POT, "water", "soup_packet", ("broth", "")),
    ({"id": "pot", "kind": "water_tank", "at": "center"}, "water", "ramen_bag", ("water", "noodles")),
])
def test_what_is_added_goes_over_the_rim_and_changes_what_is_inside(to, fill, what, ends):
    things = [*([TABLE] if to is POT else []), {**to, "fill": fill}, {"id": "it", "kind": what}]
    show = play(things=things, acts=[{"who": "dad", "do": "add", "what": "it", "to": "pot", "start": .1, "end": .6}])
    at = show._adds["it"][0]
    before, after = show.pool("pot", at), show.pool("pot", SECONDS)
    assert (before.liquid, before.solid) == (fill, "") and (after.liquid, after.solid) == ends
    assert len(rows_of(show, "it", at - .05)) and not len(rows_of(show, "it", at + .6))  # 들어가 사라진다
    rim, inner = show.rim("pot", at), show._inner("pot")
    for t in times(at, at + .4, 60):
        x, y, z = show.item("it", t)[:3, 3]
        assert y > rim[1] - .12 or math.hypot(x - rim[0], z - rim[2]) < inner, t  # 벽을 뚫지 않고 넘어간다


def test_a_plain_thing_added_stays_inside():
    show = play(things=[TABLE, {"id": "pot", "kind": "basket", "at": {"on": "table"}}, {"id": "it", "kind": "apple"}], acts=[{"who": "dad", "do": "add", "what": "it", "to": "pot", "start": .1}])
    assert len(rows_of(show, "it", SECONDS)) and math.hypot(*(show.item("it", SECONDS) - show.item("pot", SECONDS))[[0, 2], 3]) < .1


def test_noodles_written_as_already_there_appear_only_after_they_are_added():
    show = play(things=[TABLE, {**POT, "fill": "ramen"}, {"id": "it", "kind": "ramen_bag"}], acts=[{"who": "dad", "do": "add", "what": "it", "to": "pot", "start": .2}])
    assert show.pool("pot", 0).solid == "" and show.pool("pot", SECONDS).solid == "noodles"


# ---------------------------------------------------------------- 문 두드리기
KNOCK = {"who": "dad", "do": "knock", "to": "door", "answer": "nb", "start": 0, "end": .65}
DOOR = {"id": "door", "kind": "door", "at": "center"}


@pytest.mark.parametrize("at", ["left", "right", "front"])
def test_knocking_opens_the_door_and_the_one_inside_walks_out(at):
    show = play(things=[DOOR], cast=[("dad", at), ("nb", "center")], acts=[KNOCK], kind="hallway")
    opens = show._doors["door"][0]
    m = show.items["door"].rest
    assert show.door("door", opens) == 0 and show.door("door", SECONDS) == 1
    assert all(not len(rows_of(show, "nb", t)) for t in times(0, opens, 6)) and len(rows_of(show, "nb", SECONDS))
    root, _ = show.pose("nb", SECONDS)
    assert m[2, 3] + .3 < root[2, 3] < m[2, 3] + 1.2 and abs(root[0, 3] - m[0, 3]) < .5
    other, _ = show.pose("dad", SECONDS)
    assert math.hypot(*(root - other)[[0, 2], 3]) > .4  # 서로 겹치지 않는다


def test_the_knocking_hand_touches_the_door_again_and_again_and_never_goes_through():
    show = play(things=[DOOR], cast=[("dad", "left"), ("nb", "center")], acts=[KNOCK])
    (_, a, b, _), = [o for o in show.roles["dad"].overlays if o[0] == "knock"]
    m, gaps = show.items["door"].rest, []
    for t in times(a + .3, b - .4, 60):
        root, p = show.pose("dad", t)
        hands = [solid.put(root, np.array(h) * show.roles["dad"].body.size) for h in p["hands"]]
        gaps.append(min(h[2] for h in hands) - m[2, 3])
    turns = np.diff(np.sign(np.diff(gaps)))
    assert (turns > 0).sum() >= 2 and .02 < min(gaps) < .14 and max(gaps) - min(gaps) > .04


@pytest.mark.parametrize("kind, back", [("hallway", "room"), ("kitchen", "room"), ("yard", "frame")])
def test_the_way_through_the_open_door_is_clear(kind, back):
    """문 안쪽의 검은 판과 벽의 띠가 나오는 사람을 가로막아 눈·신발만 허공에 떠 보였다."""
    show = play(things=[DOOR], cast=[("dad", "left"), ("nb", "center")], acts=[KNOCK], kind=kind)
    assert show._hollow == {"door": back}
    opens, (x, _, z) = show._doors["door"][0], show.items["door"].rest[:3, 3]
    kit = show.kit(opens + .5)
    low, high = solid.bounds(kit.array()[~np.isin(kit.owners, ["dad", "nb"])])
    inside = (low < (x + .1, 1.7, z - .06)).all(1) & (high > (x - .3, .1, z - 1.2)).all(1)  # 문짝은 안쪽 오른편으로 열려 있다
    assert not inside.any()
    behind = (low < (x + .1, 1.7, z - 1.2)).all(1) & (high > (x - .3, .1, z - 1.4)).all(1)
    assert behind.any() == (back == "room")  # 방 안에서는 문 뒤가 어두운 칸으로 막혀 있다
    for t in times(opens + .02, opens + .6):  # 열리는 문짝이 사람을 뚫고 지나가지 않는다
        leaf = max(rows_of(show, "door", t), key=lambda r: r[7] if r[3] < .03 and r[11] > .3 and r[14] > z - .7 else 0)
        body = rows_of(show, "nb", t)[:, 12:15]
        local = (body - leaf[12:15]) @ np.stack([leaf[0:3], leaf[4:7], leaf[8:11]], 1)
        assert not (np.abs(local) < leaf[[3, 7, 11]] + (.03, 0, 0)).all(1).any(), t


@pytest.mark.parametrize("who, other", [("adult", "adult"), ("child", "adult"), ("adult", "child")])
def test_the_one_who_opens_the_door_shows_the_face_while_talking(who, other):
    show, camera = filmed(things=[DOOR], cast=[("dad", "right", who), ("nb", "center", other)], acts=[{**KNOCK, "end": .5}, {"who": "nb", "do": "talk", "start": .65}], kind="hallway")
    assert min(face(show, "nb", t, camera.view(t).eye) for t in (3.8, 4.4, 4.9)) > -.1


def test_nobody_comes_out_when_no_one_answers():
    show = play(things=[DOOR], acts=[{"who": "dad", "do": "knock", "to": "door"}])
    assert not show._doors


# ---------------------------------------------------------------- 쌓기
FOUR = ("a", "left"), ("b", "back"), ("c", "right"), ("d", "front left")


@pytest.mark.parametrize("to", ["table", "center", "front"])
@pytest.mark.parametrize("what", ["ramen_bag", "box"])
def test_each_puts_theirs_on_the_next_place_of_one_heap(to, what):
    cast = FOUR if to != "front" else FOUR[:3]
    things = [*([TABLE] if to == "table" else []), *({"id": "it_" + c, "kind": what, **({"size": .6} if what == "box" else {})} for c, _ in cast)]
    acts = [{"who": c, "do": "stack", "what": "it_" + c, "to": to, "start": .05 + .14 * i, "end": .4 + .14 * i} for i, (c, _) in enumerate(cast)]
    show = play(things=things, cast=cast, acts=acts)
    low, high = zip(*[(lambda b: (b[0].min(0), b[1].max(0)))(solid.bounds(rows_of(show, "it_" + c, SECONDS))) for c, _ in cast])
    ground = show.items["table"].top if to == "table" else 0
    assert min(l[1] for l in low) == pytest.approx(ground, abs=.02)
    assert max(l[1] for l in low) > ground + .04, "한 줄로만 늘어놓았다"
    middle = np.mean([(l + h) / 2 for l, h in zip(low, high)], 0)
    for l, h in zip(low, high):
        assert np.hypot(*((l + h) / 2 - middle)[[0, 2]]) < .65  # 한 더미
    for (l0, h0), (l1, h1) in itertools.combinations(zip(low, high), 2):  # 파고들지 않는다
        assert (np.minimum(h0, h1) - np.maximum(l0, l1)).min() < .035
    at = [max(when for when, who, *_ in show.items["it_" + c].holds) for c, _ in cast]
    assert at == sorted(at)


# ---------------------------------------------------------------- 카메라의 기본값
@pytest.mark.parametrize("n", [3, 4, 5])
def test_a_group_fills_the_screen(n):
    cast = [("a", "left"), ("b", "center"), ("c", "right"), ("d", "back left"), ("e", "back right")][:n]
    show, camera = filmed(cast=cast, acts=[{"who": "b", "do": "talk"}])
    view = camera.view(2)
    tall = [camera._share(view, rows_of(show, c, 2))[0] for c, _ in cast]
    assert np.mean(tall) > .3, tall
    kit = show.kit(2, static=False)
    feet = view.spot(kit.array()[:, 12:15])[0][:, 1].max()
    assert feet > .58  # 아래 절반이 빈 바닥이 아니다


@pytest.mark.parametrize("more", [pouring(), dict(things=[DOOR], cast=[("dad", "left"), ("nb", "center")], acts=[KNOCK]), dict(things=[TABLE, {"id": "it", "kind": "ramen_bag"}], acts=[{"who": "dad", "do": "stack", "what": "it", "to": "table", "end": .6}])])
def test_the_face_of_the_one_at_work_is_seen(more):
    show, camera = filmed(**more)
    for do, a, b, _ in show.roles["dad"].overlays:
        t = (a + b) / 2
        assert face(show, "dad", t, camera.view(t).eye) > .1, do


@pytest.mark.parametrize("base", ["sink", "counter", "table"])
@pytest.mark.parametrize("side", ["left", "right"])
def test_the_face_is_seen_when_pouring_at_the_back_wall(base, side):
    things = [{"id": "base", "kind": base, "at": "back " + side}, {**POT, "at": {"on": "base"}}, {"id": "it", "kind": "bottle", "at": {"by": "dad"}}]
    show, camera = filmed(things=things, cast=[("dad", side)], acts=[{"who": "dad", "do": "pour", "what": "it", "to": "pot", "start": .1, "end": .8}], kind="kitchen")
    (_, a, b, _), = [o for o in show.roles["dad"].overlays if o[0] == "pour"]
    assert face(show, "dad", (a + b) / 2, camera.view((a + b) / 2).eye) > 0


def test_the_note_about_small_people_does_not_ask_for_a_size():
    far = dict(cast=[("a", [-2.2, 0]), ("b", [2.2, 0])], acts=[{"who": "a", "do": "talk"}], camera=[{"look": ["a", "b"], "size": "all"}])
    for version in (1, 2):
        note, = [w for w in filmed(**far, version=version)[1].warnings if "너무 작아요" in w]
        assert ("knee" in note) == (version == 1)


def test_a_camera_that_was_written_is_kept():
    clean = scene.normalize(spec(cast=[("a", "left"), ("b", "right"), ("c", "center")], camera=[{"look": "a", "size": "face", "height": "high", "from": "left"}]))
    from motion.blocks.shots import Camera
    camera = Camera(Show(clean, SECONDS))
    assert camera._chosen(clean["camera"][0], 0, SECONDS) == clean["camera"][0]
    assert 25 < camera.shots[0].raise_ < 50 and -90 < camera.shots[0].turn < -45


def test_the_thing_looked_at_is_framed_when_no_camera_is_written():
    clean = scene.normalize(spec([TABLE, POT], acts=[{"who": "dad", "do": "look", "to": "pot"}]))
    assert clean["camera"][0]["look"] == ["dad", "pot"]
    assert scene.normalize(clean) == clean


# ---------------------------------------------------------------- 옛 설명과 새 설명
def test_old_scenes_keep_their_shapes_and_hash_number():
    old, new = (spec([TABLE, {**POT, "fill": "ramen"}, {"id": "s", "kind": "smoke", "at": {"on": "pot"}}], version=v) for v in (1, 2))
    rows = [Show(scene.normalize(s), SECONDS).kit(2).array() for s in (old, new)]
    assert not (rows[0][:, 19] == solid.VAPOR).any() and (rows[1][:, 19] == solid.VAPOR).any()
    assert scene.normalize(old)["camera"][0]["size"] == "full" and scene.engine(old) == scene.FIRST and scene.engine(new) == scene.SECOND
    assert any("version" in p for p in scene.check({**new, "version": 3})[1])


def test_steam_is_thin_and_never_hides_from_the_camera_solver():
    show, camera = filmed(things=[TABLE, POT, {"id": "s", "kind": "smoke", "at": {"on": "pot"}}], camera=[{"look": "s"}])
    rows = show.kit(3).array()
    mist = rows[rows[:, 19] == solid.VAPOR]
    assert 8 < len(mist) <= 64 and (mist[:, 20] < 1).all()  # 셰이더가 받는 수(paint.PUFFS_MOST)


# ---------------------------------------------------------------- 자리([x, z])로 적은 to
@pytest.mark.parametrize("camera", [[], [{"look": "dad"}]])
@pytest.mark.parametrize("do", [n for n, a in scene.ACTS.items() if "to" in (*a[2], *a[3])])
def test_a_place_written_as_numbers_is_taken_or_answered_in_words(do, camera):
    """좌표를 적으면 어느 행동인지도 없이 장면 전체가 거절되던 것(TypeError: unhashable type)."""
    need = (*scene.ACTS[do][2], *scene.ACTS[do][3])
    act = {"who": "dad", "do": do, "to": [.3, .9], "start": .3, "end": .8, **({"what": "it"} if "what" in need else {})}
    before = [{"who": "dad", "do": "grab", "what": "it", "end": .2}] if do in ("drop", "give") else []
    made = spec([{"id": "it", "kind": "cup", "at": {"by": "dad"}}], acts=[*before, act], camera=camera)
    _, problems, _ = scene.check(made)
    if do in ("pour", "add", "knock", "give", "pet", "strike", "pound", "climb", "steady"):
        said = "strike" if do == "pound" else do  # 절구가 아닌 데를 찧는 것은 치기로 읽는다
        assert len(problems) == 1 and f"({said})" in problems[0] and "이름" in problems[0]
        return
    assert not problems
    _, show, _ = draw.prepare(made, SECONDS)
    if do in ("drop", "stack"):
        assert np.hypot(*(show.item("it", SECONDS)[[0, 2], 3] - (.3, .9))) < .05 and show.item("it", SECONDS)[1, 3] < .05


def test_a_dog_carries_a_thing_to_the_place_written_as_numbers():
    show = play(things=[{"id": "it", "kind": "bone", "at": {"by": "dog"}}], cast=[("dog", "left", "dog")], acts=[{"who": "dog", "do": "grab", "what": "it", "end": .2}, {"who": "dog", "do": "drop", "to": [.5, .8], "start": .3, "end": .9}])
    assert np.hypot(*(show.item("it", SECONDS)[[0, 2], 3] - (.5, .8))) < .05


# ---------------------------------------------------------------- 알림
@pytest.mark.parametrize("things, acts, word", [
    ([TABLE, POT, {"id": "w", "kind": "stream", "to": {"in": "pot"}, "lift": 1.5}], [], "pour"),
    ([TABLE, POT, {"id": "it", "kind": "ramen_bag", "at": {"on": "table"}}], [{"who": "dad", "do": "grab", "what": "it"}, {"who": "dad", "do": "drop", "what": "it", "to": {"in": "pot"}, "start": .5}], "add"),
    ([DOOR], [{"who": "dad", "do": "reach", "to": "door"}], "knock"),
])
def test_doing_it_the_long_way_is_answered_with_the_deed(things, acts, word):
    _, problems, notes = scene.check(spec(things, acts=acts))
    assert not problems and any(word in n for n in notes), notes
    assert not any(word in n for n in scene.check(spec(things, acts=acts, version=1))[2])


def test_putting_one_by_one_in_one_place_is_answered_with_stack():
    acts = [a for c in "ab" for a in ({"who": c, "do": "grab", "what": "it_" + c}, {"who": c, "do": "drop", "what": "it_" + c, "to": "center", "start": .5})]
    _, problems, notes = scene.check(spec([{"id": "it_" + c, "kind": "ramen_bag", "at": {"by": c}} for c in "ab"], cast=[("a", "left"), ("b", "right")], acts=acts))
    assert not problems and any("stack" in n for n in notes)


@pytest.mark.parametrize("version", [1, 2])
def test_what_floats_before_the_one_who_grabs_it_later_is_held_from_the_start(version):
    """라면 편 장면 17: 이웃 앞에 떠 있던 김치통이 옆 싱크대로 옮겨져 이웃이 거기까지 걸어갔다."""
    show = play(things=[{"id": "sink", "kind": "sink", "at": [1.5, -1.2]}, {"id": "it", "kind": "kimchi_box", "at": [1.12, -.55], "lift": .7}], cast=[{"id": "nb", "kind": "adult", "at": [.8, -.6], "face": "front"}],
                acts=[{"who": "nb", "do": "grab", "what": "it", "start": .22}], version=version)
    assert show._holder("it", 0) == "nb" and not show.roles["nb"].trips and not any("떠 있어" in w for w in show.warnings)


@pytest.mark.parametrize("version", [1, 2])
def test_walking_up_to_what_floats_before_one_is_not_a_reason_to_put_it_away(version):
    """장면 17의 다른 꼴: 집을 김치통 곁으로 걸어간(walk) 다음 집는다(grab)."""
    acts = [{"who": "nb", "do": "walk", "to": {"by": "it"}, "end": .2}, {"who": "nb", "do": "grab", "what": "it", "start": .22}]
    show = play(things=[{"id": "sink", "kind": "sink", "at": [1.5, -1.2]}, {"id": "it", "kind": "kimchi_box", "at": [1.12, -.55], "lift": .7}], cast=[{"id": "nb", "kind": "adult", "at": [.8, -.6], "face": "front"}], acts=acts, version=version)
    assert show._holder("it", 0) == "nb" and not show.roles["nb"].trips and not show.warnings


def test_two_things_put_down_on_one_place_stand_side_by_side():
    things = [{"id": "sink", "kind": "sink", "at": [1.5, -1.2]}, *({"id": n, "kind": "kimchi_box", "at": at, "lift": 1.1} for n, at in (("one", [1.2, -.8]), ("two", [1.25, -.75])))]
    show = play(things=things, cast=[{"id": "nb", "kind": "adult", "at": [.4, .3]}, ("me", "left")], acts=[{"who": "nb", "do": "reach", "to": "one", "start": .6}, {"who": "me", "do": "reach", "to": "two", "start": .6}])
    (l0, h0), (l1, h1) = [(b[0].min(0), b[1].max(0)) for b in (solid.bounds(rows_of(show, n, 0)) for n in ("one", "two"))]
    assert abs(l0[1] - l1[1]) < .01 and (np.minimum(h0, h1) - np.maximum(l0, l1)).min() < .02


def test_the_deed_samples_are_clean_and_leave_the_camera_to_the_engine():
    rows = json.loads((SCRIPTS / "motion" / "samples" / "blocks" / "sets" / "deeds.json").read_text(encoding="utf-8"))
    assert {a["do"] for r in rows for a in r["scene"]["acts"]} >= {"pour", "add", "stack", "knock", "talk"}
    for row in rows:
        clean, problems, warnings = scene.check(row["scene"])
        assert clean["version"] == 2 and "camera" not in row["scene"] and not problems and not warnings, row["name"]
        _, show, camera = draw.prepare(row["scene"], row["seconds"])
        assert not show.warnings and not camera.warnings, row["name"]


# ---------------------------------------------------------------- 든 것으로 천장·벽·바닥 치기(이슈 #204)
SAMPLES = SCRIPTS / "motion" / "samples"
KEPT = json.loads((Path(__file__).parent / "baselines" / "blocks_kept.json").read_text(encoding="utf-8"))
AXIS = {"ceiling": (1, 1), "wall": (0, 1), "right wall": (0, 1), "left wall": (0, -1), "floor": (1, -1)}


def striking(what="broom", to="ceiling", who=("dad", "center"), kind="room", things=(), acts=(), **act):
    return dict(things=[{"id": "it", "kind": what}, *things], cast=[who], kind=kind, acts=[*acts, {"who": "dad", "do": "strike", "what": "it", "to": to, "start": .1, **act}])


def hits(show, name="dad"):
    return next(more for do, _, _, more in show.roles[name].overlays if do == "strike")


def far_end(rows, way):
    """조각들의 겉에 점을 찍어 way 쪽 끝을 잰다(엔진이 닿는 자리를 푸는 셈과 따로)."""
    ends, round_ = [], np.linspace(0, math.tau, 361)
    for row in rows:
        axes, half, c, kind = np.array([row[0:3], row[4:7], row[8:11]]), row[[3, 7, 11]], row[12:15], int(row[15]) % 8
        if kind == solid.BOX:
            ends.append(max((c + (np.array(s) * (half - row[20])) @ axes) @ way for s in itertools.product((-1, 1), repeat=3)) + row[20])
        elif kind == solid.BALL:
            ends.append(c @ way + np.linalg.norm(half * (axes @ way)))
        else:
            rings = [c + s * half[1] * axes[1] + wide * (np.cos(round_)[:, None] * axes[0] + np.sin(round_)[:, None] * axes[2]) for s, wide in ((-1, row[21]), (1, row[22]))]
            ends.append(max((ring @ way).max() for ring in rings))
    return max(ends)


def surface(show, to, spot):
    """그 면의 자리: 세트의 벽·천장·바닥을 이루는 조각에서 바로 읽는다."""
    axis, side = AXIS[to]
    low, high = solid.bounds(show.stage.kit.array())
    around = [i for i in range(3) if i != axis]
    here = (low[:, around] <= spot[around]).all(1) & (high[:, around] >= spot[around]).all(1)
    if to == "floor":
        return float(high[here & (high[:, 1] < .1), 1].max())
    face = (low if side > 0 else high)[here, axis]
    return float(side * min(side * v for v in face if side * v > (1.5 if axis == 1 else 1)))


@pytest.mark.parametrize("who", [("dad", "center"), ("dad", "center", "child")])
@pytest.mark.parametrize("what", ["broom", "stick", "back_scratcher", "ladle"])  # 긴 것 둘, 짧은 것 둘
@pytest.mark.parametrize("to", ["ceiling", "wall", "left wall", "floor"])
def test_the_tip_touches_the_surface_at_every_hit(to, what, who):
    """칠 때마다 끝이 면에 닿고(4mm 안), 그 사이에는 떨어지며, 한 번도 면을 뚫지 않는다. 손은 도구를 쥐고 있다."""
    show = play(**striking(what, to, who))
    more = hits(show)
    axis, side = AXIS[to]
    way, face = np.eye(3)[axis] * side, surface(show, to, more["spot"])

    def gap(t):
        return side * face - far_end(rows_of(show, "it", t), way)
    beats = [t for t in more["hits"] if t <= SECONDS]
    assert len(beats) >= 4
    for t in beats:
        assert abs(gap(t)) < .004, (t, gap(t))
    assert min(gap(t) for t in times(fps=15)) > -.004
    assert all(gap((a + b) / 2) > .05 for a, b in zip(beats, beats[1:]))
    size = show.roles["dad"].body.size
    for t in beats:
        root, p = show.pose("dad", t)
        grip = solid.put(show.item("it", t), more["grip"])
        assert np.linalg.norm(solid.put(root, p["hands"][1] * size) - grip) < .05 * size, t
        assert (grip - solid.put(root, show.roles["dad"].body.shoulder(show.roles["dad"].body.frames(p)[0], 1) * size)) @ way > (-.05 if to != "floor" else 0), t  # 팔과 도구가 면 쪽으로


@pytest.mark.parametrize("what", ["broom", "ladle"])
@pytest.mark.parametrize("kind", scene.CEILED)
def test_the_struck_ceiling_is_joined_to_the_walls_and_seen_with_the_face(kind, what):
    show, camera = filmed(**striking(what, kind=kind))
    rows, more = show.stage.kit.array(), hits(show)
    low, high = solid.bounds(rows)
    slab = max((i for i in range(len(rows)) if low[i, 1] > 1.8 and abs(low[i, 1] - more["spot"][1]) < .004), key=lambda i: rows[i, 3] * rows[i, 11])
    back = max((i for i in range(len(rows)) if high[i, 2] < 0 and low[i, 1] < .05), key=lambda i: rows[i, 3] * rows[i, 7])
    assert high[back, 1] >= low[slab, 1] - .005 and low[slab, 2] <= high[back, 2] + .02  # 천장 판이 뒤 벽까지 이어진다
    tops = solid.bounds(rows_of(show, "dad", more["hits"][0]))[1][:, 1].max()
    assert tops < low[slab, 1]  # 디딤대에 올라서도 머리가 천장을 뚫지 않는다
    for t in more["hits"][:4]:
        view = camera.view(t)
        root, p = show.pose("dad", t)
        head = solid.put(root, solid.put(show.roles["dad"].body.frames(p)[2], (.1, .1, 0)) * show.roles["dad"].body.size)
        spots, deep = view.spot(np.array([more["spot"], head]))
        assert (deep > 0).all() and (spots > .02).all() and (spots[:, 0] < .98).all() and (spots[:, 1] < .5).all(), (t, spots)  # 자막 띠(50~65%)보다 위
        assert view.eye[1] < low[slab, 1] and slab not in {i for a, b, axis, side, at in show.stage.cut if view.eye[axis] * side > at - .08 for i in range(a, b)}
        assert face(show, "dad", t, view.eye) > .4
        assert camera._share(view, rows_of(show, "dad", t))[0] > .28, camera._share(view, rows_of(show, "dad", t))  # 2번 장면에서는 15%였다
    assert not camera.warnings


def test_the_number_of_hits_is_what_was_written_or_fits_the_time():
    assert len(hits(play(**striking(times=3)))["hits"]) == 3
    many = hits(play(**striking(end=.95)))["hits"]
    assert len(many) > 5 and many[-1] < .95 * SECONDS and min(np.diff(many)) >= .3
    show = play(**striking(times=12, start=.5))
    assert any("시간이 모자라" in w for w in show.warnings)


def test_a_short_arm_gets_a_stool_and_a_long_tool_does_not():
    low, high = play(**striking("broom")), play(**striking("back_scratcher"))
    assert low.stage.limit[3] < 2 and not low._stools and hits(low)["lift"] == 0
    assert high._stools and abs(high.pose("dad", 2)[0][1, 3] - high._stools[0][3]) < 1e-6
    walked = play(**striking("spatula", acts=[{"who": "dad", "do": "walk", "to": "right", "start": 0, "end": .3}], start=.32))  # 걸어온 뒤에는 디딤대 곁에서 올라선다
    x, z, *_ = walked._stools[0]
    path = np.array([walked.root(walked.roles["dad"], t)[:4] for t in times(0, SECONDS)])
    assert all(math.hypot(px - x, pz - z) > .2 or y > .02 for px, pz, _, y in path)


@pytest.mark.parametrize("kind", scene.CEILED)
def test_only_a_struck_ceiling_is_painted_brighter_than_the_walls(kind):
    """벽과 같은 색이면 벽 위쪽을 치는 것으로 보인다(#204 검토). 벽·바닥을 치는 장면과 옛 장면의 천장은 그대로다."""
    def ceiling(to):
        stage = play(**striking(to=to, kind=kind)).stage
        rows = stage.kit.array()
        slab = max((i for a, b, axis, _, _ in stage.cut if axis == 1 for i in range(a, b)), key=lambda i: rows[i, 3] * rows[i, 11])
        walls = [row for a, b, axis, _, _ in stage.cut if axis == 0 for row in rows[a:b] if row[7] > .8]
        return rows[slab, 16:19], walls
    ink, walls = ceiling("ceiling")
    assert walls and all((ink > wall[16:19] * 1.5).all() for wall in walls)
    assert not np.allclose(ceiling("wall")[0], ink) and np.allclose(ceiling("wall")[0], ceiling("floor")[0])


def test_dust_from_the_bright_ceiling_is_dark_and_other_dust_stays_light():
    def dust(to):
        show = play(**striking(to=to))
        rows = show.kit(show._hits[0][0] + .2, static=False).array()
        return rows[rows[:, 19] == solid.VAPOR][:, 16:19]
    dark, light = dust("ceiling"), dust("floor")
    assert len(dark) and len(light) and dark.max() < light.min() * .4


def test_dust_falls_and_the_lamp_sways_only_after_a_hit():
    show = play(**striking(times=2, start=.3))
    first, second = hits(show)["hits"]

    def around(t):
        kit = show.kit(t, static=False)
        return kit.array()[np.array(kit.owners) == "set"]
    still, dusty = around(first - .3), around(first + .15)
    assert len(dusty) > len(still) + 6 and not (still[:, 19] == solid.VAPOR).any()
    lamp = [around(t)[around(t)[:, 19] == solid.GLOW][0, 12:15] for t in (first - .3, first + .2, second + 2.6)]
    assert .01 < np.linalg.norm(lamp[1] - lamp[0]) < .1 and np.linalg.norm(lamp[2] - lamp[0]) < .01


@pytest.mark.parametrize("act", [{"do": "strike", "to": "roof"}, {"do": "knock", "to": "ceiling"}, {"do": "knock_on ceiling"}, {"do": "hit_ceiling"}, {"do": "hit", "to": "the ceiling"}, {"do": "bang on the ceiling"}, {"do": "poke", "to": {"on": "ceiling"}}, {"do": "tap", "target": "ceiling"}])
def test_easy_slips_of_the_name_mean_strike(act):
    clean, problems, _ = scene.check(spec([{"id": "it", "kind": "broomstick"}], acts=[{"who": "dad", "what": "it", **act}]))
    if "target" in act:  # 모르는 칸은 to를 적으라고 알려 준다
        assert any("to가 있어야" in p and "ceiling" in p for p in problems)
        return
    assert not problems and (clean["acts"][0]["do"], clean["acts"][0]["to"], clean["things"][0]["kind"]) == ("strike", "ceiling", "broom")
    assert scene.normalize(clean) == clean


def test_what_cannot_be_struck_is_answered_with_the_way_to_write_it():
    def wrong(**more):
        return " / ".join(scene.check(spec(**more))[1])
    assert "strike" in wrong(things=[TABLE], acts=[{"who": "dad", "do": "knock", "to": "table"}])
    assert "knock" in wrong(**striking(to="door", things=[{"id": "door", "kind": "door"}]))
    assert "천장이 없어요" in wrong(**striking(kind="yard")) and not wrong(**striking(to="floor", kind="yard"))
    with pytest.raises(scene.SceneError, match="짧아서.*broom"):
        play(**striking("cup"))


SLAB = {"id": "slab", "kind": "build", "at": "center", "parts": [{"shape": "box", "size": [2.4, .1, 1.6], "at": [0, 2.0, 0], "color": "white"}]}


@pytest.mark.parametrize("things,acts", [
    ([SLAB, {"id": "it", "kind": "back_scratcher"}], [{"who": "dad", "do": "grab", "what": "it"}, {"who": "dad", "do": "reach", "to": "slab", "start": .3}]),
    ([{**SLAB, "id": "ceiling_1"}], [{"who": "dad", "do": "look", "to": "ceiling_1"}])])
def test_a_ceiling_faked_with_a_slab_is_answered_with_strike(things, acts):
    _, problems, notes = scene.check(spec(things, acts=acts))
    assert not problems and any("흉내" in n and "strike" in n and "ceiling" in n for n in notes)
    shelf = {**SLAB, "id": "bed", "parts": [{"shape": "box", "size": [2.4, .1, 1.6], "at": [0, .4, 0]}]}
    assert not any("흉내" in n for n in scene.check(spec([shelf, things[-1]] if len(things) > 1 else [shelf], acts=acts[:1] if len(things) > 1 else ()))[2])


def test_only_scenes_that_strike_get_the_new_engine_number():
    assert scene.engine(scene.normalize(spec(**striking()))) == "5" and scene.BLOCKS == "6"
    assert scene.engine(scene.normalize(spec(**striking(), version=1))) == "5"
    assert scene.engine(scene.normalize(spec([TABLE]))) == "4" and scene.engine(None) == "4"


def kept_scenes():
    out = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (SAMPLES / "blocks").glob("*.json")}
    for name in ("sets", "places", "foods", "faces", "deeds"):
        out.update({f"{name}/{r['name']}": r for r in json.loads((SAMPLES / "blocks" / "sets" / f"{name}.json").read_text(encoding="utf-8"))})
    return {**out, "example": {"scene": scene.EXAMPLE, "seconds": 5}}


def test_descriptions_written_before_keep_their_hash():
    """baselines/blocks_kept.json은 천장 치기를 넣기 앞의 코드로 만든 것이다(1판과 2판)."""
    rows = kept_scenes()
    assert len(KEPT) == 90
    for key, was in KEPT.items():
        name, version = key.rsplit("@", 1)
        assert scene.scene_hash(scene.normalize({**rows[name]["scene"], "version": int(version)})) == was["hash"], key


@pytest.mark.parametrize("key", [k for k, v in KEPT.items() if "mid" in v])
def test_descriptions_written_before_keep_their_picture(key):
    """그림은 조각들과 카메라로 정해진다: 가운데 때의 조각 수·자리·크기와 카메라가 그대로인가."""
    name, version = key.rsplit("@", 1)
    row = kept_scenes()[name]
    _, show, camera = draw.prepare({**row["scene"], "version": int(version)}, row["seconds"])
    t = row["seconds"] / 2
    a, view = show.kit(t).array(), camera.view(t)
    now = [len(a), *a[:, 12:15].mean(0), *a[:, [3, 7, 11]].mean(0), *view.eye, *view.ahead, len(camera.front(t))]
    assert np.allclose(now, KEPT[key]["mid"], atol=2e-3), (now, KEPT[key]["mid"])


def test_the_strike_samples_are_clean_and_leave_the_camera_to_the_engine():
    rows = json.loads((SAMPLES / "blocks" / "sets" / "strike.json").read_text(encoding="utf-8"))
    assert {a["to"] for r in rows for a in r["scene"]["acts"] if a["do"] == "strike"} == {"ceiling", "wall", "floor"}
    for row in rows:
        clean, problems, notes = scene.check(row["scene"])
        _, show, camera = draw.prepare(row["scene"], row["seconds"])
        assert "camera" not in row["scene"] and not problems and not notes and not show.warnings and not camera.warnings, row["name"]
