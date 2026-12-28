"""장면 그림의 작은 미리보기(이슈 #152): 작게 만들고, 원본을 지울 때 같이 지운다."""

from PIL import Image

from app.shortform import thumbs


def test_small_is_made_once_and_removed_with_original(tmp_path):
    path = tmp_path / "scene-1.png"
    Image.new("RGBA", (1080, 1920), (10, 200, 30, 255)).save(path)
    made = thumbs.small(path)
    assert made == thumbs.of(path) and made.stat().st_size < 100_000
    with Image.open(made) as image:
        assert image.format == "JPEG" and image.width == thumbs.WIDTH
    assert thumbs.small(path) == made and sorted(p.name for p in tmp_path.iterdir()) == ["scene-1.png", "scene-1.png.small.jpg"]
    thumbs.remove(path)
    assert not made.exists()


def test_small_falls_back_for_video_and_broken_file(tmp_path):
    broken = tmp_path / "x.png"
    broken.write_bytes(b"not a picture")
    assert thumbs.small(broken) is None and thumbs.small(tmp_path / "x.mp4") is None
    assert [p.name for p in tmp_path.iterdir()] == ["x.png"]


def test_version_changes_with_the_file():
    assert thumbs.version(3, "a.png") != thumbs.version(3, "b.png")
