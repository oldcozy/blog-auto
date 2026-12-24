"""숏폼 그림 느낌·사람 규칙·속이 드러나는 두 번째 그림(이슈 #140).

- 느낌: 대본이 추천하고 사용자가 바꾼다. 예전 편은 photo. 그린 뒤 바꾸면 다시 그려야 바뀐다. 한 편 안에서 섞지 않는다.
- 뒤 그림: 앞 그림을 다 그린 뒤 Codex에 앞 그림을 넣어 만든다. 자리가 어긋나면 맞추거나 한 번 더, 그래도 안 되면 없이 간다.
  앞 그림을 바꾸거나 빼면 뒤 그림(줄·파일)도 버린다. 한 편에 최대 3개.

바깥 AI는 부르지 않는다(AI_PROVIDER=fake, 그림은 가짜 codex 실행 파일).
"""

import io
import json
import shlex
import shutil
import stat
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import delete

from app import models, worker
from app.ai import shortform as writer
from app.ai import shortform_picture as picture
from app.ai.base import AIError, AIQuotaError
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import after, assets, jobs, look, providers, review, states

HUMAN_OR_END = set(states.HUMAN) | {models.SF_APPROVED, models.SF_CANCELLED}
REVEAL = "The front panel is cut away; a pump and one pipe with amber fuel are visible."
GEN = models.SF_ASSET_GEN_IMAGE


# ---------- 시험 그림 ----------

def _front() -> Image.Image:
    rng = np.random.default_rng(1)
    image = Image.new("RGB", (1080, 1920), (120, 140, 170))
    draw = ImageDraw.Draw(image)
    for _ in range(60):
        x, y, size = int(rng.integers(0, 1080)), int(rng.integers(0, 1920)), int(rng.integers(20, 160))
        draw.rectangle((x, y, x + size, y + size // 2), fill=tuple(int(v) for v in rng.integers(40, 230, 3)))
    draw.rounded_rectangle((300, 600, 780, 1400), 40, fill=(180, 40, 40), outline=(60, 10, 10), width=8)
    draw.rectangle((360, 680, 720, 800), fill=(230, 230, 230))
    return image


def _opened(front: Image.Image) -> Image.Image:
    image = front.copy()
    draw = ImageDraw.Draw(image)
    draw.rectangle((360, 850, 720, 1350), fill=(50, 50, 60))
    draw.rectangle((520, 850, 570, 1350), fill=(250, 170, 30))
    return image


def _moved(image: Image.Image, dx: int, dy: int, scale: float = 1.0) -> Image.Image:
    size = (round(1080 * scale), round(1920 * scale))
    out = Image.new("RGB", (1080, 1920), (120, 140, 170))
    out.paste(image.resize(size), (dx + (1080 - size[0]) // 2, dy + (1920 - size[1]) // 2))
    return out


def _png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


# ---------- 자리 확인 ----------

@pytest.fixture(scope="module")
def front_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("front") / "front.png"
    _front().save(path)
    return path


def _difference(data: bytes, wanted: Image.Image) -> float:
    with Image.open(io.BytesIO(data)) as image:
        got = np.asarray(image.convert("RGB")).astype(int)
    return float(np.abs(got - np.asarray(wanted).astype(int))[150:-150, 150:-150].mean())


def test_fit_accepts_the_same_framing(front_file):
    result = after.fit(front_file, _png(_opened(_front()).resize((1024, 1820))))
    assert result.ok and result.size == (1080, 1920)
    assert _difference(result.data, _opened(_front())) < 3


@pytest.mark.parametrize("dx, dy, scale", [(18, -25, 1.0), (0, 0, 1.04), (-10, 12, 0.96)])
def test_fit_moves_a_slightly_shifted_picture_back(front_file, dx, dy, scale):
    shifted = _moved(_opened(_front()), dx, dy, scale)
    result = after.fit(front_file, _png(shifted))
    assert result.ok, result
    assert _difference(result.data, _opened(_front())) < _difference(_png(shifted), _opened(_front())) / 3


@pytest.mark.parametrize("make, reason", [
    (lambda f: _moved(_opened(f), 90, 0), after.NOT_ALIGNED),
    (lambda f: _moved(_opened(f), 0, 0, 1.15), after.NOT_ALIGNED),
    (lambda f: _opened(f).rotate(3), after.NOT_ALIGNED),
    (lambda f: f, after.NO_CHANGE),
    (lambda f: Image.new("RGB", f.size, (250, 250, 250)), after.ALL_CHANGED),
], ids=["shift", "zoom", "rotate", "same", "other"])
def test_fit_rejects_pictures_that_cannot_be_aligned(front_file, make, reason):
    result = after.fit(front_file, _png(make(_front())))
    assert not result.ok and result.data == b""
    assert result.reason in (reason, after.NOT_ALIGNED)


def _tank(opened: bool = False) -> Image.Image:
    """매끈한 물체 하나와 빈 배경(3D 그림 느낌에서 흔하다): 윤곽선 말고는 잴 것이 없다."""
    image = Image.new("RGB", (1080, 1920), (226, 230, 234))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((280, 500, 800, 1500), 90, fill=(205, 212, 218))
    if opened:
        draw.rounded_rectangle((350, 800, 730, 1420), 30, fill=(70, 74, 80))
    return image


def _slide(image: Image.Image, dx: int) -> Image.Image:
    out = Image.new("RGB", image.size, image.getpixel((0, 0)))
    out.paste(image, (dx, 0))
    return out


@pytest.mark.parametrize("dx, ok", [(4, True), (20, True), (80, False), (120, False)])
def test_fit_measures_a_plain_object_by_its_outline(tmp_path, dx, ok):
    path = tmp_path / "tank.png"
    _tank().save(path)
    result = after.fit(path, _png(_slide(_tank(True), dx)))
    assert result.ok is ok and abs(result.measured["dx"] - dx) <= 1
    if ok:
        assert _difference(result.data, _tank(True)) < 0.5


def test_fit_accepts_a_cut_that_reaches_the_frame_and_rejects_a_blank_front(tmp_path, front_file):
    road = _front()
    draw = ImageDraw.Draw(road)
    draw.rectangle((0, 1100, 1080, 1920), fill=(120, 90, 60))
    draw.rectangle((0, 1300, 1080, 1350), fill=(40, 40, 40))
    assert after.fit(front_file, _png(road)).ok  # 도로 단면: 화면 아래쪽이 통째로 바뀐다
    blank = tmp_path / "blank.png"
    Image.new("RGB", (1080, 1920), "white").save(blank)
    assert after.fit(blank, _png(_tank(True))).reason == after.NOT_ALIGNED  # 잴 윤곽선이 없으면 쓰지 않는다


def test_fit_rejects_a_changed_background_and_broken_files(front_file):
    image = _opened(_front())
    ImageDraw.Draw(image).ellipse((40, 1500, 260, 1800), fill=(20, 200, 60))
    ImageDraw.Draw(image).ellipse((850, 100, 1050, 400), fill=(20, 20, 200))
    assert after.fit(front_file, _png(image)).reason == after.NOT_ALIGNED
    assert not after.fit(front_file, b"not a picture").ok


# ---------- 대본: 추천·속 그림 고르기·지시문 ----------

def _scene(index: int, **visual) -> dict:
    return {"text": f"장면 {index} 이야기예요.", "claim_ids": ["c1"],
            "visual": {"kind": "gen_image", "shot": ("macro", "wide", "process", "aerial")[index % 4],
                       "setting": f"place {index}", "action": f"thing {index}", **visual}}


def _fit(scenes: list[dict], **data) -> writer.Script:
    return writer.fit_scenes({"visual_style": "Real photo.", "scenes": scenes, **data}, {"c1"}, 16, image_on=True)


def _reveals(scenes) -> list[int]:
    return [i for i, scene in enumerate(scenes, start=1) if scene["visual"].get("reveal")]


def test_script_recommends_a_look_with_a_reason():
    script = _fit([_scene(i) for i in range(4)], picture_look="render3d", picture_look_why="주유기 속을 보여 줘서")
    assert script.look == {"suggested": "render3d", "why": "주유기 속을 보여 줘서"}
    # 추천이 빠졌으면 속을 보여 주는 장면 수로
    assert _fit([_scene(i) for i in range(4)]).look["suggested"] == "photo"
    inside = _fit([_scene(i, **({"reveal": f"{REVEAL} {i}"} if i in (1, 3) else {})) for i in range(6)], picture_look="??")
    assert inside.look["suggested"] == "render3d" and "2개" in inside.look["why"]


def test_at_most_three_reveals_and_only_where_facts_support_them():
    many = _fit([_scene(i, **({"reveal": f"{REVEAL} {i}"} if i % 2 == 0 else {})) for i in range(10)])
    assert len(_reveals(many)) == picture.REVEAL_MAX == 3 and _reveals(many) == [1, 3, 5]  # 첫 장면에도 달 수 있다(#147)
    assert all(many[n - 1]["visual"]["shot"] == "front" for n in _reveals(many))
    assert [s["visual"]["shot"] for s in many if not s["visual"].get("reveal")].count("front") == 0
    assert _reveals(_fit([_scene(i) for i in range(4)])) == []  # 억지로 만들지 않는다
    # 이웃한 장면·글자 카드·기대는 사실이 없는 장면은 빼고, 같은 설명은 한 번만
    scenes = [_scene(0), _scene(1, reveal="A"), _scene(2, reveal="B"), _scene(3, reveal="C", kind="card"),
              {**_scene(4, reveal="D"), "claim_ids": []}, _scene(5, reveal="A"), _scene(6, reveal="E")]
    assert _reveals(_fit(scenes)) == [2, 7]
    assert _reveals(_fit([_scene(0, reveal="Z"), _scene(1, reveal="A"), _scene(2, reveal="B")])) == [1, 3]  # 첫 장면도 똑같이 센다


def test_split_scene_keeps_the_reveal_once():
    long = _scene(1, reveal=REVEAL)
    long["text"] = "주유기는 기름이 가득 차면 끝에 있는 작은 구멍이 막혀요. / 그러면 공기가 못 들어가서 안쪽 압력이 뚝 떨어지고, / 그 힘으로 손잡이가 저절로 탁 풀려요."
    scenes = _fit([_scene(0), long, _scene(2), _scene(3)])
    assert len(scenes) > 4 and len(_reveals(scenes)) == 1


def test_prompts_share_one_people_rule():
    script = writer.build_script_prompt("주유기", "주유기", "why", {"claims": []}, 14, 16, image_on=True)
    plan = writer.build_shot_plan_prompt("주유기", "주유기", [_scene(0)])
    for text in (script, plan):
        assert picture.PEOPLE_GUIDE in text and picture.REVEAL_GUIDE in text
    assert picture.LOOK_GUIDE in script
    for look_name in picture.LOOKS:
        prompt = providers.build_image_prompt(writer.scene_prompt(_scene(0)["visual"], look_name), look=look_name, shot="scale")
        assert prompt.count(picture.PEOPLE_RULE) == 1
        assert "person silhouette" not in prompt and "identifiable faces" not in prompt
    assert picture.PEOPLE_COPY in assets.FIXED_VIDEO and picture.PEOPLE_COPY in assets.FIXED_IMAGE


def test_render3d_prompt_has_no_photo_words():
    visual = {"action": "Real product photography of a fuel pump, film grain", "context": "Korean gas station, realistic detail",
              "style": "Unedited real photo, documentary look.", "shot": "archive", "setting": "a station"}
    prompt = providers.build_image_prompt(writer.scene_prompt(visual, "render3d"), "", with_reference=True, shot="archive",
                                          setting="a station", look="render3d", before=True)
    assert prompt.count(picture.RENDER3D_STYLE) == 1 and picture.FRONT_RULE in prompt
    rest = prompt.replace(picture.RENDER3D_STYLE, "").lower()
    for word in ("film grain", "photography", "photorealistic", "real photo", "old photograph", "documentary", "realistic",
                 "photographic", "cinematic"):
        assert word not in rest, word
    assert "fuel pump" in rest and "gas station" in rest
    # 사용자가 적은 화풍이 느낌보다 먼저다
    custom = providers.build_image_prompt(writer.scene_prompt(visual, "render3d", "수채 삽화"), "수채 삽화", look="render3d")
    assert "Style: 수채 삽화" in custom and picture.RENDER3D_STYLE not in custom and "Unedited real photo" not in custom


def test_photo_words_filter_keeps_photos_as_objects():
    assert picture.without_photo_words("An old photograph on a desk, film grain") == "An old photograph on a desk"
    for text in ("A real photo booth in a station", "Real photographs pinned on a corkboard", "a macro photography lens"):
        assert picture.without_photo_words(text) == text
    assert picture.without_photo_words("A photo of a bridge, DSLR, photographic tone") == "a bridge"
    assert "semi-realistic" in picture.without_photo_words("a semi-realistic model")


# ---------- 화면·워커 흐름 ----------

@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "shortform_image_provider", "codex")
    monkeypatch.setattr(settings, "shortform_tts_provider", "none")
    monkeypatch.setattr(settings, "shortform_image_timeout_seconds", 60)
    monkeypatch.setattr(settings, "codex_model", "")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    _wipe()
    yield
    _wipe()


def _wipe() -> None:
    with SessionLocal() as session:
        for table in (models.ShortformAsset, models.Shortform, models.AiUsage, models.ServiceLogin):
            session.execute(delete(table))
        session.commit()
    shutil.rmtree(Path(get_settings().upload_dir) / jobs.SHORTFORMS_DIR, ignore_errors=True)  # 번호가 다시 1부터라 앞 시험 파일이 섞이지 않게


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


class FakeCodex:
    """가짜 codex: 앞 그림 지시문이면 앞 그림을, 뒤 그림 지시문(EDIT)이면 afters를 차례대로(끝나면 마지막 것) 낸다. None은 실패."""

    def __init__(self, folder: Path, afters: list[Image.Image | None]):
        self.log = folder / "calls"
        self.log.mkdir(parents=True)
        _front().save(folder / "front.png")
        for index, image in enumerate(afters):
            if image is not None:
                image.save(folder / f"after-{index}.png")
        here = shlex.quote(str(folder))
        self.bin = folder / "codex"
        self.bin.write_text(
            "#!/bin/sh\n"
            f"n=$(ls {here}/calls | wc -l); d={here}/calls/$n; mkdir -p \"$d\"\n"
            "for a in \"$@\"; do printf '%s\\n' \"$a\"; done > \"$d/args\"\n"
            "cat > \"$d/prompt\"\n"
            f"s={here}/front.png\n"
            "if grep -q 'EDIT the attached image' \"$d/prompt\"; then\n"
            f"  k=$(cat {here}/count 2>/dev/null || echo 0); echo $((k + 1)) > {here}/count\n"
            f"  [ $k -ge {len(afters)} ] && k={len(afters) - 1}\n"
            f"  s={here}/after-$k.png; [ -f \"$s\" ] || exit 3\n"
            "fi\n"
            'g="$CODEX_HOME/generated_images/sess-$n"; mkdir -p "$g"; cp "$s" "$g/exec-$n.png"\n')
        self.bin.chmod(self.bin.stat().st_mode | stat.S_IEXEC)

    def calls(self) -> list[tuple[list[str], str]]:
        folders = sorted(self.log.iterdir(), key=lambda p: int(p.name))
        return [((d / "args").read_text().splitlines(), (d / "prompt").read_text()) for d in folders]

    def after_calls(self) -> list[tuple[list[str], str]]:
        return [call for call in self.calls() if "EDIT the attached image" in call[1]]


@pytest.fixture
def codex(tmp_path, monkeypatch):
    def make(*afters) -> FakeCodex:
        fake = FakeCodex(tmp_path / f"fake-{len(list(tmp_path.glob('fake-*')))}", list(afters) or [_opened(_front())])
        monkeypatch.setattr(get_settings(), "codex_bin", str(fake.bin))
        return fake
    return make


def _set(shortform_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(models.Shortform, shortform_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


def _run(shortform_id: int, limit: int = 60) -> str:
    for _ in range(limit):
        with SessionLocal() as session:
            status = session.get(models.Shortform, shortform_id).status
        if status in HUMAN_OR_END:
            return status
        assert worker.process_shortform() is True
    raise AssertionError("워커 걸음이 끝나지 않음")


def _get(client, shortform_id: int) -> dict:
    response = client.get(f"/api/shortforms/{shortform_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _act(client, sf: dict, action: str, expect: int = 200, **data) -> dict:
    response = client.post(f"/api/shortforms/{sf['id']}/{action}", json={"base_updated_at": sf["updated_at"], **data})
    assert response.status_code == expect, response.text
    return response.json()


def _review(client) -> dict:
    sf = client.post("/api/shortforms", json={"seed": "주유기"}).json()
    assert _run(sf["id"]) == models.SF_SCRIPT_REVIEW
    return _get(client, sf["id"])


def _with_reveal(client, numbers=(1,), pictures=(1, 2)) -> dict:
    """장면 pictures는 AI 그림, 그 밖은 글자 카드. numbers 장면에는 속이 드러나는 그림을 단다(대본 확인 단계)."""
    sf = _review(client)
    scenes = []
    for scene in sf["scenes"]:
        n = scene["n"]
        visual = {"kind": GEN if n in pictures else "card", "action": f"object {n}", "style": "Real photo.",
                  "shot": "front" if n in numbers else ("macro", "wide")[n % 2], "setting": f"place {n}", "prompt": f"prompt {n}"}
        if n in numbers:
            visual["reveal"] = f"{REVEAL} {n}"
        scenes.append({**scene, "visual": visual})
    _set(sf["id"], scenes=scenes)
    return _get(client, sf["id"])


def _drawn(client, **kwargs) -> dict:
    sf = _act(client, _with_reveal(client, **kwargs), "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    return _get(client, sf["id"])


def _after(shortform_id: int, n: int = 1) -> Path | None:
    with SessionLocal() as session:
        return assets.after_picture(session, session.get(models.Shortform, shortform_id), n)


def _files(shortform_id: int) -> list[str]:
    return sorted(p.name for p in jobs.shortform_dir(shortform_id).glob("*-after.png"))


def _visual(sf: dict, n: int) -> dict:
    return next(v for v in sf["visuals"] if v["n"] == n)


# 느낌

def test_suggested_look_is_used_until_changed(client, codex):
    fake = codex()
    sf = _with_reveal(client, numbers=())
    assert sf["picture_look"]["suggested"] == "photo" and sf["picture_look"]["why"]
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf["id"])
        look.suggest(row, {"suggested": "render3d", "why": "기계 속 이야기라서"})
        session.commit()
    sf = _get(client, sf["id"])
    assert sf["picture_look"] == {"look": "render3d", "suggested": "render3d", "why": "기계 속 이야기라서", "drawn": "",
                                  "stale": False, "custom": False}
    sf = _act(client, sf, "approve-script")
    _run(sf["id"])
    assert fake.calls() and all(picture.RENDER3D_STYLE in prompt for _, prompt in fake.calls())
    sf = _get(client, sf["id"])
    assert sf["picture_look"]["drawn"] == "render3d" and not sf["picture_look"]["stale"]


def test_user_choice_wins_and_drawn_pictures_stay(client, codex):
    fake = codex()
    sf = _with_reveal(client, numbers=())
    sf = _act(client, sf, "picture-look", look="render3d")
    assert sf["status"] == models.SF_SCRIPT_REVIEW and sf["picture_look"]["look"] == "render3d"
    _act(client, sf, "picture-look", expect=422, look="cartoon")
    sf = _act(client, sf, "approve-script")
    _run(sf["id"])
    before = len(fake.calls())
    sf = _act(client, _get(client, sf["id"]), "picture-look", look="photo")
    assert sf["picture_look"]["stale"] and sf["status"] == models.SF_VOICE_WAIT and len(fake.calls()) == before
    # 장면 하나만 다시 그리면 섞이지 않게 지금 그림들의 느낌으로
    sf = _act(client, sf, "scenes/2/redraw")
    _run(sf["id"])
    assert picture.RENDER3D_STYLE in fake.calls()[-1][1]
    # 전체를 다시 그리면 새 느낌
    sf = _act(client, _get(client, sf["id"]), "images/redraw-all")
    before = len(fake.calls())
    _run(sf["id"])
    redrawn = fake.calls()[before:]
    assert redrawn and all(picture.RENDER3D_STYLE not in prompt for _, prompt in redrawn)
    assert not _get(client, sf["id"])["picture_look"]["stale"]


def test_kept_card_background_of_the_other_look_is_reported(client, codex, monkeypatch):
    """전체를 새 느낌으로 다시 그리다 카드 하나가 실패해 예전 배경이 돌아오면, 섞였다고 알린다."""
    codex()
    sf = _with_reveal(client, numbers=())
    sf = _act(client, sf, "approve-script")
    _run(sf["id"])
    sf = _act(client, _get(client, sf["id"]), "picture-look", look="render3d")
    sf = _act(client, sf, "images/redraw-all")
    real = providers.make_image

    def one_fails(prompt, **kwargs):
        if kwargs.get("setting") == "place 3":
            raise AIError("그리지 못했어요")
        return real(prompt, **kwargs)

    monkeypatch.setattr(providers, "make_image", one_fails)
    _run(sf["id"])
    sf = _get(client, sf["id"])
    assert sf["picture_look"]["drawn"] == look.MIXED and sf["picture_look"]["stale"]
    monkeypatch.setattr(providers, "make_image", real)
    sf = _act(client, sf, "scenes/3/redraw")
    _run(sf["id"])
    assert _get(client, sf["id"])["picture_look"]["drawn"] == "render3d"


def test_old_episode_is_photo_and_custom_style_comes_first(client, codex):
    fake = codex()
    sf = _with_reveal(client, numbers=())
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf["id"])
        row.options = {k: v for k, v in row.options.items() if k != look.KEY}
        session.commit()
    sf = _get(client, sf["id"])
    assert sf["picture_look"]["look"] == "photo" and sf["picture_look"]["suggested"] == ""
    sf = _act(client, sf, "picture-look", look="render3d")
    sf = _act(client, sf, "visual-style", text="수채 삽화")
    assert sf["picture_look"]["custom"]
    sf = _act(client, sf, "approve-script")
    _run(sf["id"])
    assert all("Style: 수채 삽화" in p and picture.RENDER3D_STYLE not in p for _, p in fake.calls())


def test_script_step_saves_the_recommendation(client, monkeypatch):
    answer = json.loads(writer.fake_script("주유기", {"claims": []}))
    answer.update(picture_look="render3d", picture_look_why="속을 보여 줘서")
    monkeypatch.setattr(writer, "fake_script", lambda *a, **k: json.dumps(answer, ensure_ascii=False))
    assert _review(client)["picture_look"]["look"] == "render3d"


# 뒤 그림

def test_after_picture_is_made_from_the_front(client, codex):
    fake = codex()
    sf = _drawn(client)
    visual = _visual(sf, 1)
    assert visual["after"]["status"] == "done" and visual["after"]["has_file"] and visual["reveal"].startswith(REVEAL)
    assert _visual(sf, 2)["after"] is None and _after(sf["id"], 2) is None
    path = _after(sf["id"])
    with Image.open(path) as image:
        assert image.size == (1080, 1920)
    calls = fake.calls()
    fronts = [p for _, p in calls if picture.FRONT_RULE in p]
    assert len(fronts) == 1  # 속을 드러낼 장면의 앞 그림만 닫힌 겉모습으로
    (args, prompt), = fake.after_calls()
    assert calls[-1][1] == prompt  # 앞 그림들을 다 그린 다음
    front = next(a for a in sf["assets"] if a["id"] == visual["asset_id"])
    assert any(arg.endswith(f"scene-1-{front['id']}.png") for arg in args) and REVEAL in prompt
    response = client.get(f"/api/shortforms/{sf['id']}/scenes/1/after-file")
    assert response.status_code == 200 and response.headers["content-type"] == "image/png"
    assert client.get(f"/api/shortforms/{sf['id']}/scenes/2/after-file").status_code == 404
    assert sf["missing_pictures"] == [] and visual["asset_kind"] == GEN  # 장면에 붙은 것은 앞 그림 그대로


def test_misaligned_after_is_tried_once_more(client, codex):
    fake = codex(_moved(_opened(_front()), 90, 0), _opened(_front()))
    sf = _drawn(client)
    assert len(fake.after_calls()) == 2 and _visual(sf, 1)["after"]["status"] == "done" and _after(sf["id"])


def test_episode_goes_on_without_an_after_that_never_fits(client, codex):
    fake = codex(_moved(_opened(_front()), 90, 0))
    sf = _drawn(client)
    assert len(fake.after_calls()) == after.TRIES
    made = _visual(sf, 1)["after"]
    assert made["status"] == "failed" and made["error"] == after.NOT_ALIGNED and not made["has_file"]
    assert _after(sf["id"]) is None and _files(sf["id"]) == [] and sf["missing_pictures"] == []
    assert _visual(sf, 1)["ready"]


def test_codex_failure_does_not_stop_the_episode(client, codex):
    codex(None)
    sf = _drawn(client, numbers=(1, 3), pictures=(1, 2, 3))
    assert [_visual(sf, n)["after"]["status"] for n in (1, 3)] == ["failed", "failed"]
    assert sf["status"] == models.SF_VOICE_WAIT and sf["error"] == ""


def test_limit_error_stops_asking_and_only_the_after_can_be_made_again(client, codex, monkeypatch):
    fake = codex()
    asked = []

    def limited(*args):
        asked.append(args)
        raise AIQuotaError("Codex 한도에 닿았어요")

    real = providers.make_after
    monkeypatch.setattr(providers, "make_after", limited)
    sf = _drawn(client, numbers=(1, 3), pictures=(1, 2, 3))
    assert len(asked) == 1 and sf["status"] == models.SF_VOICE_WAIT  # 남은 뒤 그림은 부르지 않고, 편은 멈추지 않는다
    assert all(_visual(sf, n)["after"] == {**_visual(sf, n)["after"], "status": "failed", "error": "Codex 한도에 닿았어요"} for n in (1, 3))
    monkeypatch.setattr(providers, "make_after", real)
    fronts, front = len(fake.calls()), _visual(sf, 3)["asset_id"]
    sf = _act(client, sf, "scenes/3/after/redraw")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    sf = _get(client, sf["id"])
    assert _after(sf["id"], 3) and _after(sf["id"], 1) is None and _visual(sf, 3)["asset_id"] == front
    assert len(fake.calls()) == fronts + 1  # 앞 그림은 다시 그리지 않는다
    old = _files(sf["id"])
    sf = _act(client, sf, "scenes/3/after/redraw")  # 다 된 것도 새로 만들 수 있다
    _run(sf["id"])
    assert len(_files(sf["id"])) == 1 and _files(sf["id"]) != old
    _act(client, _get(client, sf["id"]), "scenes/2/after/redraw", expect=409)


@pytest.mark.parametrize("trouble", ["fail", "limit", "back"])
def test_redo_keeps_the_old_after_until_the_new_one_is_done(client, codex, monkeypatch, trouble):
    """[속 그림 다시]를 눌렀는데 새것을 못 만들거나(실패·한도) 그만두면, 멀쩡하던 예전 속 그림이 그대로 있다(#145)."""
    codex()
    sf = _drawn(client)
    old, picture = _files(sf["id"]), _after(sf["id"])
    if trouble == "limit":
        monkeypatch.setattr(providers, "make_after", lambda *args: (_ for _ in ()).throw(AIQuotaError("Codex 한도에 닿았어요")))
    codex(None)
    sf = _act(client, sf, "scenes/1/after/redraw")
    assert _files(sf["id"]) == old and _visual(sf, 1)["after"]["status"] == "queued"
    if trouble == "back":
        sf = _act(client, sf, "back", to="script")
    else:
        assert _run(sf["id"]) == models.SF_VOICE_WAIT
        sf = _get(client, sf["id"])
    shown = _visual(sf, 1)["after"]
    assert _files(sf["id"]) == old and _after(sf["id"]) == picture and shown["status"] == "done"
    assert (shown["error"] == "") == (trouble == "back") and ("예전 속 그림" in shown["error"]) == (trouble != "back")


@pytest.mark.parametrize("how", ["redraw", "upload", "card", "remove"])
def test_changing_the_front_drops_the_after(client, codex, how):
    codex()
    sf = _drawn(client)
    old = _files(sf["id"])
    assert len(old) == 1
    if how == "upload":
        response = client.post(f"/api/shortforms/{sf['id']}/scenes/1/upload", data={"base_updated_at": sf["updated_at"]},
                               files={"file": ("a.png", _png(_front()), "image/png")})
        assert response.status_code == 200, response.text
        sf = response.json()
    else:
        sf = _act(client, sf, f"scenes/1/{how}")
    assert _visual(sf, 1)["after"] is None and _files(sf["id"]) == [] and _after(sf["id"]) is None
    if how == "redraw":  # 새 앞 그림으로 다시 만든다
        assert _run(sf["id"]) == models.SF_VOICE_WAIT
        assert _after(sf["id"]) and _files(sf["id"]) != old and len(_files(sf["id"])) == 1


def test_remove_after_button_keeps_the_front_and_does_not_come_back(client, codex):
    fake = codex()
    sf = _drawn(client)
    front = _visual(sf, 1)["asset_id"]
    sf = _act(client, sf, "scenes/1/after/remove")
    assert _visual(sf, 1)["asset_id"] == front and _visual(sf, 1)["after"] is None and _visual(sf, 1)["reveal"] == ""
    assert _files(sf["id"]) == [] and sf["status"] == models.SF_VOICE_WAIT
    _act(client, sf, "scenes/1/after/remove", expect=409)
    made = len(fake.after_calls())
    _act(client, sf, "scenes/1/redraw")
    _run(sf["id"])
    assert len(fake.after_calls()) == made and _after(sf["id"]) is None


def test_back_while_waiting_drops_the_queued_after_and_it_returns_later(client, codex):
    fake = codex()
    sf = _act(client, _with_reveal(client), "approve-script")
    while not any(a["kind"] == models.SF_ASSET_GEN_AFTER for a in _get(client, sf["id"])["assets"]):
        assert worker.process_shortform()
    sf = _act(client, _get(client, sf["id"]), "back", to="script")
    assert fake.after_calls() == [] and _visual(sf, 1)["after"] is None
    sf = _act(client, sf, "approve-script")
    assert _run(sf["id"]) == models.SF_VOICE_WAIT
    assert len(fake.after_calls()) == 1 and _after(sf["id"])


def test_new_script_does_not_reuse_the_old_after(client, codex):
    codex()
    sf = _drawn(client)
    scenes = [dict(s) for s in sf["scenes"]]
    scenes[0]["visual"] = {**scenes[0]["visual"], "reveal": "Something else is visible."}
    _set(sf["id"], scenes=scenes)
    assert _after(sf["id"]) is None and _visual(_get(client, sf["id"]), 1)["after"] is None
    _act(client, _get(client, sf["id"]), "scenes/2/redraw")
    _run(sf["id"])
    assert _files(sf["id"]) == []  # 다음 그림 걸음에서 줄·파일을 치운다


def test_deleting_the_shortform_removes_after_files(client, codex):
    codex()
    sf = _drawn(client)
    folder = jobs.shortform_dir(sf["id"])
    assert _files(sf["id"])
    assert client.delete(f"/api/shortforms/{sf['id']}").status_code == 204
    assert not folder.exists()


def test_after_pictures_count_in_the_budget(client, codex, monkeypatch):
    codex()
    sf = _with_reveal(client, numbers=(1, 3), pictures=(1, 2, 3))
    monkeypatch.setattr(providers, "image_estimate_usd", lambda: 1.0)
    with SessionLocal() as session:
        row = session.get(models.Shortform, sf["id"])
        assert review.estimate_usd(row) == len(jobs.wanted_gen_images(row)) + 2
        assert assets.pictures_to_draw(row, [1, 2]) == 3 and assets.pictures_to_draw(row, [2]) == 1


def test_provider_without_editing_makes_no_after(client, codex, monkeypatch):
    fake = codex()
    monkeypatch.setattr(providers, "after_on", lambda: False)
    sf = _drawn(client)
    assert fake.after_calls() == [] and all(picture.FRONT_RULE not in p for _, p in fake.calls())
    assert _visual(sf, 1)["ready"]
