"""달 토끼 편에 필요한 것(이슈 #210): 토끼, 달 위, 큰 달, 떡방아(pound), 사다리(climb·steady), 초인종. 닿는 자리는 거리로 잰다. 그래픽 없이 돈다."""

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

from motion.blocks import actors, chores, draw, moon, scene, solid, wares  # noqa: E402

SAMPLES = {r["name"]: r for r in json.loads((SCRIPTS / "motion" / "samples" / "blocks" / "sets" / "moon.json").read_text(encoding="utf-8"))}
SECONDS = 5
MORTAR, PESTLE = {"id": "mortar", "kind": "mortar", "at": "center"}, {"id": "pestle", "kind": "pestle"}
LADDER = {"id": "ladder", "kind": "ladder", "at": "center"}
DOOR, BELL = {"id": "door", "kind": "door", "at": "center"}, {"id": "bell", "kind": "doorbell", "at": {"by": "door"}}
POUND = {"who": "bunny", "do": "pound", "what": "pestle", "to": "mortar", "start": 0}
KINDS = ["rabbit", "adult", "child"]


def spec(things=(), cast=(("bunny", "left", "rabbit"),), acts=(), kind="moon", camera=(), **place):
    people = [{"id": c[0], "at": c[1], "kind": c[2]} if isinstance(c, tuple) else c for c in cast]
    return {"version": 2, "set": {"kind": kind, **place}, "things": list(things), "cast": people, "acts": list(acts), "camera": list(camera)}


def play(**more):
    _, show, camera = draw.prepare(spec(**more), SECONDS)
    return show, camera


def sample(name):
    row = SAMPLES[name]
    _, show, camera = draw.prepare(row["scene"], row["seconds"])
    return show, camera, row["seconds"]


def times(a=0.0, b=SECONDS, fps=20):
    return np.arange(a, b + 1e-9, 1 / fps)


def screen(view, at):
    """화면 자리(0~1, 왼쪽 위가 0, 0)."""
    return view.spot(np.array([at]))[0][0]


def limb(show, who, what, i, t):
    """손이나 발의 자리(세계 좌표)."""
    root, p = show.pose(who, t)
    return solid.put(root, np.asarray(p[what][i], float) * show.roles[who].body.size)


def overlay(show, who, do):
    return next(more for name, _, _, more in show.roles[who].overlays if name == do)


def seen(show, camera, who, t):
    """(정수리, 발)의 화면 높이(0 위, 1 아래). 귀는 뺀다."""
    root, p = show.pose(who, t)
    view, tall = camera.view(t), show.roles[who].body.HEIGHT * show.roles[who].body.size
    return [float(screen(view, at)[1]) for at in (root[:3, 3] + (0, tall, 0), root[:3, 3])]


# ---------------------------------------------------------------- 떡방아
FOOT = [(r * math.cos(a), y, r * math.sin(a)) for y, r in ((0, .0), (0, .03), (0, .048), (.03, .052), (.1, .055)) for a in np.arange(0, 2 * math.pi, math.pi / 8)]  # 공이 아랫머리의 겉


def in_mortar(show, t):
    """공이 아랫머리 겉의 점들을 절구의 좌표(크기 1)로."""
    back = np.linalg.inv(show.item("mortar", t))
    size, mine = show.items["mortar"].spec["size"], show.items["pestle"].spec["size"]
    return np.array([solid.put(back, solid.put(show.item("pestle", t), np.array(at) * mine)) for at in FOOT]) / size


def dough_gap(points, press):
    """점들이 반죽(위가 둥근 덩이)의 겉에서 떨어진 거리의 가장 작은 값. 파고들면 음수."""
    low, flat = wares.LUMP
    half = wares.DOUGH - wares.SQUASH * press - low
    return min((math.sqrt((x / flat) ** 2 + ((y - low) / half) ** 2 + (z / flat) ** 2) - 1) * half for x, y, z in points)


@pytest.mark.parametrize("who, size", [("rabbit", 1), ("adult", 1), ("child", 1), ("rabbit", 1.2)])
def test_the_pestle_lands_on_the_dough_and_never_goes_through_the_mortar(who, size):
    show, _ = play(things=[{**MORTAR, "size": size}, PESTLE], cast=[("bunny", "left", who)], acts=[POUND])
    hits = overlay(show, "bunny", "pound")["hits"]
    assert len(hits) >= 5 and hits[0] <= 1  # 첫 1초 안에 친다
    for hit in hits:
        for t in (hit, hit + .06, hit + .11):  # 닿은 때부터 눌러 두는 동안
            assert abs(dough_gap(in_mortar(show, t), show._press_of("mortar", t))) < .012, t
    lifted = []
    for t in times(.05, SECONDS - .05):
        points = in_mortar(show, t)
        assert dough_gap(points, show._press_of("mortar", t)) > -.012, t  # 반죽을 뚫지 않는다
        for x, y, z in points:
            if y < .41:  # 절구 안: 벽(두께 .045)에 닿지 않는다
                assert math.hypot(x, z) < .125 + (.225 - .125) * (y - .08) / .33 - .045 + .004, t
        lifted.append(min(y for _, y, _ in points))
    assert max(lifted) > .5  # 칠 때마다 절구 위로 들어 올린다


@pytest.mark.parametrize("cast", [[("bunny", "left", k)] for k in KINDS] + [[("bunny", "left", "rabbit"), ("me", "right", "adult")]])
def test_both_hands_stay_on_the_pestle_and_the_face_stays_clear(cast):
    acts = [{**POUND, "who": c[0], "what": f"p{n}"} for n, c in enumerate(cast)]
    show, _ = play(things=[MORTAR, *({**PESTLE, "id": a["what"]} for a in acts)], cast=cast, acts=acts)
    for act, t in itertools.product(acts, times(.05, 4.5, 10)):
        m, body = show.item(act["what"], t), show.roles[act["who"]].body
        root, p = show.pose(act["who"], t)

        def off(at):
            way = at - m[:3, 3]
            return float(np.linalg.norm(way - m[:3, 1] * (way @ m[:3, 1]))), float(way @ m[:3, 1])
        for i in (0, 1):
            far, along = off(limb(show, act["who"], "hands", i, t))
            assert far < .01 and 0 < along < wares.PESTLE, (act["who"], t, far, along)
        k = body.HEADS[body.spec["kind"]]
        assert off(solid.put(root, solid.put(body.frames(p)[2], (.012 * k, .168 * k, 0)) * body.size))[0] > .14 * k * body.size, (act["who"], t)
    if len(cast) == 2:  # 번갈아 친다
        a, b = (overlay(show, act["who"], "pound")["hits"] for act in acts)
        assert min(abs(x - y) for x in a for y in b) > .25


def test_the_dough_gives_way_under_the_pestle_and_comes_back():
    show, _ = play(things=[MORTAR, PESTLE], acts=[POUND])
    hit = overlay(show, "bunny", "pound")["hits"][2]
    before, down, after = (show._dough("mortar", t)[1] for t in (hit - .02, hit + .1, hit + .6))
    assert before - down > .04 and after - down > .04

    def top(t):  # 그려진 조각에서도 낮아진다
        kit = show.kit(t)
        rows = kit.array()[np.array(kit.owners) == "mortar"]
        return solid.bounds(rows[(rows[:, 15].astype(int) % 8 == solid.BALL)])[1][:, 1].max()
    assert top(hit - .02) - top(hit + .1) > .02


# ---------------------------------------------------------------- 사다리
def on_rungs(show, who, t):
    """가로대에 닿은 손발의 수. 닿았다: 가로대의 가운데에서 손은 .03, 발바닥은 .03 안."""
    m, size, count = np.linalg.inv(show.item("ladder", t)), show.roles[who].body.size, 0
    for what, i in itertools.product(("feet", "hands"), (0, 1)):
        x, y, z = solid.put(m, limb(show, who, what, i, t))
        x -= chores.SOLE * size if what == "feet" else 0  # 발은 발볼로 딛는다
        n = round(y / wares.RUNG)
        assert abs(z) < wares.RAIL, (who, what, t)  # 기둥 사이
        count += n >= 1 and math.hypot(x, y - n * wares.RUNG) < .03
    return count


@pytest.mark.parametrize("cast", [[("a", "left", "adult")], [("a", "left", "rabbit")], [("a", "left", "child")], [("a", "left", "adult"), ("b", "right", "rabbit"), ("c", "center", "adult")]])
@pytest.mark.parametrize("start", [0, .3])
def test_climbers_hold_the_rungs_and_go_up_in_a_line(cast, start):
    show, _ = play(things=[LADDER], cast=cast, kind="rooftop", acts=[{"who": c[0], "do": "climb", "to": "ladder", "start": start} for c in cast])
    inside = np.linalg.inv(show.item("ladder", 0))
    for name, *_ in cast:
        begin, _, mount, _ = show.roles[name].climb
        on, body = times(begin + mount + .05, SECONDS - .05), show.roles[name].body
        if not len(on):
            continue  # 뒤에 선 사람은 아직 차례가 아니다
        held = [on_rungs(show, name, t) for t in on]
        assert min(held) >= 2 and max(held) == 4, (name, held)
        high = [show.climbed(show.roles[name], t) for t in on]
        assert (np.diff(high) > 0).all()
        for t in on:  # 몸통이 사다리를 지나지 않고 한가운데에 있다
            root, p = show.pose(name, t)
            chest = solid.put(inside, solid.put(root, solid.put(body.frames(p)[0], (0, .2, 0)) * body.size))
            assert chest[0] > .1 * body.size and abs(chest[2]) < .03, (name, t, chest)
    for t in times(0, SECONDS - .05, 5):  # 위아래 사람이 겹치지 않는다
        up = [(show.climbed(show.roles[c[0]], t), show.roles[c[0]].body.size) for c in cast]
        for (above, _), (below, size) in zip(up, up[1:]):
            if above is not None and below is not None:
                assert above - below > 1.4 * size, t


def test_a_climber_seen_from_the_side_moves_within_the_first_second():
    show, camera, seconds = sample("6_ladder")
    assert limb(show, "me", "feet", 0, 1)[1] + limb(show, "me", "feet", 1, 1)[1] > limb(show, "me", "feet", 0, 0)[1] + limb(show, "me", "feet", 1, 0)[1] + .2
    for t in times(.3, seconds - .1, 4):
        tops = [screen(camera.view(t), solid.put(show.item("ladder", t), (0, y, 0)))[1] for y in (wares.LADDER, 0)]
        assert tops[0] < 0  # 사다리는 화면 위로 끝없이 이어진다


def test_hands_steady_the_rails():
    show, _, seconds = sample("6_ladder")
    inside = np.linalg.inv(show.item("ladder", 0))
    for t, i in itertools.product(times(0, seconds, 5), (0, 1)):
        x, _, z = solid.put(inside, limb(show, "granny", "hands", i, t))
        assert abs(x) < .05 and abs(abs(z) - wares.RAIL) < .04, (t, i, x, z)


# ---------------------------------------------------------------- 초인종
def ringing(kind, who, **more):
    return play(things=[DOOR, BELL], cast=[("a", "right", who), ("b", "left", "rabbit" if who == "adult" else "adult")], kind=kind, acts=[{"who": "a", "do": "knock", "to": "bell", "answer": "b", "start": 0, "end": .5}], **more)


@pytest.mark.parametrize("who", KINDS)
@pytest.mark.parametrize("kind", ["moon", "hallway", "rooftop"])
def test_a_fingertip_presses_the_button_and_the_door_is_answered(kind, who):
    show, camera = ringing(kind, who)
    more, body = overlay(show, "a", "press"), show.roles["a"].body
    assert not show.warnings and not camera.warnings and more["hits"]
    side = -1 if more["hand"] == 0 else 1
    for hit, late in itertools.product(more["hits"], (.02, .1, .18)):
        t = hit + late
        root, p = show.pose("a", t)
        hand = np.asarray(p["hands"][more["hand"]], float)
        way = hand - body.elbow(body.frames(p)[0], hand, side)
        tip = solid.put(root, (hand + way / np.linalg.norm(way) * actors.FINGER) * body.size)
        assert np.linalg.norm(tip - show._button("bell", t)) < .02, t
        assert p["point"] == (more["hand"], pytest.approx(1, abs=.02))
    assert show._press_of("bell", more["hits"][0] + .1) == 1 and show._press_of("bell", more["hits"][0] - .1) == 0
    out = show.pose("b", SECONDS - .1)[0][:3, 3]
    assert show.roles["b"].hid and out[2] > show.item("door", 0)[2, 3] - .1  # 문을 열고 나온다
    assert show.item("door", 0)[1, 3] == pytest.approx(0, abs=.01)


def test_the_one_who_comes_out_can_already_hold_the_pestle():
    show, _, seconds = sample("8_rabbit")
    assert all(show._holder("pestle", t) == "bunny" for t in (show.roles["bunny"].hid + .2, seconds - .1))


def test_the_rabbit_and_the_neighbour_face_the_camera_at_the_door():
    """15번: 문 앞에 서서 이야기하는 둘의 얼굴이 뒤통수가 아니게 보인다."""
    show, camera, seconds = sample("15_snoring")
    assert show.roles["me"].spec["outfit"] == "pajamas"
    for who, t in itertools.product(("bunny", "me"), (.75 * seconds, .9 * seconds)):
        root, p = show.pose(who, t)
        to = camera.view(t).eye - root[:3, 3]
        assert root[:3, :3] @ show.roles[who].body.frames(p)[2][:3, 0] @ to / np.linalg.norm(to) > -.35, (who, t)
        top, foot = seen(show, camera, who, t)
        assert foot - top > 1 / 3 and top > 0


# ---------------------------------------------------------------- 토끼
def test_a_rabbit_may_do_everything_a_person_does():
    def allowed(kind):
        out = set()
        for do, (_, _, need, other, *_) in scene.ACTS.items():
            act = {"who": "x", "do": do, **({"what": "it"} if "what" in need else {}), **({"to": "right"} if "to" in need else {})}
            _, problems, _ = scene.check(spec([{"id": "it", "kind": "cup"}], [("x", "left", kind)], [act]))
            out |= {do} if not any("할 수" in p or "못" in p for p in problems) else set()
        return out
    assert allowed("rabbit") == allowed("adult")


@pytest.mark.parametrize("act, things", [
    ({"do": "strike", "what": "it", "to": "floor"}, [{"id": "it", "kind": "broom"}]), ({"do": "grab", "what": "it"}, [{"id": "it", "kind": "cup", "at": {"by": "bunny"}}]),
    ({"do": "walk", "to": "right"}, []), ({"do": "wave"}, []), ({"do": "surprise"}, []), ({"do": "sit"}, []), ({"do": "joy"}, []), ({"do": "reach", "to": "me"}, [])])
def test_a_rabbit_moves_like_a_person(act, things):
    show, camera = play(things=things, cast=[("bunny", "left", "rabbit"), ("me", "right", "adult")], acts=[{"who": "bunny", "start": .1, **act}])
    assert not show.warnings
    still, _ = play(things=things, cast=[("bunny", "left", "rabbit"), ("me", "right", "adult")])
    assert max(np.abs(show.pose("bunny", t)[1]["hands"] - still.pose("bunny", t)[1]["hands"]).max() + np.abs(show.pose("bunny", t)[0] - still.pose("bunny", t)[0]).max() for t in times(.2, 4.5, 5)) > .1


def test_the_rabbits_mouth_moves_only_while_it_talks():
    show, _ = play(acts=[{"who": "bunny", "do": "talk", "start": .4, "end": .8}])
    jaw = [show.pose("bunny", t)[1]["jaw"] for t in times(2.1, 3.9)]
    assert max(jaw) - min(jaw) > .3 and max(show.pose("bunny", t)[1]["jaw"] for t in times(0, 1.8)) < .05

    def mouth(t):
        kit = show.kit(t)
        return kit.array()[np.array(kit.owners) == "bunny"]
    wide = 2.1 + int(np.argmax(jaw)) / 20
    assert mouth(wide).shape != mouth(.5).shape or np.abs(mouth(wide) - mouth(.5)).max() > .005  # 그림의 조각도 달라진다


def test_long_ears_stay_in_the_picture_beside_an_adult():
    for name in ("8_rabbit", "9_pounding", "11_broom", "12_mats", "15_snoring"):
        show, camera, seconds = sample(name)
        for t in times(.7 * seconds, seconds - .1, 4):
            kit = show.kit(t)
            low, high = solid.bounds(kit.array()[np.array(kit.owners) == "bunny"])
            low, high = low.min(0), high.max(0)
            x, y = screen(camera.view(t), ((low[0] + high[0]) / 2, high[1], (low[2] + high[2]) / 2))
            assert .02 < y < .5 and 0 < x < 1, (name, t, x, y)


@pytest.mark.parametrize("word", ["bunny", "hare", "Rabbit"])
def test_other_words_for_a_rabbit(word):
    clean, problems, _ = scene.check(spec(cast=[{"id": "b", "kind": word, "color": "white", "ears": "bent", "apron": "sky", "headband": "red"}]))
    assert not problems and clean["cast"][0]["kind"] == "rabbit"


# ---------------------------------------------------------------- 달
@pytest.mark.parametrize("name", ["5_rooftop", "6_ladder"])
def test_the_big_moon_and_the_people_share_the_picture(name):
    show, camera, seconds = sample(name)
    (x, y, z), r = moon.SKY
    for t in times(.2, seconds - .1, 4):
        view = camera.view(t)
        spots = np.array([screen(view, (x + r * dx, y + r * dy, z))[:2] for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1))])
        assert (spots > -.02).all() and (spots < 1.02).all() and spots[0, 1] < .45, t  # 자막 위
        if name == "5_rooftop":
            for who in show.roles:
                top, foot = seen(show, camera, who, t)
                assert foot - top > 1 / 3 and top > 0, (who, t)


def test_the_moon_sits_on_the_villa_like_a_sixth_floor():
    """10번: 달의 밑이 옥상에 닿고, 사다리가 옥상에서 달 위까지 끊기지 않는다."""
    show, camera, seconds = sample("10_sixth_floor")
    assert moon.TOP + moon.SEAT * .93 - moon.SEAT < moon.TOP < moon.TOP + .1  # 가운데 높이에서 반지름을 빼면 옥상보다 조금 아래(눌려 앉음)
    view, spots = camera.view(seconds / 2), moon.bounds("roof", True)
    seen_ = np.array([screen(view, p)[:2] for p in spots])
    assert (seen_ > 0).all() and (seen_ < 1).all()  # 달과 빌라가 다 보인다
    rows = show.kit(0).array()
    wood = rows[np.abs(rows[:, 16:19] - solid.rgb("#6b3f22")).max(1) < .02]
    low, high = solid.bounds(wood)
    low, high = low.min(0), high.max(0)
    assert low[1] < moon.TOP + .1 and high[1] > moon.TOP + 1.7 * moon.SEAT  # 옥상 바닥부터 달 꼭대기 가까이


def test_things_are_handed_over_and_laid_down_on_the_moon():
    show, _, seconds = sample("11_broom")
    assert [show._holder("broom", t) for t in (.3 * seconds, .85 * seconds)] == ["man", "bunny"]
    show, _, seconds = sample("12_mats")
    for i, who in enumerate(("me", "bunny", "man"), 1):  # 손에 들고 있다가 땅에 깐다
        assert show._holder(f"mat{i}", .05) == who and show.item(f"mat{i}", .05)[1, 3] > .3 and show.item(f"mat{i}", seconds)[1, 3] < .03


# ---------------------------------------------------------------- 견본과 번호
def test_the_samples_are_clean():
    assert {n.split("_")[0] for n in SAMPLES} == {"5", "6", "7", "8", "9", "10", "11", "12", "15"}
    for name, row in SAMPLES.items():
        _, problems, notes = scene.check(row["scene"])
        show, camera, _ = sample(name)
        assert not problems and not notes and not show.warnings and not camera.warnings, name


@pytest.mark.parametrize("name", [n for n in SAMPLES if n not in ("6_ladder", "10_sixth_floor")])
def test_people_are_big_and_faces_are_above_the_subtitles(name):
    """10번을 멀리서 본 것만 예외(빌라와 달을 다 담는 현장 전체 컷)."""
    show, camera, seconds = sample(name)
    for who in show.roles:
        if show.roles[who].hid and name == "7_doorbell":
            continue
        t = .85 * seconds
        top, foot = seen(show, camera, who, t)
        assert foot - top > (.3 if name == "10_seen_from_below" else 1 / 3) and top + .25 * (foot - top) < .5, (who, top, foot)


def test_only_scenes_with_the_new_things_ask_for_the_new_engine():
    def number(**more):
        return scene.engine(scene.normalize(spec(**more)))
    man = [("man", "left", "adult")]
    assert number(cast=man, kind="room") == "4" and scene.BLOCKS == "6"
    assert number(kind="room") == number(cast=man) == number(cast=man, kind="rooftop", moon="big") == "6"
    for thing in ("ladder", "mortar", "pestle", "rice_cake"):
        assert number(cast=man, kind="rooftop", things=[{"id": "x", "kind": thing}]) == "6", thing
    assert number(cast=man, kind="hallway", things=[DOOR, BELL]) == "6"


def test_an_old_scene_without_a_moon_does_not_change():
    plain, asked = (scene.normalize(spec(cast=[("man", "left", "adult")], kind="rooftop", **more)) for more in ({}, {"moon": "none"}))
    assert plain == asked and "moon" not in plain["set"]


@pytest.mark.parametrize("act, words", [({"do": "pound", "what": "pestle", "to": "table"}, ("mortar",)), ({"do": "climb", "to": "table"}, ("ladder",))])
def test_a_wrong_partner_is_answered_in_words(act, words):
    _, problems, notes = scene.check(spec([{"id": "table", "kind": "table"}, PESTLE], acts=[{"who": "bunny", **act}]))
    assert problems and all(any(w in p for p in problems) for w in words), (problems, notes)
