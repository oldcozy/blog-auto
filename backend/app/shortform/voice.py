"""숏폼 목소리(이슈 #4, 설계 3-2 '다시 쓸 것'·3-4 voice_*). 클립 목소리 코드(app/clips/voice.py)를 함수째 부르고 고치지 않는다.

1. 사용자가 직접 녹음하거나 뮤즈에 부탁한 목소리 파일을 올린다(숏폼당 하나, `save`). 원본은 업로드 폴더의
   shortforms/<id>/voice/src-<uuid>.<확장자>에 두고 options["voice"]["source"]에 적는다(처리 대기).
2. [영상 만들기] → 워커 목소리 걸음(jobs.VoiceStep)이 클립 `process`로 소리를 뽑고(m4a) faster-whisper로 낱말 시간을 찾는다.
   인식은 클립처럼 **따로 띄운 파이썬 프로세스**(app/clips/whisper_words.py)라 끝나면 모델 메모리를 모두 돌려준다(워커 1GB 안).
   뽑은 소리는 voice_path, 인식 낱말은 voice_words([[글자, 시작, 끝]], 클립과 같은 꼴), 원본은 지운다.
3. 지금 장면 대본과 인식 낱말을 클립 `align`으로 맞춰 장면마다 scenes[i]["seconds"]를 목소리에 맞춘다(`timing`).
   맞춘 글자가 적거나 인식기가 없으면 목소리 길이를 장면 글자(음절) 비율로 나눈다(approx).
   영상 만들기(이슈 #5)는 `timing(sf.scenes, voice_words, voice_seconds)`로 자막 덩어리 시간까지 같은 값을 다시 얻는다.
4. 녹음이 대본과 많이 다르면(인식은 됐는데 맞춘 대본 글자 비율이 WARN_BELOW 밑) 한 번 멈추고 경고한다(`mismatch`).
   다시 [영상 만들기]를 누르면 그 목소리로 그대로 만든다.
5. 목소리 없이(자막만): 장면 길이는 글자(음절) 수로 읽는 시간(`paced_seconds`, 클립 해설형 속도).
"""

import uuid
from pathlib import Path

from app.clips import scenes as clip_scenes
from app.clips import voice as clip_voice
from app.config import get_settings
from app.shortform import limits

VoiceError = clip_voice.VoiceError
VoiceResult = clip_voice.VoiceResult
Timing = clip_voice.Timing
VOICE_EXTENSIONS = clip_voice.VOICE_EXTENSIONS
MAX_MB = clip_voice.MAX_MB
FOLDER = "voice"  # shortforms/<id>/voice/
# 맞춘 대본 글자 비율이 이보다 낮으면 경고(인식이 된 경우만). 클립은 0.4 밑이면 대략 맞춤으로 바꾸기만 한다(clip_voice.MATCH_MIN).
# 대본대로 또박또박 읽은 녹음은 거의 다 맞는다(클립 시험 기준 0.95 넘음). 0.4~0.6은 맞추기는 하지만 빠진 낱말 사이를 짐작으로 채운다
WARN_BELOW = 0.6
# 소리를 뽑는 길이 상한(초). 뮤즈 결과 받기(muse_results.MAX_SECONDS)와 같은 값: 클립 값(90초)을 쓰면 받아 준 목소리의 끝이
# 말없이 잘린다(#122). 60초를 넘으면 알림만 남긴다(length_note)
MAX_SECONDS = 120.0
LENGTH_SLACK = 1.0  # 목소리가 TOTAL_MAX + 이만큼 넘으면 알림(멈추지는 않는다)
MEDIA_TYPES = {".m4a": "audio/mp4", ".mp4": "audio/mp4", ".wav": "audio/wav", ".mp3": "audio/mpeg"}


def save(stream, original_name: str, folder: Path, root: Path, max_bytes: int) -> tuple[str, int]:
    """올린 목소리 파일을 원본 그대로 folder에 저장하고 (업로드 폴더 기준 경로, 크기). 클립 `save`와 같은 검사
    (확장자, 크기, 빈 파일, 앞 16바이트 형식). 실패하면 쓰던 파일을 지우고 VoiceError(status 415·413·400)."""
    ext = Path(original_name or "").suffix.lower()
    if ext not in VOICE_EXTENSIONS:
        raise VoiceError("목소리는 mp4·mov 영상이나 m4a·mp3·wav 소리 파일로 올려 주세요.", 415)
    target = folder / f"src-{uuid.uuid4().hex}{ext}"
    target.parent.mkdir(parents=True, exist_ok=True)
    size, head = 0, b""
    try:
        with open(target, "wb") as out:
            while chunk := stream.read(clip_voice.CHUNK):
                if len(head) < 16:
                    head += chunk[: 16 - len(head)]
                size += len(chunk)
                if size > max_bytes:
                    raise VoiceError(f"파일 하나는 {max_bytes // (1024 * 1024)}MB까지 올릴 수 있어요.", 413)
                out.write(chunk)
        if size == 0:
            raise VoiceError("빈 파일이에요.")
        if not clip_voice.looks_like(ext, head):
            raise VoiceError("소리 파일이 아니거나 이름과 형식이 달라요.", 415)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target.relative_to(root).as_posix(), size


# 클립 process가 '올린 파일 탓'으로 내는 문구(소리 스트림이 없거나 읽을 수 없어 ffmpeg가 뽑지 못함). 클립 코드는 고치지 않으므로
# 문구로 가른다. 이 문구가 아닌 VoiceError(서버에 ffmpeg 없음, 처리 시간 초과 등)는 서버 탓으로 보고 원본을 둔다(#84)
USER_FAULT_MARK = "소리를 뽑지 못했어요"


def user_file_fault(exc: Exception) -> bool:
    """올린 목소리 파일 탓의 실패인지(그러면 원본을 지우고 다시 올리게 한다). 모르면 False(원본을 둔다)."""
    return isinstance(exc, VoiceError) and USER_FAULT_MARK in str(exc)


def output_for(source: str) -> str:
    """올린 원본(…/src-<uuid>.ext)에서 뽑은 소리를 둘 자리(…/voice-<uuid>.m4a). 같은 원본을 다시 처리하면 덮어쓴다."""
    path = Path(source)
    return path.with_name(f"voice-{path.stem.removeprefix('src-')}.m4a").as_posix()


def process(src: Path, m4a: Path) -> VoiceResult:
    """소리 뽑기(ffmpeg) → 인식(별도 프로세스). 클립 함수 그대로, 시간 한도도 클립 설정(clip_voice_timeout_seconds)."""
    return clip_voice.process(src, m4a, get_settings().clip_voice_timeout_seconds, MAX_SECONDS)


def texts(scenes: list[dict] | None) -> list[str]:
    return [str(scene.get("text") or "") for scene in scenes or []]


def timing(scenes: list[dict] | None, words: list | None, voice_seconds: float) -> Timing:
    """장면 대본과 인식 낱말 → 장면 길이·자막 덩어리 시간(클립 `align`). 영상 만들기(#5)도 이것을 부른다."""
    return clip_voice.align(texts(scenes), words, float(voice_seconds or 0))


def paced_seconds(scenes: list[dict] | None) -> list[float]:
    """목소리 없이 만들 때 장면 길이: 장면 글을 읽는 시간(음절 수 기준, 클립 해설형과 같은 속도·상하한)."""
    items = texts(scenes)
    return [clip_scenes.pace_seconds(text, index, len(items)) for index, text in enumerate(items)]


def with_seconds(scenes: list[dict] | None, seconds: list[float]) -> list[dict]:
    """장면 목록 새 사본(JSON 칸이 바뀐 줄 알게)에 장면 길이를 적는다."""
    return [{**scene, "seconds": round(float(length), 3)} for scene, length in zip(scenes or [], seconds)]


def mismatch(result: Timing, words: list | None) -> str:
    """녹음이 대본과 많이 다르면 경고 문구. 인식을 못 했으면(words None: 인식기 없음·가짜 제공자) 경고하지 않는다(알림은 따로)."""
    if words is None or result.matched >= WARN_BELOW:
        return ""
    return (f"녹음이 대본과 많이 달라요(대본 글자 {result.matched * 100:.0f}%만 맞았어요). 자막이 목소리와 어긋날 수 있어요. "
            "[목소리 빼기]를 누르고 뮤즈에게 다시 맡기거나, 이대로 만들려면 [영상 만들기]를 한 번 더 눌러 주세요.")


def length_note(voice_seconds: float) -> str:
    if voice_seconds <= limits.TOTAL_MAX + LENGTH_SLACK:
        return ""
    return f"목소리가 {voice_seconds:.0f}초로 {limits.TOTAL_MAX:.0f}초보다 길어요."


def media_type(path: str) -> str:
    return MEDIA_TYPES.get(Path(path).suffix.lower(), "application/octet-stream")
