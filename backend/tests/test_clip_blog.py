"""클립 8단계: 블로그로 이어지게(12-08 사용자 결정, docs/tasks/clips.md '블로그로 이어지게').

- 해설형 마지막 장면 끝 2초의 작은 '자세한 후기는 블로그에'(effects.blog_tag, 기본 켬)
- 올리기 탭의 네이버 블로그 글 주소(posts.blog_url) 저장과 올릴 곳마다 다른 설명란 블로그 줄
실제 Claude·Codex는 부르지 않는다. ffmpeg가 있으면(Docker 이미지) 실제로 영상을 만들어 본다.
"""

import io
import json
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import models
from app.clips import captions, effects, render, share
from app.clips import scenes as limits
from app.clips.style_story import OUTRO_SECONDS, TOP_BAND, StoryStyle, outro_fade
from app.db import SessionLocal
from app.main import app

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
URL = "https://blog.naver.com/oldcozy/224000000000"


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 160), "plum").save(buf, "JPEG")
    return buf.getvalue()


def _set(model, row_id: int, **fields) -> None:
    with SessionLocal() as session:
        row = session.get(model, row_id)
        for key, value in fields.items():
            setattr(row, key, value)
        session.commit()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _clip(client, style: str = "story") -> dict:
    files = [("photos", (f"{i}.jpg", _jpeg(), "image/jpeg")) for i in range(2)]
    response = client.post("/api/posts", files=files, data={"store_name": "앙호두", "store_address": "경북 구미시 송정동 12-3"})
    post_id = response.json()["id"]
    _set(models.Post, post_id, status=models.DRAFT, title="구미 송정동 빵집 앙호두 | 앙버터", body="버터.\n[사진1]")
    clip = client.post("/api/clips", json={"post_id": post_id, "style": style, "make_script": False}).json()
    scenes = [{"photo": 1, "text": "앙버터가 / ==3,500원==", "seconds": 2}, {"photo": 1, "text": "또 올게요", "seconds": 2}]
    updated = client.patch(f"/api/clips/{clip['id']}", json={"scenes": scenes, "caption": "버터가 두꺼운 앙버터 집"})
    assert updated.status_code == 200, updated.text
    return updated.json()


def _other_user_id() -> int:
    with SessionLocal() as session:
        user = session.scalar(select(models.User).where(models.User.username == "clipother"))
        if user is None:
            user = models.User(username="clipother", display_name="다른 사람", password_hash="")
            session.add(user)
            session.commit()
        return user.id


# ---------- 끝 블로그 안내(effects.blog_tag) ----------

def test_blog_tag_on_by_default_and_kept_with_other_effects():
    assert effects.resolve(None, "story").blog_tag is True
    assert effects.resolve({"caption": "hand"}, "story").blog_tag is True
    off = effects.resolve({"blog_tag": False, "caption": "hand", "preset": "light"}, "story")
    assert off.blog_tag is False and off.caption == "hand" and off.preset == "light"
    assert effects.resolve({"blog_tag": "no"}, "story").blog_tag is True  # 모르는 값은 기본
    assert effects.stored("normal", {}, "none", "hand", False) == {"preset": "normal", "caption": "hand", "blog_tag": False}
    assert "blog_tag" not in effects.stored("normal", {}, "none")
    assert effects.resolve(None, "story").as_dict()["blog_tag"] is True


def test_blog_tag_toggle_through_api_keeps_caption_and_marks_video_old(client):
    clip = _clip(client)
    assert clip["effects"]["blog_tag"] is True
    clip = client.patch(f"/api/clips/{clip['id']}", json={"effects": {"caption": "hand"}}).json()
    _set(models.Clip, clip["id"], status=models.CLIP_DONE, video_path="x.mp4")
    clip = client.patch(f"/api/clips/{clip['id']}", json={"effects": {"blog_tag": False}}).json()
    assert clip["effects"]["blog_tag"] is False and clip["effects"]["caption"] == "hand"
    assert clip["video_stale"] is True  # 다른 효과처럼 '영상이 예전 것'
    clip = client.patch(f"/api/clips/{clip['id']}", json={"effects": {"preset": "light"}}).json()
    assert clip["effects"]["blog_tag"] is False and clip["effects"]["caption"] == "hand"  # 묶음을 바꿔도 남는다
    with SessionLocal() as session:
        assert session.get(models.Clip, clip["id"]).effects == {"preset": "light", "caption": "hand", "blog_tag": False}
    clip = client.patch(f"/api/clips/{clip['id']}", json={"effects": {"blog_tag": True}}).json()
    assert clip["effects"]["blog_tag"] is True


@pytest.mark.parametrize(("seconds", "fade"), [(2.0, 0.3), (0.4, 0.2), (0.0, 0.0)])
def test_outro_fade(seconds, fade):
    assert OUTRO_SECONDS == 2.0
    assert outro_fade(seconds) == pytest.approx(fade)


def _jobs(tmp_path, look, count=3, seconds=4.0):
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (900, 1600), "teal").save(photo)
    jobs = []
    for index in range(count):
        scene = render.SceneInput(photo=photo, text="트리가 / 네 군데", seconds=seconds)
        jobs.append(render.SceneJob(index=index, count=count, scene=scene, photo=photo, start=index * seconds,
                                    total=count * seconds, workdir=tmp_path))
    return jobs


def _graph(cmd: list[str]) -> str:
    return cmd[cmd.index("-filter_complex") + 1]


def test_outro_card_only_on_last_scene_after_narration(tmp_path):
    look = render.Look(style="story", effects=effects.resolve(None, "story"))
    style = StoryStyle(look)
    assert [style.extra_seconds(i, 3) for i in range(3)] == [0.0, 0.0, OUTRO_SECONDS]
    graphs = [_graph(style.segment("ffmpeg", job)) for job in _jobs(tmp_path, look)]
    assert all("[tag]" not in graph for graph in graphs[:-1])
    last = graphs[-1]
    assert "[tag]" in last and "enable='gte(t,4.000)'" in last  # 해설(4초)이 끝난 뒤 카드
    assert "fade=t=in:st=4.000:d=0.300:alpha=1" in last
    assert "trim=end_frame=180" in last  # 4초 + 카드 2초
    assert "between(t,0.000,4.000)" in last or "between(t," in last  # 마지막 덩어리는 카드가 나오면 사라진다
    assert "gte(t,0.000)" not in last  # 카드 뒤까지 자막이 남지 않는다
    assert (tmp_path / "outro-2.png").exists()
    off = render.Look(style="story", effects=effects.resolve({"blog_tag": False}, "story"))
    off_style = StoryStyle(off)
    assert off_style.extra_seconds(2, 3) == 0.0
    off_graph = _graph(off_style.segment("ffmpeg", _jobs(tmp_path, off)[-1]))
    assert "[tag]" not in off_graph and "trim=end_frame=120" in off_graph  # 끄면 예전처럼


def test_old_small_bottom_tag_is_gone(tmp_path):
    look = render.Look(style="story", effects=effects.resolve(None, "story"))
    assert not (tmp_path / "tag-2.png").exists()
    StoryStyle(look).segment("ffmpeg", _jobs(tmp_path, look)[-1])
    assert not list(tmp_path.glob("tag-*.png"))  # 작은 아래쪽 안내 그림은 이제 만들지 않는다(큰 카드 하나만)


INFO = (("주소", "경북 구미시 송정동 12-3"), ("영업시간", "매일 10:00~21:00"), ("전화", "054-123-4567"))


def _story(caption="clean", headline="", **look):
    return StoryStyle(render.Look(style="story", headline=headline, effects=effects.resolve({"caption": caption}, "story"),
                                  **look))


@pytest.mark.parametrize("caption", captions.KEYS)
def test_outro_card_dims_whole_screen_and_stays_inside_safe_area(tmp_path, caption):
    style = _story(caption, store_name="앙호두", area="구미 송정동", store_info=INFO)
    out = tmp_path / "outro.png"
    style.outro_png(out)
    card = Image.open(out)
    assert card.size == (render.WIDTH, render.HEIGHT)
    assert card.getpixel((5, 5)) == (14, 14, 14, 185) and card.getpixel((render.WIDTH - 5, render.HEIGHT - 5))[3] == 185
    box = card.getchannel("A").point(lambda a: 255 if a > 200 else 0).getbbox()  # 글자·상자(어둡게 제외)
    assert box is not None
    assert box[0] >= render.SAFE_LEFT - 8 and box[2] <= render.WIDTH - render.SAFE_LEFT + 80  # 노란 상자 안쪽 여백까지
    assert render.SAFE_TOP <= box[1] and box[3] <= render.HEIGHT - render.SAFE_BOTTOM + 70
    assert abs((box[1] + box[3]) / 2 - render.HEIGHT / 2) < 160  # 안전 영역 가운데쯤


def test_outro_card_uses_shared_info_card_and_no_url(tmp_path):
    """정보형과 같은 공통 함수가 정한 줄(이름·지역·구분선·정보 줄·노란 상자)을 그리고, 블로그 주소는 넣지 않는다."""
    style = _story(store_name="앙호두", area="구미 송정동", store_info=INFO)
    kinds = [item.kind for item in style.end_card_plan().items]
    assert kinds == ["name", "area", "rule", "label", "value", "label", "value", "label", "value", "tag"]
    texts = " ".join(item.text for item in style.end_card_plan().items)
    assert "http" not in texts and "blog.naver" not in texts and limits.OUTRO_TAGLINE in texts


def test_outro_card_without_info_is_name_area_and_tag_only(tmp_path):
    style = _story(store_name="앙호두", area="구미 송정동")
    assert [item.kind for item in style.end_card_plan().items] == ["name", "area", "rule", "tag"]
    style.outro_png(tmp_path / "o.png")


def test_outro_card_overflow_drops_info_rows_then_raises(tmp_path):
    long = tuple((name, "아주 긴 값 " * 40) for name in ("주소", "영업시간", "전화"))
    plan = _story(store_name="앙호두", area="구미", store_info=long).end_card_plan()  # 정보 줄을 줄여서라도 들어간다
    assert plan.items[-1].kind == "tag" and plan.bottom + 64 <= render.HEIGHT - render.SAFE_BOTTOM
    from app.clips import end_card

    with pytest.raises(render.RenderError, match="가게 정보가 너무 길어"):
        end_card.plan(render.Look(style="story", store_name="앙호두"), "", (), shade=(0, 0, 1, 1), region_top=1400,
                      region_bottom=1520)


def test_outro_card_starts_below_the_top_title(tmp_path):
    headline = "천천히 둘러보기 좋은 곳\n청주 트리 카페\n오래 앉기 좋아요"
    with_title = _story("clean", headline, store_name="앙호두", area="구미", store_info=INFO)
    bottom = with_title.title_bottom()
    assert bottom > render.SAFE_TOP + 100
    assert with_title.end_card_plan().items[0].y >= bottom
    assert _story("clean", "", store_name="앙호두").title_bottom() == render.SAFE_TOP


# ---------- 위 고정 제목(해설형도 쇼츠처럼) ----------

def test_empty_headline_draws_no_top_title(tmp_path):
    """예전 해설형 클립(headline 없음)은 프레임이 바뀌지 않는다: 위 제목 그림·겹치기가 없다."""
    look = render.Look(style="story", effects=effects.resolve(None, "story"))
    style = StoryStyle(look)
    assert style.top_png(tmp_path / "top.png") is False and not (tmp_path / "top.png").exists()
    for job in _jobs(tmp_path, look):
        assert "[top]" not in _graph(style.segment("ffmpeg", job))
    assert not list(tmp_path.glob("top-*.png"))


@pytest.mark.parametrize("caption", captions.KEYS)
def test_top_title_same_place_as_shorts(tmp_path, caption):
    from app.clips import style_shorts

    headline = "천천히 둘러보기 좋은 곳\n청주 트리 카페\n오래 앉기 좋아요"
    fx = effects.resolve({"caption": caption}, "story")
    story = StoryStyle(render.Look(style="story", headline=headline, effects=fx))
    shorts = style_shorts.ShortsStyle(render.Look(style="shorts", headline=headline,
                                                  effects=effects.resolve({"caption": caption}, "shorts")))
    top = tmp_path / "top.png"
    assert story.top_png(top) is True
    ref = Image.new("RGBA", (render.WIDTH, render.HEIGHT), (0, 0, 0, 0))
    shorts._top_title(ref)
    assert Image.open(top).tobytes() == ref.crop((0, 0, render.WIDTH, TOP_BAND)).tobytes()
    assert ref.crop((0, TOP_BAND, render.WIDTH, render.HEIGHT)).getchannel("A").getbbox() is None  # 띠 밖에는 아무것도 없다
    for job in _jobs(tmp_path, render.Look(style="story", headline=headline, effects=fx)):
        graph = _graph(story.segment("ffmpeg", job))
        assert "[top]" in graph and graph.index("[top]") > graph.index("c1")  # 자막 위, 장면마다 처음부터 끝까지
        assert "overlay=0:0:shortest=1[otop]" in graph


def test_headline_saved_and_cleaned_for_story(client):
    clip = _clip(client, "story")
    saved = client.patch(f"/api/clips/{clip['id']}", json={"headline": "작은 줄\n큰 줄 하나\n큰 줄 둘"}).json()
    assert saved["headline"] == "작은 줄\n큰 줄 하나\n큰 줄 둘"


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg가 없는 PC(호스트 Python)")
def test_real_render_shows_card_only_after_narration_and_title_all_along(tmp_path):
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (900, 1600), (40, 40, 40)).save(photo)
    scenes = [render.SceneInput(photo=photo, text="트리가 네 군데", seconds=2.0),
              render.SceneInput(photo=photo, text="또 올게요", seconds=3.0)]
    look = render.Look(style="story", headline="작은 줄\n큰 제목", captions=False, effects=effects.resolve(None, "story"))
    result = render.render(scenes, None, tmp_path / "out.mp4", tmp_path / "work", look)
    duration = float(json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(result.path)],
        capture_output=True, text=True, check=True).stdout)["format"]["duration"])
    assert abs(duration - (5.0 + OUTRO_SECONDS)) < 0.2  # 해설 5초 + 끝 카드 2초

    def peak(at: float, top: int, bottom: int) -> int:
        frame = tmp_path / f"f{at}-{top}.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at}", "-i", str(result.path), "-frames:v", "1", str(frame)],
                       check=True)
        return Image.open(frame).convert("L").crop((0, top, render.WIDTH, bottom)).getextrema()[1]

    middle = (render.HEIGHT // 2 - 40, render.HEIGHT // 2 + 40)
    assert peak(2.5, *middle) < 90  # 카드 전: 가운데에 흰 글자 없음
    assert peak(6.3, 700, 1200) > 150  # 카드 안: 가게 정보가 없어도 노란 상자가 가운데쯤에
    assert peak(0.5, 250, 600) > 200 and peak(6.3, 250, 600) > 200  # 위 제목은 처음부터 끝까지


# ---------- 글 주소(posts.blog_url) ----------

@pytest.mark.parametrize("value", [URL, "http://blog.naver.com/a/1", "https://m.blog.naver.com/a/1", "https://naver.me/xYz12",
                                   f"  {URL}  "])
def test_blog_url_accepts_naver_blog(value):
    assert share.clean_blog_url(value) == value.strip()


@pytest.mark.parametrize("value", ["blog.naver.com/a/1", "https://blog.naver.com.evil.com/a", "https://cafe.naver.com/a",
                                   "ftp://blog.naver.com/a", "https://blog.naver.com/a b",
                                   "https://blog.naver.com/" + "a" * 500, "javascript:alert(1)"])
def test_blog_url_rejects_other_addresses(value):
    with pytest.raises(ValueError, match="네이버 블로그 글 주소"):
        share.clean_blog_url(value)


def test_blog_url_saved_on_post_and_shared_by_clips(client):
    clip = _clip(client)
    assert clip["blog_url"] == ""
    response = client.patch(f"/api/clips/{clip['id']}", json={"blog_url": f" {URL} "})
    assert response.status_code == 200, response.text
    assert response.json()["blog_url"] == URL
    assert response.json()["video_stale"] is False  # 영상과 상관없다
    with SessionLocal() as session:
        assert session.get(models.Post, clip["post_id"]).blog_url == URL
    other = client.post("/api/clips", json={"post_id": clip["post_id"], "style": "shorts", "make_script": False}).json()
    assert other["blog_url"] == URL  # 같은 글의 다른 클립에도
    bad = client.patch(f"/api/clips/{clip['id']}", json={"blog_url": "https://example.com/a"})
    assert bad.status_code == 422 and "네이버 블로그 글 주소" in bad.json()["detail"]
    assert client.patch(f"/api/clips/{clip['id']}", json={"blog_url": ""}).json()["blog_url"] == ""  # 지우기
    with SessionLocal() as session:
        assert session.get(models.Post, clip["post_id"]).blog_url == ""


def test_blog_url_only_by_owner(client):
    clip = _clip(client)
    _set(models.Clip, clip["id"], owner_id=_other_user_id())
    assert client.patch(f"/api/clips/{clip['id']}", json={"blog_url": URL}).status_code == 403
    with SessionLocal() as session:
        assert session.get(models.Post, clip["post_id"]).blog_url == ""


# ---------- 설명란(올릴 곳마다) ----------

def test_share_texts_per_place():
    no_url = share.descriptions("요약", "앙호두", "구미", "")
    assert set(no_url) == {"naver", "youtube", "instagram"}
    assert all(text.endswith("\n\n자세한 후기는 블로그에 있어요") for text in no_url.values())  # 주소 없으면 예전 그대로
    assert no_url["naver"] == share.description("요약", "앙호두", "구미")
    texts = share.descriptions("요약", "앙호두", "구미", URL)
    assert texts["naver"] == f"요약\n\n📍앙호두\n📍구미\n\n자세한 후기는 블로그에 있어요\n{URL}"
    for key in ("youtube", "instagram"):  # 설명 링크가 눌리지 않아 주소 대신 프로필 링크 안내
        assert texts[key].endswith("\n\n자세한 후기는 프로필 링크의 블로그에 있어요") and URL not in texts[key]


def test_share_text_keeps_blog_line_and_url_when_long():
    for key, text in share.descriptions("가" * 5000, "앙호두", "구미", URL).items():
        assert len(text) <= share.DESCRIPTION_MAX
        assert text.endswith(URL if key == "naver" else share.PROFILE_LINE)
    assert share.description("가" * 5000, "a", "b").endswith(share.BLOG_LINE)


def test_clip_out_has_share_texts(client):
    clip = _clip(client)
    clip = client.patch(f"/api/clips/{clip['id']}", json={"blog_url": URL}).json()
    assert clip["share_texts"]["naver"].endswith(URL)
    assert clip["share_texts"]["youtube"].endswith(share.PROFILE_LINE)
    assert clip["share_text"].endswith(share.BLOG_LINE)  # 올릴 곳을 모르는 예전 값은 그대로
