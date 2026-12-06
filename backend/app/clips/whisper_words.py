"""음성 인식으로 낱말 시간 찾기(따로 띄운 프로세스에서만 실행, app/clips/voice.py가 부른다).

    python -m app.clips.whisper_words <16kHz wav> <모델 이름> <모델 폴더>

표준 출력: {"words": [[글자, 시작, 끝], ...], "peak_mb": 최대 메모리, "seconds": 걸린 시간}.
faster-whisper가 없으면 종료 코드 3(서버 이미지에 아직 없음). 끝나면 프로세스가 사라져 모델 메모리를 모두 돌려준다.
CPU·int8·스레드 2, 언어 ko, 낱말 시간(word_timestamps). 소리를 보내지 않는다(이 PC 안에서만 인식).
"""

import json
import sys
import time


def _samples(path: str):
    """16kHz 모노 16비트 wav(voice.extract_commands가 만든 것) → float32 배열. faster-whisper의 PyAV 디코더를 거치지 않는다
    (PyAV 버전에 따라 디코더가 깨진 일이 있어서, 2026-12-06 시험)."""
    import wave

    import numpy as np

    with wave.open(path, "rb") as source:
        data = source.readframes(source.getnframes())
    return np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0


def main() -> int:
    wav, model_name, root = sys.argv[1], sys.argv[2], sys.argv[3]
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return 3
    started = time.monotonic()
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=2, num_workers=1,
                         download_root=root)
    segments, _ = model.transcribe(_samples(wav), language="ko", word_timestamps=True, beam_size=1, vad_filter=False,
                                   condition_on_previous_text=False)
    words = [[w.word.strip(), round(w.start, 3), round(w.end, 3)]
             for segment in segments for w in (segment.words or []) if w.word.strip()]
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except ImportError:  # Windows
        peak = 0.0
    json.dump({"words": words, "peak_mb": round(peak, 1), "seconds": round(time.monotonic() - started, 2)},
              sys.stdout, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
