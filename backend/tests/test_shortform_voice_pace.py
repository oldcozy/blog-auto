"""목소리 빠르기 맞추기(이슈 #147, app/shortform/pace.py): 느린·빠른·한 장면만 빠른 합성 소리로 길이, 낱말 잘림, 자막 시각을 본다.
합성 소리는 낱말마다 높이가 다른 소리라, 맞춘 뒤 그 시각에 그 높이가 끝까지 남아 있는지로 낱말이 잘리지 않았는지 안다."""

import shutil
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app import worker, models, muse_spec, users
from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.shortform import jobs, pace, voice

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 없음")

TEXTS = ["주유기는 어떻게 가득 찬 걸 알까요?", "손잡이 끝에는 작은 구멍이 하나 있습니다", "기름이 나올 때 이 구멍으로 공기가 같이 빨려 들어가요",
         "기름이 차올라 구멍을 막으면 공기가 끊깁니다", "그 순간 안쪽 막이 움직여 손잡이가 탁 풀립니다"]
SR = 48000


def _tone(hz: float, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    ramp = np.minimum(1, np.minimum(t, seconds - t) / 0.01)
    return 0.3 * np.sin(2 * np.pi * hz * t) * ramp


def _speak(path: Path, rates: list[float], gap: float = 0.6, noise: float = 0.0005):
    """장면마다 초당 rates 음절로 읽은 소리(낱말 사이 0.05초, 장면 사이 gap). (낱말 시각 [[글자, 시작, 끝]], 낱말 높이, 길이)."""
    parts, words, pitches, at = [np.zeros(int(0.3 * SR))], [], [], 0.3
    for text, rate in zip(TEXTS, rates):
        for word in text.split():
            length, hz = muse_spec.reading_syllables(word) / rate, 220 + 40 * (len(words) % 12)
            parts += [_tone(hz, length), np.zeros(int(0.05 * SR))]
            words.append([word, round(at, 3), round(at + length, 3)])
            pitches.append(hz)
            at += int(length * SR) / SR + 0.05
        parts.append(np.zeros(int(gap * SR)))
        at += gap
    sound = np.concatenate(parts)
    sound = sound + np.random.default_rng(1).normal(0, noise, len(sound))
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1), out.setsampwidth(2), out.setframerate(SR)
        out.writeframes((sound * 32767).astype(np.int16).tobytes())
    return words, pitches, len(sound) / SR


def _heard_length(sound: np.ndarray, hz: float, start: float, end: float) -> tuple[float, float]:
    """[start, end] 둘레에서 그 높이가 들리는 길이와, 가장 센 높이(Hz)."""
    low, high = max(int((start - 0.1) * SR), 0), int((end + 0.1) * SR)
    mono = sound[low:high].astype(float).mean(axis=1)
    t = np.arange(len(mono)) / SR
    size = SR // 50
    base = np.abs(np.convolve(mono * np.exp(-2j * np.pi * hz * t), np.ones(size) / size, "same"))
    middle = mono[len(mono) // 4: -len(mono) // 4]
    spectrum = np.abs(np.fft.rfft(middle * np.hanning(len(middle)), SR))
    return float((base > base.max() * 0.5).sum()) / SR, float(spectrum.argmax())


def _fit(tmp_path, rates, speed="normal", **extra):
    words, pitches, seconds = _speak(tmp_path / "raw.wav", rates, **extra)
    made = pace.fit(tmp_path / "raw.wav", tmp_path / "out.m4a", TEXTS, words, speed)
    return words, pitches, seconds, made, pace.read(tmp_path / "out.m4a")


def _rate(seconds: float) -> float:
    return sum(muse_spec.reading_syllables(t) for t in TEXTS) / seconds


def _nothing_cut(words, pitches, made, sound, tempos):
    for (text, start, end), (_, new_start, new_end), hz, tempo in zip(words, made.words, pitches, tempos):
        wanted = (end - start) / tempo
        assert new_end - new_start == pytest.approx(wanted, abs=0.03), text
        length, heard = _heard_length(sound, hz, new_start, new_end)
        assert length == pytest.approx(wanted, abs=0.06), text  # 앞뒤가 잘리지 않았다
        assert heard == pytest.approx(hz, abs=6), text  # 높낮이는 그대로


def test_slow_voice_reaches_the_target(tmp_path):
    words, pitches, seconds, made, sound = _fit(tmp_path, [5.6] * 5, gap=0.8)
    assert _rate(seconds) < 4.6
    assert _rate(made.seconds) == pytest.approx(5.5, abs=0.15) and made.info["rate"] == pytest.approx(5.5, abs=0.15)
    assert 1.0 < made.info["tempo"] <= 1.3 and made.info["scenes"] == {}
    assert len(sound) / SR == pytest.approx(made.seconds, abs=0.05)
    _nothing_cut(words, pitches, made, sound, [made.info["tempo"]] * len(words))


def test_very_slow_and_very_fast_voices_stop_at_the_limits(tmp_path):
    *_, slow, _ = _fit(tmp_path, [3.0] * 5)
    assert slow.info["tempo"] == 1.3 and slow.info["limited"] == "fast"
    words, pitches, seconds, fast, sound = _fit(tmp_path, [9.0] * 5, gap=0.3)
    assert fast.info["tempo"] == 0.9 and fast.seconds > seconds
    _nothing_cut(words, pitches, fast, sound, [0.9] * len(words))


def test_only_the_fast_scene_is_slowed(tmp_path):
    words, pitches, _, made, sound = _fit(tmp_path, [5.5, 5.5, 5.5, 8.5, 5.5])
    assert list(made.info["scenes"]) == ["3"] and made.info["scenes"]["3"] == 0.85
    owner = [i for i, text in enumerate(TEXTS) for _ in text.split()]
    _nothing_cut(words, pitches, made, sound, [made.info["tempo"] * (0.85 if i == 3 else 1) for i in owner])


def test_long_pauses_shrink_and_short_ones_stay(tmp_path):
    *_, made, _ = _fit(tmp_path, [6.5] * 5, gap=1.5)
    counts = np.cumsum([len(t.split()) for t in TEXTS])
    pauses = [made.words[i][1] - made.words[i - 1][2] for i in counts[:-1]]
    assert all(0.25 <= pause <= 0.55 for pause in pauses), pauses
    assert made.words[0][1] <= 0.2 and made.seconds - made.words[-1][2] <= 0.4
    *_, short, _ = _fit(tmp_path, [6.5] * 5, gap=0.15)
    assert short.words[counts[0]][1] - short.words[counts[0] - 1][2] < 0.3  # 짧은 쉼은 늘리지 않는다


def test_wrong_word_times_do_not_cut_speech(tmp_path):
    """인식 시각이 0.2초 어긋나도 쉬는 자리는 소리로 찾으니 낱말이 잘리지 않는다."""
    words, _, _ = _speak(tmp_path / "raw.wav", [5.0] * 5, gap=0.9)
    sound = pace.read(tmp_path / "raw.wav")
    pieces, _ = pace.plan(TEXTS, [[t, s + 0.2, e + 0.2] for t, s, e in words], sound, "normal")
    for _, start, end in words:
        assert any(p.start <= start * SR + 240 and end * SR - 240 <= p.end for p in pieces) or sum(
            max(0, min(p.end, end * SR) - max(p.start, start * SR)) for p in pieces) >= (end - start) * SR - 480


def test_captions_and_scenes_follow_the_new_times(tmp_path):
    *_, made, sound = _fit(tmp_path, [4.6] * 5, gap=1.0)
    timing = voice.timing([{"text": t} for t in TEXTS], made.words, made.seconds)
    assert timing.matched == 1.0 and sum(timing.seconds) == pytest.approx(made.seconds, abs=0.8)
    counts = np.cumsum([0, *[len(t.split()) for t in TEXTS]])
    starts = np.cumsum([0, *timing.seconds])
    for index in range(1, len(TEXTS)):
        first = made.words[counts[index]][1]
        assert starts[index] == pytest.approx(first, abs=0.15)
        assert np.abs(sound[int((first + 0.05) * SR):int((first + 0.1) * SR)]).max() > 3000  # 그 시각에 정말 말이 있다


def test_speeds_are_ordered_and_other_words_only_scale(tmp_path):
    lengths = [_fit(tmp_path, [6.2] * 5, speed)[3].seconds for speed in ("slow", "normal", "fast")]
    assert lengths[0] > lengths[1] > lengths[2]
    _speak(tmp_path / "raw.wav", [6.2] * 5)
    other = pace.fit(tmp_path / "raw.wav", tmp_path / "o.m4a", TEXTS, [["전혀", 0.3, 1.0], ["다른말", 1.2, 2.0]], "normal")
    assert other.info["tempo"] == 1.0 and "note" in other.info
    unknown = pace.fit(tmp_path / "raw.wav", tmp_path / "u.m4a", TEXTS, None, "normal")  # 인식기가 없어도 전체는 맞춘다
    assert unknown.words is None and _rate(unknown.seconds) == pytest.approx(5.5, abs=0.2)


def test_music_under_the_voice_only_gets_one_tempo(tmp_path):
    words, _, seconds = _speak(tmp_path / "raw.wav", [4.5] * 5)
    pieces, info = pace.plan(TEXTS, words, pace.read(tmp_path / "raw.wav"), "normal", steady=True)
    assert len(pieces) == 1 and pieces[0].end == pytest.approx(seconds * SR, abs=10)


def test_silence_is_refused(tmp_path):
    with wave.open(str(tmp_path / "z.wav"), "wb") as out:
        out.setnchannels(1), out.setsampwidth(2), out.setframerate(SR)
        out.writeframes(bytes(SR * 4))
    with pytest.raises(pace.PaceError):
        pace.fit(tmp_path / "z.wav", tmp_path / "o.m4a", TEXTS, None, "normal")
    assert not (tmp_path / "o.m4a").exists()


# ---------- 화면의 단추 ----------

@pytest.fixture
def episode():
    def wipe():
        with SessionLocal() as session:
            session.execute(delete(models.ShortformAsset))
            session.execute(delete(models.Shortform))
            session.commit()
        shutil.rmtree(Path(get_settings().upload_dir) / "shortforms", ignore_errors=True)

    wipe()
    with SessionLocal() as session:
        sf = models.Shortform(owner_id=users.local_user(session).id, status=models.SF_VOICE_WAIT, topic="주제", title="제목", seed="주제", target_seconds=55,
                              scenes=[{"n": n, "text": t, "seconds": 3.0} for n, t in enumerate(TEXTS, start=1)], topic_approved_at=models._now(),
                              script_approved_at=models._now(), options={})
        session.add(sf)
        session.flush()
        folder = jobs.shortform_dir(sf.id) / voice.FOLDER
        folder.mkdir(parents=True)
        words, _, seconds = _speak(folder / "old.wav", [6.2] * 5, gap=0.9)
        sf.voice_path, sf.voice_seconds, sf.voice_words = jobs._relative(folder / "old.wav"), seconds, words
        sf.options = {"voice": {"mode": "upload", "name": "내 목소리"}}
        session.commit()
        found = sf.id
    yield found
    wipe()


def _row(sf_id):
    with SessionLocal() as session:
        sf = session.get(models.Shortform, sf_id)
        session.expunge(sf)
        return sf


def test_buttons_always_start_from_the_original(episode):
    folder = jobs.shortform_dir(episode) / voice.FOLDER
    raw = _row(episode)
    with TestClient(app) as client:
        shown = client.get(f"/api/shortforms/{episode}").json()["voice_pace"]
        assert shown == {"made": None}  # 예전에 꽂은 목소리는 [영상 만들기] 전에는 바꾸지 않는다. 고르는 값도 없다(#153)
        seen = {}
        for speed in ("fast", "slow", "normal", "fast"):
            out = client.post(f"/api/shortforms/{episode}/voice/pace", json={"speed": speed})
            assert out.status_code == 200, out.text
            body = out.json()
            assert body["voice_pace"]["made"]["speed"] == speed and "raw" not in body["options"]["voice"]
            assert client.get(f"/api/shortforms/{episode}/voice/file").status_code == 200  # 바로 들어 볼 수 있다
            assert seen.setdefault(speed, body["voice_seconds"]) == body["voice_seconds"]  # 되풀이해도 같은 결과
            now = _row(episode)
            assert now.options["voice"]["raw"]["path"] == raw.voice_path and (folder / "old.wav").is_file()
            assert len(list(folder.iterdir())) == 2  # 원본과 지금 것만
            assert sum(s["seconds"] for s in now.scenes) == pytest.approx(now.voice_seconds, abs=0.8)
        assert seen["fast"] < seen["normal"] < seen["slow"]
        assert client.delete(f"/api/shortforms/{episode}/voice").status_code == 200
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize("picked", ["slow", "fast"])
def test_next_render_brings_an_old_slow_or_fast_voice_to_normal(episode, picked):
    """#153: 빠르기 고르기를 없앴다. 예전에 느리게·빠르게 맞춘 편도 다음 [영상 만들기]는 원본에서 보통으로 다시 맞춘다."""
    folder = jobs.shortform_dir(episode) / voice.FOLDER
    original = _row(episode).voice_path
    with TestClient(app) as client:
        old = client.post(f"/api/shortforms/{episode}/voice/pace", json={"speed": picked}).json()
        old_path = _row(episode).voice_path
        with SessionLocal() as session:
            session.get(models.Shortform, episode).status = models.SF_VOICE_QUEUED
            session.commit()
        assert worker.process_shortform() is True
        now = _row(episode)
        options = now.options["voice"]
        assert options["pace"]["speed"] == "normal" and options["raw"]["path"] == original
        assert now.voice_path != old_path and now.voice_seconds != old["voice_seconds"]
        root = Path(get_settings().upload_dir)
        assert not (root / old_path).exists() and len(list(folder.iterdir())) == 2  # 원본과 지금 것만
        # 예전에 올린 파일이 있는 편: 듣기와 빼기는 그대로 된다
        assert client.get(f"/api/shortforms/{episode}/voice/file").status_code == 200
        with SessionLocal() as session:
            session.get(models.Shortform, episode).status = models.SF_VOICE_WAIT
            session.commit()
        assert client.delete(f"/api/shortforms/{episode}/voice").status_code == 200
    assert list(folder.iterdir()) == []


def _queue_voice(sf_id) -> None:
    with SessionLocal() as session:
        session.get(models.Shortform, sf_id).status = models.SF_VOICE_QUEUED
        session.commit()


def test_normal_muse_voice_is_not_adjusted_again(episode, monkeypatch):
    """#152: 이미 보통으로 맞춘 뮤즈 목소리는 [영상 만들기]가 다시 맞추지 않는다."""
    with TestClient(app) as client:
        client.post(f"/api/shortforms/{episode}/voice/pace", json={"speed": "normal"})
    with SessionLocal() as session:
        sf = session.get(models.Shortform, episode)
        sf.options = {**sf.options, "voice": {**sf.options["voice"], "muse_request_id": 1}}
        session.commit()
    before = _row(episode).voice_path
    monkeypatch.setattr(pace, "make", lambda *a, **k: pytest.fail("다시 맞춤"))
    _queue_voice(episode)
    assert worker.process_shortform() is True
    now = _row(episode)
    assert now.voice_path == before and now.options["voice"]["pace"]["speed"] == "normal"


def test_failed_pace_is_said_as_it_is(episode, monkeypatch):
    """#152: 맞추지 못한 목소리는 영상 뒤에 "맞춰요"라고 하지 않는다."""
    def broken(*args, **kwargs):
        raise pace.PaceError("고장")

    monkeypatch.setattr(pace, "make", broken)
    before = _row(episode).voice_path
    _queue_voice(episode)
    assert worker.process_shortform() is True
    now = _row(episode)
    assert now.voice_path == before and now.options["voice"]["pace"] == {"failed": True}


def test_finished_video_has_to_be_made_again(episode):
    with SessionLocal() as session:
        session.get(models.Shortform, episode).status = models.SF_FINAL_REVIEW
        session.commit()
    with TestClient(app) as client:
        assert client.post(f"/api/shortforms/{episode}/voice/pace", json={"speed": "fast"}).json()["status"] == models.SF_VOICE_WAIT
        for status in (models.SF_RENDERING, models.SF_APPROVED):
            with SessionLocal() as session:
                session.get(models.Shortform, episode).status = status
                session.commit()
            assert client.post(f"/api/shortforms/{episode}/voice/pace", json={"speed": "slow"}).status_code == 409


def test_previous_script_keeps_its_voice_files(episode):
    """이전 대본(#142)이 같은 목소리를 쓰면 빠르기를 바꿔도 그 소리를 지우지 않고, 이전 대본을 버릴 때 원본까지 함께 지운다."""
    from app.shortform import kept, rewrite

    def drop(sf):
        found = kept.previous(sf)
        kept.put(sf, rewrite.PREVIOUS_KEY, None)
        return kept.unused(sf, rewrite.drop_parked(sf, found))

    with TestClient(app) as client:
        client.post(f"/api/shortforms/{episode}/voice/pace", json={"speed": "normal"})
        with SessionLocal() as session:
            sf = session.get(models.Shortform, episode)
            shared, raw = sf.voice_path, sf.options["voice"]["raw"]["path"]
            sf.options = {**sf.options, rewrite.PREVIOUS_KEY: {"scenes": sf.scenes, "voice": rewrite.voice_now(sf)}}
            session.commit()
        client.post(f"/api/shortforms/{episode}/voice/pace", json={"speed": "fast"})
    root = Path(get_settings().upload_dir)
    assert (root / shared).is_file() and (root / raw).is_file()
    with SessionLocal() as session:
        sf = session.get(models.Shortform, episode)
        assert drop(sf) == [shared]  # 원본은 지금 목소리가 아직 쓴다
        sf.options = {**sf.options, rewrite.PREVIOUS_KEY: {"scenes": sf.scenes, "voice": rewrite.voice_now(sf)}}
        rewrite.clear_voice(sf)
        assert raw in drop(sf)
        session.rollback()


def test_failure_keeps_the_voice(episode, monkeypatch):
    before = _row(episode)

    def broken(*args, **kwargs):
        raise pace.PaceError("고장")

    monkeypatch.setattr(pace, "fit", broken)
    with TestClient(app) as client:
        assert client.post(f"/api/shortforms/{episode}/voice/pace", json={"speed": "fast"}).status_code == 502
    after = _row(episode)
    assert after.voice_path == before.voice_path and after.options == before.options
