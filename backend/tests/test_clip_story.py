"""클립 6단계: 해설형(인트로 카드 + 읽는 속도에 맞춘 짧은 자막 + 가게 정보 아우트로)과 CapCut용 받기.

실제 Claude·음성 엔진은 부르지 않는다. ffmpeg가 있으면(Docker 이미지) 실제로 영상을 만들어 본다.
"""

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models, worker
from app.clips import render, script
from app.clips import scenes as limits
from app.db import SessionLocal
from app.main import app

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 160), "plum").save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture(autouse=True)
def _clean_queue():
    yield
    with SessionLocal() as session:
        for clip in session.scalars(select(models.Clip).where(models.Clip.status.in_(models.CLIP_WORKING))):
            clip.status = models.CLIP_FAILED
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _post(client) -> int:
    files = [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(4)]
    response = client.post("/api/posts", files=files, data={"store_name": "앙호두", "store_address": "경북 구미시 송정동 12-3",
                                                            "store_hours": "11:00~20:00"})
    post_id = response.json()["id"]
    with SessionLocal() as session:
        post = session.get(models.Post, post_id)
        post.status, post.title, post.body = models.DRAFT, "구미 송정동 빵집 앙호두 | 앙버터", "버터.\n[사진1]"
        session.commit()
    return post_id


def test_reading_pace_and_chunks():
    assert limits.syllables("앙버터 2개!") == 4.5  # 숫자는 0.5
    assert limits.pace_seconds("가" * 13, 3, 9) == pytest.approx(2.3)  # 13음절 / 6.5 + 0.3
    assert limits.pace_seconds("가", 0, 9) == limits.INTRO_SECONDS[0]
    assert limits.pace_seconds("가" * 60, 8, 9) == limits.OUTRO_SECONDS[1]
    chunks = limits.caption_chunks("입구부터 트리가 있어서 안쪽으로 들어갈수록 더 반짝여요", 3.0)
    assert 2 <= len(chunks) <= 5
    assert all(1 <= len(text.split()) <= limits.CHUNK_WORDS for _, _, text in chunks)
    assert chunks[0][0] == pytest.approx(0.1) and chunks[-1][1] <= 3.0
    assert all(a[1] == pytest.approx(b[0], abs=0.002) for a, b in zip(chunks, chunks[1:]))  # 끊김 없이 이어짐
    assert " ".join(text for _, _, text in chunks) == "입구부터 트리가 있어서 안쪽으로 들어갈수록 더 반짝여요"


# ---------- 자막 품질(7단계): 끊는 자리(/)·핵심어(==) ----------

def test_chunks_follow_breaks_and_resplit_long_ones():
    assert limits.chunk_words("창가 쪽 자리부터 / 보면 / 햇빛이 길게 / 들어와요") == [
        ["창가", "쪽", "자리부터"], ["보면"], ["햇빛이", "길게"], ["들어와요"]]
    long = limits.chunk_words("입구부터 트리가 있어서 안쪽으로 들어갈수록 / 반짝여요")  # 14음절 넘는 덩어리만 예전 규칙으로
    assert long[-1] == ["반짝여요"] and len(long) >= 3
    old = "창가 쪽 자리부터 보면 햇빛이 길게 들어와요"  # 표시 없는 예전 장면은 예전 규칙 그대로
    assert limits.chunk_words(old) == limits._auto_chunks(old.split())
    assert limits.chunk_words("하루 ==1/2== 판매") == [["하루", "==1/2==", "판매"]]  # 숫자 사이 /는 글자


def test_keyword_marks_survive_chunking_and_are_limited():
    assert limits.chunk_words("==소금빵==은 / 3200원인데") == [["==소금빵==은"], ["3200원인데"]]
    assert limits.chunk_words("==버터 소금빵==이 / 좋아요") == [["==버터==", "==소금빵==이"], ["좋아요"]]
    raw = [{"photo": 1, "text": "==첫== 장면", "seconds": 2}]
    raw += [{"photo": 2, "text": "==가==와 ==나== / ==다== 맛", "seconds": 2} for _ in range(6)]
    raw.append({"photo": 3, "text": "==끝== 장면", "seconds": 2})
    scenes = limits.normalize_ai_scenes(raw, 4, "앙호두 · 구미", "story")
    assert "==" not in scenes[0]["text"] and "==" not in scenes[-1]["text"]  # 인트로·아우트로는 카드
    assert scenes[1]["text"] == "==가==와 나 / ==다== 맛"  # 덩어리마다 하나
    assert sum(s["text"].count("==") // 2 for s in scenes) == limits.KEYWORDS_MAX  # 영상 전체 5개까지


def test_break_marks_never_show_as_text():
    text = "창가 쪽 ==자리==부터 / 보면 / 햇빛이 길게"
    assert limits.plain_text(text) == "창가 쪽 자리부터 보면 햇빛이 길게"
    assert limits.syllables(text) == limits.syllables(limits.plain_text(text))
    assert limits.pace_seconds(text, 3, 9) == limits.pace_seconds(limits.plain_text(text), 3, 9)
    assert "/" not in limits.srt([{"photo": 1, "text": text, "seconds": 2}])
    from app.clips.api import script_text
    assert script_text([{"text": text}, {"text": "끝 / 장면"}]) == "창가 쪽 자리부터 보면 햇빛이 길게\n끝 장면"
    from app.clips import voice
    words = [(w, 0.3 * i, 0.3 * i + 0.3) for i, w in enumerate(limits.plain_text(text).split())]
    timing = voice.align([text], words, 2.5)
    assert [c[2] for c in timing.chunks[0]] == ["창가 쪽 ==자리==부터", "보면", "햇빛이 길게"] and not timing.approx
    assert limits.clean_scene_text("a /  / b /", 26) == "a / b"
    assert limits.text_len("가 / 나") == 3


def test_story_prompt_asks_breaks_keywords_and_taste():
    request = script.ScriptRequest(title="t", store_name="앙호두", area="구미", store_info=(), body="b",
                                   photos=(script.PhotoInfo(position=1),), style="story")
    prompt = script.build_prompt(request)
    assert '" / "로 표시' in prompt and script.STORY_CHUNK_GOOD in prompt and script.STORY_CHUNK_BAD in prompt
    assert "==낱말==" in prompt and "한 덩어리에 하나까지" in prompt
    assert all(word in prompt for word in script.STORY_CLICHES)
    other = script.build_prompt(script.ScriptRequest(title="t", store_name="a", area="", store_info=(), body="b",
                                                     photos=(script.PhotoInfo(position=1),), style="shorts"))
    assert script.STORY_CHUNK_GOOD not in other


def test_srt_follows_scene_frames():
    scenes = [{"photo": 1, "text": "트리가 네 군데 있는 카페", "seconds": 2.0},
              {"photo": 2, "text": "", "seconds": 1.5},
              {"photo": 3, "text": "자세한 건 ==블로그==에", "seconds": 2.5}]
    text = limits.srt(scenes)
    assert text.startswith("1\n00:00:00,000 --> 00:00:02,000\n트리가 네 군데 있는 카페\n")
    assert "2\n00:00:03,500 --> 00:00:06,000\n자세한 건 블로그에" in text  # 빈 자막 장면은 건너뛰되 시간은 센다


def test_story_prompt_is_one_narration_with_intro_outro():
    photos = tuple(script.PhotoInfo(position=i) for i in range(1, 5))
    request = script.ScriptRequest(title="t", store_name="앙호두", area="구미", store_info=(), body="b", photos=photos,
                                   style="story")
    prompt = script.build_prompt(request)
    assert "모든 장면의 text를 순서대로 이으면 하나의 해설" in prompt and "CapCut" in prompt
    assert "가게 이름 카드" in prompt and "가게 정보 카드" in prompt and "초당 6.5음절" in prompt
    for word in script.BANNED_WORDS:
        assert word in prompt  # 쓰지 않는 말 목록은 그대로


def test_story_normalize_paces_scenes_and_keeps_outro_narration():
    raw = [{"photo": 1, "text": "트리가 네 군데 있는 카페, 가 보셨어요?", "seconds": 9}]
    raw += [{"photo": 2, "text": "창가 쪽 자리부터 보면", "seconds": 9} for _ in range(6)]
    raw.append({"photo": 3, "text": "자세한 건 블로그에 적어 뒀어요", "seconds": 9})
    scenes = limits.normalize_ai_scenes(raw, 4, "앙호두 · 구미", "story")
    assert scenes[-1]["text"] == "자세한 건 블로그에 적어 뒀어요"  # 이름은 아우트로 카드가 그린다
    assert scenes[1]["seconds"] == limits.pace_seconds("창가 쪽 자리부터 보면", 1, len(scenes))
    assert limits.INTRO_SECONDS[0] <= scenes[0]["seconds"] <= limits.INTRO_SECONDS[1]


def test_story_flow_script_srt_and_capcut_video(client, monkeypatch):
    post_id = _post(client)
    clip = client.post("/api/clips", json={"post_id": post_id, "style": "story"}).json()
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    assert clip["status"] == models.CLIP_READY, clip["error"]  # 7단계: 대본만 쓰고 영상은 [영상 만들기]로만
    assert not worker.process_one()  # 영상 대기열에 들어가지 않았다
    assert clip["style"] == "story" and len(clip["scenes"]) >= 7
    assert clip["script_text"].startswith(clip["scenes"][0]["text"])
    srt = client.get(clip["srt_url"])
    assert srt.status_code == 200 and "-->" in srt.text and "attachment" in srt.headers["content-disposition"]

    looks = []

    def fake_render(scenes, music, out, workdir, look=None, sound="music", voice=None):
        looks.append(look)
        out.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return render.RenderResult(path=out, seconds=20, bytes=10, elapsed=0.1, peak_mb=0)

    if not HAS_FFMPEG:
        monkeypatch.setattr(render, "render", fake_render)
    assert client.post(f"/api/clips/{clip['id']}/render", json={}).status_code == 200
    assert worker.process_one()
    clip = client.get(f"/api/clips/{clip['id']}").json()
    assert clip["status"] == models.CLIP_DONE, clip["error"]
    assert clip["capcut_url"]
    capcut = client.get(f"/api/clips/{clip['id']}/video?variant=capcut&download=1")
    assert capcut.status_code == 200 and "capcut" in capcut.headers["content-disposition"]
    if looks:
        assert [look.captions for look in looks] == [True, False]


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
def test_real_story_render_has_cards_and_chunks(tmp_path):
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (900, 1600), "teal").save(photo)
    scenes = [render.SceneInput(photo=photo, text="트리가 네 군데 있는 카페", seconds=2.0),
              render.SceneInput(photo=photo, text="창가 쪽 자리부터 보면 햇빛이", seconds=2.0),
              render.SceneInput(photo=photo, text="자세한 건 블로그에", seconds=2.0)]
    look = render.Look(style="story", subline="구미 송정동 빵집", store_name="앙호두", area="구미 송정동",
                       store_info=(("주소", "경북 구미시 송정동 12-3"), ("영업시간", "11:00~20:00")))
    result = render.render(scenes, None, tmp_path / "out.mp4", tmp_path / "work", look)
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height:format=duration", "-of", "json",
         str(result.path)], capture_output=True, text=True, check=True).stdout)
    codecs = {s["codec_name"]: s for s in probe["streams"]}
    assert codecs["h264"]["height"] == 1920 and "aac" in codecs
    assert abs(float(probe["format"]["duration"]) - 6.0) < 0.2
    assert list((tmp_path / "work").glob("chunk-1-*.png")) and (tmp_path / "work" / "card-0.png").is_file()


@pytest.mark.parametrize("caption", ["outline", "band", "hand", "box", "round", "serif"])
def test_story_pngs_stay_in_safe_area(tmp_path, caption):
    from app.clips import effects
    from app.clips.style_story import StoryStyle

    look = render.Look(style="story", effects=effects.resolve({"caption": caption}, "story"), subline="구미 송정동 빵집", store_name="앙호두 베이커리 본점", area="구미",
                       store_info=(("주소", "경북 구미시 송정동 12-3 아주 긴 주소 2층"), ("영업시간", "11:00~20:00"),
                                   ("전화", "054-000-0000")))
    style = StoryStyle(look)
    for name, draw in (("intro", style.intro_png), ("outro", style.outro_png)):
        out = tmp_path / f"{name}.png"
        draw(out)
        alpha = Image.open(out).getchannel("A")
        # 글자(불투명)는 위 250 · 아래 400 안전 영역 안에만
        top = alpha.crop((0, 0, render.WIDTH, render.SAFE_TOP)).getextrema()[1]
        bottom = alpha.crop((0, render.HEIGHT - render.SAFE_BOTTOM, render.WIDTH, render.HEIGHT)).getextrema()[1]
        assert top <= 160 and bottom <= 160, name


@pytest.mark.parametrize("caption", ["outline", "band", "hand", "box", "round", "serif"])
def test_caption_look_fonts_fall_back_per_missing_glyph(caption):
    """자막 스타일 6개: 꾸밈 글꼴에 없는 글자(가운뎃점·드문 한글)는 그 글자만 나눔 글꼴로 그린다."""
    from app.clips import captions, richtext

    look = captions.LOOKS[caption]
    for ink in (look.caption, look.sub, look.title, look.top_small, look.badge):
        path = richtext.font_path(ink.font)
        if path == richtext.strong_font() and ink.font not in ("strong",):
            pytest.skip("꾸밈 글꼴이 없는 PC(Docker 이미지에서 확인)")
        face = richtext.Face(path, ink.size, richtext.strong_font())
        text = "앙버터 · 3,800원 똠얌꿍 뷁"
        runs = face.runs(text)
        assert "".join(part for part, _ in runs) == text
        for part, font in runs:
            for char in part.replace(" ", ""):
                assert richtext.has_glyph(font.path, char), (caption, ink.font, char)
