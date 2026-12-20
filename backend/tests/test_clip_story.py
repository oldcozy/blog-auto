"""클립 6단계: 해설형(읽는 속도에 맞춘 짧은 자막, 7단계 '추가 7'부터 카드 없이 첫 장면 사진으로 끝)과 CapCut용 받기.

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
from app.ai.base import AIError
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
    assert limits.SYLLABLES_PER_SECOND == 7.5  # 실제 쇼츠 22편의 해설 속도('추가 7')
    assert limits.pace_seconds("가" * 15, 3, 9) == pytest.approx(2.3)  # 15음절 / 7.5 + 0.3
    assert limits.pace_seconds("가", 0, 9) == limits.SECONDS_MIN  # 첫 장면도 읽는 속도대로(인트로 카드 없음)
    assert limits.pace_seconds("가", 8, 9) == limits.LAST_SECONDS_MIN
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
    raw.append({"photo": 3, "text": "==끝== 장면이에요", "seconds": 2})
    scenes = limits.normalize_ai_scenes(raw, 4, "앙호두 · 구미", "story")
    assert scenes[0]["text"] == "==첫== 장면"  # 카드가 없으니 첫 장면에도 쓸 수 있다
    assert scenes[1]["text"] == "==가==와 나 / ==다== 맛"  # 덩어리마다 하나
    assert sum(s["text"].count("==") // 2 for s in scenes) == limits.KEYWORDS_MAX == 4  # 영상 전체 4개까지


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


def test_story_prompt_follows_reference_shorts():
    photos = tuple(script.PhotoInfo(position=i) for i in range(1, 5))
    request = script.ScriptRequest(title="t", store_name="앙호두", area="구미", store_info=(), body="b", photos=photos,
                                   style="story")
    prompt = script.build_prompt(request)
    assert "모든 장면의 text를 순서대로 이으면 하나의 해설" in prompt and "CapCut" in prompt
    assert "카드는 없습니다" in prompt and "초당 7.5음절" in prompt and "20~30초" in prompt
    assert all(hook in prompt for hook in script.STORY_HOOKS)  # 첫 문장 유형 8가지
    assert "2~7초" in prompt and "첫 장면과 같은 사진" in prompt and "2~4개" in prompt
    assert "자세한 건 블로그에\" 같은 안내는 영상에서 말하지 않습니다" in prompt
    for word in script.BANNED_WORDS:
        assert word in prompt  # 쓰지 않는 말 목록은 그대로


def test_story_normalize_paces_scenes_and_ends_on_first_photo():
    raw = [{"photo": 4, "text": "트리가 네 군데 있는 카페, 가 보셨어요?", "seconds": 9}]
    raw += [{"photo": 2, "text": "창가 쪽 자리부터 보면", "seconds": 9} for _ in range(6)]
    raw.append({"photo": 3, "text": "밤에 가면 더 반짝여요", "seconds": 9})
    scenes = limits.normalize_ai_scenes(raw, 4, "앙호두 · 구미", "story")
    assert scenes[-1]["text"] == "밤에 가면 더 반짝여요"  # 이름을 끝에 붙이지 않는다(처음 2~7초에 말로 한 번)
    assert scenes[-1]["photo"] == scenes[0]["photo"] == 4  # 첫 장면 사진으로 끝난다
    assert scenes[1]["seconds"] == limits.pace_seconds("창가 쪽 자리부터 보면", 1, len(scenes))
    assert scenes[0]["seconds"] == limits.pace_seconds(scenes[0]["text"], 0, len(scenes))
    video = [{"media": 1, "start": 2.5, "text": "바삭, 이 소리 들리세요?", "seconds": 2}, *raw[1:]]
    ref = limits.MediaRef(id=7, kind="video", status="ready", seconds=20.0)
    scenes = limits.normalize_ai_scenes(video, 4, "앙호두 · 구미", "story", media=(ref,))
    assert scenes[-1]["media"] == scenes[0]["media"] == 7 and scenes[-1]["start"] == scenes[0]["start"] == 2.5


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
def test_real_story_render_has_chunks_and_no_cards(tmp_path):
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
    assert abs(float(probe["format"]["duration"]) - 8.0) < 0.2
    work = tmp_path / "work"
    assert list(work.glob("chunk-0-*.png")) and list(work.glob("chunk-2-*.png"))  # 첫·마지막 장면도 자막 덩어리
    assert not list(work.glob("card-*.png"))  # 인트로·아우트로 카드 없음('추가 7')


@pytest.mark.parametrize("caption", ["clean", "outline", "band", "hand", "box", "round", "serif"])
def test_story_pngs_stay_in_safe_area(tmp_path, caption):
    from app.clips import effects
    from app.clips.style_story import StoryStyle

    look = render.Look(style="story", effects=effects.resolve({"caption": caption}, "story"), subline="구미 송정동 빵집", store_name="앙호두 베이커리 본점", area="구미",
                       store_info=(("주소", "경북 구미시 송정동 12-3 아주 긴 주소 2층"), ("영업시간", "11:00~20:00"),
                                   ("전화", "054-000-0000")))
    from app.clips.style_story import CAPTION_BAND, CAPTION_CENTER

    style = StoryStyle(look)
    out = tmp_path / "chunk.png"
    style.chunk_png("==앙호두 베이커리== 본점의 소금빵", out)
    alpha = Image.open(out).getchannel("A")
    box = alpha.getbbox()
    assert box is not None
    # 글자(불투명)는 좌우 안전 여백 안, 화면 세로 45~55% 둘레(자막 띠가 화면 위 250 · 아래 400 안전 영역 밖으로 나가지 않음)
    assert box[0] >= render.SAFE_LEFT - 16 and box[2] <= render.WIDTH - render.SAFE_LEFT + 16, box
    top = CAPTION_CENTER - CAPTION_BAND / 2
    assert render.SAFE_TOP <= top + box[1] and top + box[3] <= render.HEIGHT - render.SAFE_BOTTOM
    assert 0.45 <= CAPTION_CENTER / render.HEIGHT <= 0.55


@pytest.mark.parametrize("caption", ["clean", "outline", "band", "hand", "box", "round", "serif"])
def test_caption_look_fonts_fall_back_per_missing_glyph(caption):
    """자막 스타일 7개: 꾸밈 글꼴에 없는 글자(가운뎃점·드문 한글)는 그 글자만 나눔 글꼴로 그린다."""
    from app.clips import captions, richtext

    look = captions.LOOKS[caption]
    for ink in (look.caption, look.sub, look.top_big, look.top_small, look.name):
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


# ---------- 실제 쇼츠 22편 기준('추가 7'): 컷 나누기·기본 자막·설명란 ----------

def test_long_scenes_split_into_cuts_of_the_same_photo():
    from app.clips import style_story

    assert style_story.cut_starts(render.scene_frames(1.2)) == [0]  # 1.5초 안은 한 컷
    assert style_story.cut_starts(render.scene_frames(2.4)) == [0, 36]  # 2.4초 → 두 컷(1.2초씩)
    starts = style_story.cut_starts(render.scene_frames(6.0))
    assert len(starts) == style_story.CUTS_MAX and starts[0] == 0  # 길어도 세 컷까지
    expr = style_story._piecewise([0, 36, 72], ["a", "b", "c"])
    assert expr == "if(lt(on,36),a,if(lt(on,72),b,c))"


def test_cut_average_near_reference_and_total_unchanged():
    """컷을 나눠도 장면 길이 합 = 영상 길이(자막 시간은 그대로), 평균 컷은 0.8~1.5초."""
    from app.clips import style_story

    texts = ["트리가 네 군데 있는 카페, 가 보셨어요?", "여기는 / 청주 베이커리카페 공간인데요", "입구 옆 트리부터 / 곰인형이 / 가득 걸려 있어요",
             "빵이랑 같이 마신 / ==망고스무디==는", "망고가 / 위에 듬뿍 / 올라가 있더라고요", "밤에 가면 / 더 반짝여요"]
    seconds = [limits.pace_seconds(t, i, len(texts)) for i, t in enumerate(texts)]
    frames = [render.scene_frames(s) for s in seconds]
    cuts = sum(len(style_story.cut_starts(f)) for f in frames)
    assert 0.8 <= sum(seconds) / cuts <= 1.5
    assert sum(frames) == render.scene_frames(sum(seconds)) or abs(sum(frames) - sum(seconds) * render.FPS) <= len(frames)


def test_video_scene_cuts_skip_ahead_only_with_slack(tmp_path):
    from app.clips import style_story

    def job(duration, ramp=False):
        scene = render.SceneInput(photo=tmp_path / "v.mp4", text="", seconds=3.0, video=True, start=1.0,
                                  duration=duration, ramp=ramp)
        return render.SceneJob(index=1, count=3, scene=scene, photo=tmp_path / "v.mp4", start=0, total=9, workdir=tmp_path)

    frames = render.scene_frames(3.0)
    need, ranges = style_story.video_plan(job(10.0), frames)
    assert len(ranges) == 2 and ranges[0][0] == 0 and ranges[1][0] > ranges[0][1]  # 사이를 건너뛴다
    assert sum(b - a for a, b in ranges) == pytest.approx(3.0, abs=0.05) and need <= 10.0 - 1.0
    assert style_story.video_plan(job(4.2), frames) is None  # 영상이 장면만큼뿐이면 그대로
    assert style_story.video_plan(job(10.0, ramp=True), frames) is None


def test_clean_caption_is_default_for_story_and_shorts():
    from app.clips import captions, effects, richtext

    assert captions.KEYS[0] == "clean" and captions.LABELS["clean"] == "기본"
    assert effects.resolve(None, "story").caption == effects.resolve({}, "shorts").caption == "clean"
    ink = captions.LOOKS["clean"].caption
    assert 52 <= ink.size <= 60 and 3 <= ink.stroke <= 4 and ink.box is None
    assert richtext.FONT_FILES["barun"].endswith("NanumBarunGothicBold.ttf")


def test_share_description_format():
    from app.clips import share

    text = share.description("트리가 네 군데 있는 카페에 다녀왔어요. 자세한 이야기는 블로그에 적어 두었어요.\n망고스무디 6,500원",
                             "베이커리카페 공간", "청주 상당구")
    assert text == ("트리가 네 군데 있는 카페에 다녀왔어요.\n\n📍베이커리카페 공간\n📍청주 상당구\n망고스무디 6,500원\n\n"
                    "자세한 후기는 블로그에 있어요")
    assert share.description("요약", "앙호두", "") == "요약\n\n📍앙호두\n\n자세한 후기는 블로그에 있어요"  # 위치가 없으면 뺀다
    assert len(share.description("가" * 5000, "a", "b")) <= share.DESCRIPTION_MAX


# ---------- 글자 간격(12-08 메인 견본 확인: 손글씨가 '소 금빵'처럼 들쭉날쭉) ----------

@pytest.mark.parametrize("caption", ["clean", "outline", "band", "hand", "box", "round", "serif"])
def test_caption_width_same_whole_or_in_pieces(caption):
    """핵심어 조각(==)으로 나눠 그려도 한 번에 잰 폭과 거의 같고, 실제로 그린 글자 폭도 잰 폭 안에 들어간다."""
    from PIL import ImageDraw

    from app.clips import captions, richtext

    ink = captions.LOOKS[caption].caption
    face = richtext.Face(richtext.font_path(ink.font), ink.size, richtext.strong_font(), ink.spacing)
    plain, marked = "같이 마신 소금빵까지", "같이 마신 ==소금==빵까지"
    assert face.width(marked) == pytest.approx(face.width(plain), rel=0.01)
    if ink.spacing is None:  # 글꼴 진행폭 그대로: 줄 전체를 한 번에 잰 폭(커닝 포함)과 같다
        assert face.width(plain) == pytest.approx(face.main.getlength(plain), rel=0.01)
    layer = Image.new("L", (1600, 300))
    richtext.draw_line(ImageDraw.Draw(layer), 800, 60, marked, face, fill=255, accent=255)
    left, _, right, _ = layer.getbbox()
    assert right - left <= face.width(plain) + 4 and right - left >= face.width(plain) * 0.85


def test_hand_letters_have_even_gaps():
    """손글씨(개구)는 글자 모양보다 진행폭이 넓고 들쭉날쭉해 광학 자간으로 잇는다: 그린 글자 사이 빈칸이 고르다."""
    from PIL import ImageDraw

    from app.clips import captions, richtext

    ink = captions.LOOKS["hand"].caption
    path = richtext.font_path(ink.font)
    if path == richtext.strong_font():
        pytest.skip("꾸밈 글꼴이 없는 PC(Docker 이미지에서 확인)")
    def gaps(spacing):
        """글자마다 따로 그려(draw_line과 같은 자리) 잉크 상자 사이 빈칸을 잰다."""
        face = richtext.Face(path, ink.size, richtext.strong_font(), spacing)
        boxes, x = [], 100.0
        for char in "소금빵까지":
            layer = Image.new("L", (1600, 300))
            if spacing is None:
                ImageDraw.Draw(layer).text((x, 200), char, font=face.main, fill=255, anchor="ls")
                x += face.main.getlength(char)
            else:
                (_, shift, step), = face.glyphs(char, face.main)
                ImageDraw.Draw(layer).text((x + shift, 200), char, font=face.main, fill=255, anchor="ls")
                x += step
            boxes.append(layer.getbbox())
        return [b[0] - a[2] for a, b in zip(boxes, boxes[1:])]

    old, new = gaps(None), gaps(ink.spacing)
    assert max(new) - min(new) <= 2, new  # 고르다
    assert max(old) - min(old) > 10, old  # 예전(글꼴 진행폭)은 '소'와 '금' 사이만 크게 벌어졌다
    assert abs(sum(new) / len(new) - ink.size * ink.spacing) <= 2


# ---------- 장면 글은 자르지 않고 나눈다(12-12 화양가옥 클립 17: 마지막 장면이 문장 중간에서 끊김) ----------

def _filler(n=6):
    return [{"photo": 2, "text": f"창가 쪽 {i}번 자리부터 보면", "seconds": 2} for i in range(n)]


def _joined(texts):
    return "".join(limits.plain_text(t) for t in texts).replace(" ", "")


@pytest.mark.parametrize("last", [
    "첫 만남 점심이라면 피자랑 파스타 하나씩 나눠 보세요",  # 무표시, 낱말 경계
    "첫 만남 점심이라면 / 피자랑 파스타 / 하나씩 나눠서 / 천천히 드셔 보세요",  # 끊는 표시
    "==첫 만남== 점심이라면 피자랑 ==파스타== 하나씩 나눠서 천천히 드셔 보세요",  # 핵심어, 띄어쓴 강조
    "가" * 30 + "해요",  # 띄어쓰기 없는 긴 낱말
])
def test_long_scene_text_is_split_not_cut(last):
    raw = [{"photo": 4, "text": "트리가 네 군데 있는 카페, 가 보셨어요?", "seconds": 2}, *_filler(), {"photo": 3, "text": last, "seconds": 2}]
    scenes = limits.normalize_ai_scenes(raw, 4, "앙호두 · 구미", "story")
    limit = limits.STYLES["story"].text_max
    assert all(limits.text_len(s["text"]) <= limit for s in scenes)
    assert _joined(s["text"] for s in scenes) == _joined(r["text"] for r in raw)  # 한 글자도 안 사라짐
    assert len(scenes) > len(raw)
    tail = [s for s in scenes[len(raw) - 1:]]
    assert all(s["photo"] == scenes[0]["photo"] for s in tail)  # 마지막을 나눠도 조각 모두 첫 장면 그림
    assert scenes[0]["seconds"] == limits.pace_seconds(scenes[0]["text"], 0, len(scenes))
    assert not any(limits.mark_spans(s["text"]) and s["text"].count("==") % 2 for s in scenes)  # 강조 짝이 맞음


def test_hwayang_last_sentence_splits_in_two_and_ends_with_boseyo():
    last = "첫 만남 점심이라면 피자랑 파스타 하나씩 나눠서 드셔 보세요"
    assert limits.text_len(last) > 26
    raw = [{"photo": 4, "text": "트리가 네 군데 있는 카페, 가 보셨어요?", "seconds": 2}, *_filler(), {"photo": 3, "text": last, "seconds": 2}]
    scenes = limits.normalize_ai_scenes(raw, 4, "화양가옥", "story")
    pieces = scenes[len(raw) - 1:]
    assert len(pieces) == 2 and pieces[-1]["text"].endswith("보세요")
    assert " ".join(p["text"] for p in pieces) == last


def test_split_keeps_break_chunks_and_marks_whole():
    parts = limits.split_scene_text("==소금빵==은 / 겉이 얇게 바삭하고 / 안은 쫀득해서 / 계속 손이 가요", 18)
    assert parts == ["==소금빵==은 / 겉이 얇게 바삭하고", "안은 쫀득해서 / 계속 손이 가요"]
    assert limits.split_scene_text("==버터 소금빵==이 정말 맛있어서 또 시켰어요 진짜로", 14)[0] == "==버터 소금빵==이 정말"
    assert limits.split_scene_text("짧아요", 26) == ["짧아요"]


def test_split_video_scene_pieces_share_the_media():
    ref = limits.MediaRef(id=7, kind="video", status="ready", seconds=20.0)
    raw = [{"photo": 1, "text": "첫 장면이에요", "seconds": 2}, {"media": 1, "start": 3.0, "seconds": 2,
           "text": "이 집은 소금빵도 맛있고 커피도 맛있어서 자꾸 오게 돼요"}, *_filler(3), {"photo": 2, "text": "또 올게요", "seconds": 2}]
    scenes = limits.normalize_ai_scenes(raw, 4, "앙호두", "story", media=(ref,))
    cuts = [s for s in scenes if s.get("media") == 7]
    assert len(cuts) >= 2 and all(s["start"] == 3.0 for s in cuts)


def _answer(scenes):
    return json.dumps({"plan": {"understanding": "u", "concepts": [{"title": "t", "idea": "i", "hook": "h"}], "chosen": 0, "why": "w"},
                       "scenes": scenes, "caption": "c", "hashtags": ["a"]}, ensure_ascii=False)


def _request():
    photos = tuple(script.PhotoInfo(position=n) for n in range(1, 5))
    return script.ScriptRequest(title="t", store_name="가게", area="구미", store_info=(), body="본문", photos=photos,
                                style="story")


def _scenes_with_last(last, n=6):
    return [{"photo": 4, "text": "트리가 있는 카페, 가 보셨어요?", "seconds": 2},
            *[{"photo": 2, "text": f"{i}번 자리부터 보면", "seconds": 2} for i in range(n)],
            {"photo": 3, "text": last, "seconds": 2}]


def test_last_scene_not_a_sentence_asks_again_then_fails():
    request = _request()
    asked = []

    def ask(prompt, req):
        asked.append(prompt)
        return _answer(_scenes_with_last("밤에 가면 더 반짝이는"))

    with pytest.raises(AIError):
        script.write_script(request, ask)
    assert len(asked) == 2 and "마지막 장면이 문장으로 끝나지 않았어요" in asked[1]
    calls = iter([_answer(_scenes_with_last("밤에 가면 더 반짝이는")), _answer(_scenes_with_last("밤에 가면 더 반짝여요"))])
    result = script.write_script(request, lambda p, r: next(calls))
    assert result.scenes[-1]["text"] == "밤에 가면 더 반짝여요"


def _long_raw(n_long: int):
    """긴 글(26자 넘어 둘로 나뉨)과 짧은 글이 번갈아 나오는 같은 사진 장면 + 첫·끝 장면."""
    long_text = "창가 쪽 자리부터 보면 트리가 반짝이고 안쪽은 조용해요"
    mid = []
    for _ in range(n_long):
        mid += [{"photo": 2, "text": long_text, "seconds": 2}, {"photo": 2, "text": "좋아요", "seconds": 2}]
    return [{"photo": 4, "text": "가 보셨어요?", "seconds": 2}, *mid, {"photo": 3, "text": "또 올게요", "seconds": 2}]


def _check_fit(scenes):
    assert len(scenes) <= 14
    assert all(limits.text_len(scene["text"]) <= 26 for scene in scenes)
    assert limits.ends_sentence(scenes[-1]["text"])


def test_overflow_pieces_are_merged_into_14_scenes():
    for n_long in (5, 6):  # 조각 수 17, 20 안팎(이웃 짧은 조각을 합쳐야 14 안)
        raw = _long_raw(n_long)
        cut = sum(len(limits.split_scene_text(s["text"], 26)) for s in raw)
        assert cut > 14
        scenes = limits.normalize_ai_scenes(raw, 4, "가게", "story")
        _check_fit(scenes)


def test_unmergeable_overflow_fails_with_easy_first_sentence():
    # 서로 다른 사진이라 합칠 수 없고 조각이 14개를 넘는다
    long_text = "창가 쪽 자리부터 보면 트리가 반짝이고 안쪽은 조용해서 이야기하기 좋아요"
    raw = [{"photo": (i % 4) + 1, "text": long_text, "seconds": 2} for i in range(10)]
    raw.append({"photo": 3, "text": "또 올게요", "seconds": 2})
    with pytest.raises(limits.SceneFitError) as error:
        limits.normalize_ai_scenes(raw, 4, "가게", "story")
    assert str(error.value).startswith("대본이 너무 길어요. 글을 줄이거나 다른 스타일로 만들어 보세요.")
    request = _request()
    asked = []

    def ask(prompt, req):
        asked.append(prompt)
        return _answer(raw)

    with pytest.raises(AIError) as failed:
        script.write_script(request, ask)
    assert str(failed.value).startswith("대본이 너무 길어요. 글을 줄이거나 다른 스타일로 만들어 보세요.")
    assert len(asked) == 2 and "개로 나뉨" in asked[1]


def test_story_retry_prompt_gives_numbers():
    text = script.retry_prompt("원래", "문제", "story")
    assert "14개 이하" in text and "26자" in text
    assert "14개" not in script.retry_prompt("원래", "문제", "basic")


def test_story_prompt_asks_one_story_order_and_natural_speech():
    photos = tuple(script.PhotoInfo(position=i) for i in range(1, 5))
    request = script.ScriptRequest(title="t", store_name="앙호두", area="구미", store_info=(), body="b", photos=photos,
                                   style="story")
    prompt = script.build_prompt(request)
    assert "이야기 한 편을 먼저 씁니다" in prompt and "왜 여기 갔는지 → 무엇이 좋았는지" in prompt  # 쓰는 순서 ①②③
    assert "장면 구간으로 나눕니다" in prompt and "소리 내 읽어 본다고 생각하고" in prompt
    assert "같은 연결어미가 연달아 두 번 넘게" in prompt and "~고요" in prompt and "~했고" in prompt
    assert "레이스보" in prompt and "쉬운 말로 풀어" in prompt
    assert "추천 한 문장으로 끝냅니다(질문으로 맺지 않습니다)" in prompt and "자세한 후기는 블로그에서" in prompt
    assert "마침표(.)를 붙입니다" in prompt and "해요체 중심" in prompt
    assert prompt.count('"scenes": [{"photo": 1, "text": "자막"') == 1  # 답 형식 예시 JSON 모양 그대로


def test_story_example_marks_sentence_ends_only_where_sentences_end():
    joined = " ".join(script.STORY_EXAMPLE)
    assert joined.count(".") >= 4 and "!" not in joined
    assert script.STORY_EXAMPLE[-1].endswith("세요.")


def test_story_sentence_end_marks_survive_scenes_and_muse_script():
    from app import muse_spec

    raw = [{"photo": 1, "text": "여기는 / 앙호두인데요.", "seconds": 3},
           {"photo": 2, "text": "소금빵이 / 하루 세 번 / 나온대요.", "seconds": 3},
           {"photo": 3, "text": "겉은 바삭하고", "seconds": 3},
           {"photo": 4, "text": "빵 좋아하시면 / 오전에 가 보세요.", "seconds": 3}]
    scenes = limits.normalize_ai_scenes(raw, 4, "앙호두 · 구미", "story")
    assert [scene["text"] for scene in scenes][-1].endswith("가 보세요.")
    narrations = [" ".join(limits.plain_text(scene["text"]).split()) for scene in scenes]
    assert narrations[0] == "여기는 앙호두인데요." and narrations[1].endswith("나온대요.")
    full, _ = muse_spec.build_script(narrations)
    assert "인데요. 소금빵이" in full and full.endswith("가 보세요.") and "/" not in full  # 부호 남고 표시(/)만 빠짐
    assert limits.ends_sentence("오전에 가 보세요.") and limits.ends_sentence("오전에 가 보세요")
