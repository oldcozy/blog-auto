"""기준 그림 테스트: 카드뉴스와 대표 이미지가 저장해 둔 기준 그림과 같은지 본다(리팩토링 안전망).

그림을 줄인 흑백(카드 72×90, 대표 이미지 90×90)으로 만들어 `tests/baselines/<환경 키>/*.png`와 비교한다.
같은 환경에서는 똑같이 나오지만 Pillow 판이 바뀌면 값이 한두 단계 달라질 수 있어 작은 차이(MAX_DIFF, MEAN_DIFF)는 넘긴다.
글자가 1픽셀만 옮겨져도 줄인 그림에서는 20단계쯤 달라지므로 잡힌다. "한 픽셀도 같다"까지 볼 때는 고치기 전후의
JPEG 바이트를 직접 비교한다(이 테스트는 그 정도로 엄격하지 않다).

환경 키는 실제로 쓰이는 글꼴 파일들의 해시와 글자 배치 엔진(raqm 여부)으로 만든다. 글꼴이 다르면 그림이 아예 다르기 때문이다.
- 이 환경의 기준 폴더가 없으면 건너뛴다(회사 PC Windows 등). `RENDER_BASELINE=require`면 건너뛰지 않고 실패한다.
- 지금 있는 기준 셋(폴더 안 env.json의 label): docker = Docker 이미지(fonts-nanum + 꾸밈 글꼴 5종),
  ci = ubuntu 24.04 + fonts-nanum만(GitHub 서버와 같은 글꼴), ci-raqm = 거기에 libfribidi0가 있어 Pillow가 raqm으로
  글자를 놓는 경우. GitHub 서버에 libfribidi0가 있는지는 확인하지 못해 둘 다 두었다(아래 ci 명령의 apt-get에
  libfribidi0를 더하면 ci-raqm이 된다).

기준 그림 다시 만들기(일부러 그림을 바꿨을 때만. 바뀐 PNG를 눈으로 확인하고 커밋한다):
  Docker 이미지(저장소 맨 위에서, Git Bash는 앞에 MSYS_NO_PATHCONV=1):
    docker run --rm -e RENDER_BASELINE=write -e RENDER_BASELINE_LABEL=docker -v "$PWD/backend:/app" -w /app blog-auto-backend \
      sh -c "pip install -q -r requirements-dev.txt >/dev/null 2>&1; python -m pytest tests/test_render_baseline.py -q -p no:cacheprovider"
  GitHub 서버와 같은 환경(ubuntu 24.04 + fonts-nanum, 꾸밈 글꼴 없음):
    docker run --rm -e RENDER_BASELINE=write -e RENDER_BASELINE_LABEL=ci -v "$PWD/backend:/app" -w /app ubuntu:24.04 sh -c \
      "apt-get update -qq && apt-get install -y -qq --no-install-recommends fonts-nanum python3-venv >/dev/null \
       && python3 -m venv /venv && /venv/bin/pip install -q -r requirements-dev.txt \
       && /venv/bin/python -m pytest tests/test_render_baseline.py -q -p no:cacheprovider"
  새 환경이면 새 폴더가 생긴다. 쓰지 않게 된 환경의 폴더는 지운다.
"""

import hashlib
import io
import json
import os
from pathlib import Path

import PIL
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageStat, features

from app import cards, cover
from app.cards import CardDeck, CardStore, render_cards

BASELINES = Path(__file__).parent / "baselines"
MODE = os.environ.get("RENDER_BASELINE", "")  # write: 기준을 새로 만든다 / require: 기준이 없으면 실패
MAX_DIFF = 8  # 줄인 그림에서 한 점이 달라져도 되는 최대 밝기 차(0~255)
MEAN_DIFF = 0.5  # 그림 전체 평균 밝기 차

CARD_CASES = [(style, seed, count) for style in cards.STYLES for seed, count in ((1, 1), (2, 1), (3, 1), (1, 8), (2, 8))]
COVER_CASES = [(1, 7), (4, 8)]  # (사진 수, seed). 스타일 15종을 한 장에 이어 붙인다


def _environment() -> tuple[str, dict] | None:
    try:
        used = {*cards._fonts("").values(), *cover.decor_fonts(cover.find_font("")).values()}
    except cover.CoverFontError:
        return None
    fonts = {Path(path).name: hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12] for path in sorted(used)}
    info = {"fonts": fonts, "raqm": bool(features.check("raqm"))}
    key = hashlib.sha256(json.dumps(info, sort_keys=True).encode()).hexdigest()[:10]
    return key, info


@pytest.fixture(scope="module")
def baseline_dir() -> Path:
    env = _environment()
    if env is None:
        pytest.skip("한글 글꼴이 없어 기준 그림과 비교할 수 없음")
    key, info = env
    folder = BASELINES / key
    if MODE == "write":
        folder.mkdir(parents=True, exist_ok=True)
        note = {"label": os.environ.get("RENDER_BASELINE_LABEL", ""), **info, "pillow": PIL.__version__,
                "freetype": features.version("freetype2")}
        (folder / "env.json").write_text(json.dumps(note, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif not folder.is_dir():
        message = f"이 환경(글꼴 키 {key})의 기준 그림이 없음: {sorted(info['fonts'])}, raqm={info['raqm']}"
        if MODE == "require":
            pytest.fail(message)
        pytest.skip(message)
    return folder


@pytest.fixture(scope="module")
def photos(tmp_path_factory) -> list[Path]:
    return make_photos(tmp_path_factory.mktemp("baseline-photos"))


def make_photos(folder: Path) -> list[Path]:
    """무늬가 있는 시험 사진 8장(가로·세로 섞음, 한 장은 줄이기 한도보다 큼). 단색이면 자르는 위치가 바뀌어도 모른다."""
    down, radial = Image.linear_gradient("L"), Image.radial_gradient("L")
    across = down.transpose(Image.Transpose.ROTATE_90)
    orders = [(down, radial, across), (radial, across, down), (across, down, radial), (down, across, radial),
              (radial, down, across), (across, radial, down), (down, down, radial), (radial, radial, across)]
    sizes = [(900, 1200), (1200, 900), (2400, 1800), (800, 800), (1000, 1500), (1500, 1000), (700, 1100), (1280, 960)]
    paths = []
    for index, (bands, size) in enumerate(zip(orders, sizes)):
        image = Image.merge("RGB", bands).resize(size, Image.Resampling.BICUBIC)
        draw = ImageDraw.Draw(image)
        w, h = size
        tone = (40 * index % 256, 255 - 30 * index, 90 + 20 * index)
        draw.ellipse((w * 0.1, h * 0.15, w * 0.45, h * 0.5), fill=tone)
        draw.rectangle((w * 0.55, h * 0.6, w * 0.9, h * 0.85), fill=tone[::-1])
        draw.line((0, h * 0.3, w, h * 0.7), fill=(255, 255, 255), width=max(6, w // 60))
        path = folder / f"{index}.png"
        image.save(path, compress_level=1)
        paths.append(path)
    return paths


def _deck(photos: list[Path], count: int, seed: int) -> CardDeck:
    names = ["앙호두", "성수 베이커리 브레드랩", "할머니손칼국수 본점", "금오천 디저트 하우스 (가상의 긴 이름 시험)",
             "카페 온도", "라멘 히토리", "을지로 노포 국수집", "The Bread Lab"]
    stores = []
    for i in range(count):
        extra = [photos[(i + k + 1) % len(photos)] for k in range(i % 4)]
        stores.append(CardStore(
            photos[i % len(photos)], names[i], "구미시 송정동" if i % 3 else "서울 성동구 성수동", rating=i % 6,
            line="앙버터는 따로 주문해요 🍞" if i % 2 else "줄이 길어도 **기다릴 만한** 곳, 소금빵이 금방 나가요",
            menu="고구마 · 앙버터" if i % 2 == 0 else "", post_id=i + 1, extra_photos=extra,
            menu_labels=["소금빵", "앙버터", "라테"][:len(extra)]))
    return CardDeck(title="구미 디저트 맛집 모음", stores=stores, kicker="구미 송정동", subtitle="주말에 들르기 좋은 곳",
                    outro_line="자세한 후기는 블로그에서", handle="@sseobom" if seed != 2 else "",
                    issue="3" if seed != 1 else "", accent=(200, 80, 60) if seed == 3 else None)


def _sheet(jpegs: list[bytes], factor: int) -> Image.Image:
    """그림들을 흑백으로 1/factor 줄여 가로로 이어 붙인다."""
    tiles = [Image.open(io.BytesIO(data)).convert("L").reduce(factor) for data in jpegs]
    sheet = Image.new("L", (sum(tile.width for tile in tiles), max(tile.height for tile in tiles)))
    x = 0
    for tile in tiles:
        sheet.paste(tile, (x, 0))
        x += tile.width
    return sheet


def _compare(folder: Path, name: str, sheet: Image.Image, tmp_path: Path) -> None:
    target = folder / f"{name}.png"
    if MODE == "write":
        sheet.save(target, optimize=True)
        return
    assert target.is_file(), f"기준 그림 {target.name}이 없음. 이 파일 맨 위의 명령으로 다시 만든다"
    with Image.open(target) as opened:
        expected = opened.convert("L")
    actual = tmp_path / f"{name}.png"
    sheet.save(actual)
    assert sheet.size == expected.size, f"{name}: 그림 수나 크기가 달라짐 {expected.size} → {sheet.size} (지금 그림: {actual})"
    diff = ImageChops.difference(sheet, expected)
    worst, mean = diff.getextrema()[1], ImageStat.Stat(diff).mean[0]
    assert worst <= MAX_DIFF and mean <= MEAN_DIFF, (
        f"{name}: 기준 그림과 다름(가장 큰 차 {worst}, 평균 차 {mean:.2f}). 지금 그림: {actual} / 기준: {target}")


@pytest.mark.parametrize("style,seed,count", CARD_CASES)  # 27개 전부 컨테이너에서 약 13초라 slow 표시는 안 한다
def test_cards_match_baseline(baseline_dir, photos, tmp_path, style, seed, count):
    images, used = render_cards(_deck(photos, count, seed), style=style, seed=seed)
    assert used == style and len(images) == count + 2
    _compare(baseline_dir, f"cards-{style}-s{seed}-n{count}", _sheet([data for _, data in images], 15), tmp_path)


@pytest.mark.parametrize("count,seed", COVER_CASES)
def test_covers_match_baseline(baseline_dir, photos, tmp_path, count, seed):
    jpegs = [cover.render_cover(photos[:count], "성수 베이커리 브레드랩", "소금빵이 맛있는 집", style=style, seed=seed).data
             for style in cover.STYLES]
    _compare(baseline_dir, f"covers-p{count}", _sheet(jpegs, 10), tmp_path)
