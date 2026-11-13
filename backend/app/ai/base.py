from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class AIError(RuntimeError):
    """초안 생성 실패. 메시지는 사용자 화면에 그대로 보인다."""


@dataclass
class Memo:
    place: str
    impression: str
    highlights: str
    direction: str
    # 사진별 한 줄 메모. 사진 순서대로, 없으면 빈 문자열
    photo_notes: list[str] = field(default_factory=list)


@dataclass
class Draft:
    title: str
    body: str  # 마크다운. 사진 자리는 [사진1], [사진2] ...
    tags: list[str]
    captions: list[str]  # 사진 순서대로


class Provider(Protocol):
    def generate(self, memo: Memo, photos: list[Path], style_samples: list[str]) -> Draft: ...


# 샘플 한 편에서 지시문에 넣는 최대 글자 수. 말투를 파악하기에 충분하고 토큰을 과하게 쓰지 않는 길이.
STYLE_SAMPLE_MAX_CHARS = 2000

DEFAULT_TONE_RULE = (
    "- 1인칭, 편안한 존댓말. 문장 끝을 '~했어요'로만 반복하지 말고 길이와 어미를 섞어. 광고 문구나 과장된 감탄은 피해."
)
SAMPLE_TONE_RULE = (
    "- [문체 샘플]은 블로그 주인이 직접 쓴 글이야. 말투, 어미, 문장 길이, 문단 호흡, 이모티콘이나 줄임말을 쓰는 정도를 "
    "샘플과 같게 맞춰. 샘플에서 가져올 것은 문체뿐이야. 샘플에 나오는 장소, 사건, 표현을 이번 글의 내용으로 옮기지 마."
)


def _style_section(style_samples: list[str]) -> str:
    samples = [sample.strip()[:STYLE_SAMPLE_MAX_CHARS] for sample in style_samples if sample.strip()]
    if not samples:
        return ""
    parts = [f"<샘플{i}>\n{sample}\n</샘플{i}>" for i, sample in enumerate(samples, start=1)]
    return "[문체 샘플]\n" + "\n\n".join(parts) + "\n\n"


def _photo_notes_section(photo_notes: list[str]) -> str:
    """메모가 있는 사진만 "[사진N] 메모" 한 줄씩 넣는다."""
    lines = [f"[사진{i}] {note.strip()}" for i, note in enumerate(photo_notes, start=1) if note.strip()]
    if not lines:
        return ""
    return "[사진별 메모]\n" + "\n".join(lines) + "\n\n"


def build_prompt(memo: Memo, photo_count: int, style_samples: list[str] | None = None) -> str:
    style_section = _style_section(style_samples or [])
    tone_rule = SAMPLE_TONE_RULE if style_section else DEFAULT_TONE_RULE
    lines = []
    if memo.place:
        lines.append(f"- 장소/주제: {memo.place}")
    if memo.impression:
        lines.append(f"- 한 줄 감상: {memo.impression}")
    if memo.highlights:
        lines.append(f"- 강조할 점: {memo.highlights}")
    if memo.direction:
        lines.append(f"- 글 방향: {memo.direction}")
    memo_text = "\n".join(lines) or "- (메모 없음. 사진에서 보이는 것만으로 써줘)"
    photo_notes_section = _photo_notes_section(memo.photo_notes)
    photo_notes_rule = (
        "- [사진별 메모]는 그 사진에 대해 블로그 주인이 직접 적은 내용이야. 해당 사진 자리 앞뒤 문단과 사진 설명에 반영해.\n"
        if photo_notes_section
        else ""
    )
    markers = ", ".join(f"[사진{i}]" for i in range(1, photo_count + 1))

    return f"""너는 개인 블로그 글을 대신 써주는 작가야. 첨부한 사진 {photo_count}장(첨부 순서대로 사진1부터)과 아래 메모로 네이버 블로그에 올릴 한국어 글을 써줘.

[메모]
{memo_text}

{photo_notes_section}{style_section}[규칙]
- 명령 실행이나 파일 수정은 하지 말고 결과만 출력해.
- 메모에 적힌 내용과 사진에서 실제로 보이는 것만 근거로 써. 가격, 영업시간, 주소, 날짜처럼 메모와 사진으로 알 수 없는 사실은 지어내지 마.
- 메모의 감상과 강조할 점을 글의 중심으로 삼고, 사진 묘사는 그것을 뒷받침하는 정도로만 써.
{photo_notes_rule}{tone_rule}
- body: 800~1200자, 마크다운. 소제목(##) 2~3개. 사진이 들어갈 자리에 {markers} 를 각각 한 번씩, 한 줄에 단독으로 넣어.
- title: 검색에 걸릴 만한 자연스러운 제목 1개
- tags: 5~8개, '#' 없이
- photo_captions: 사진 순서대로 한 줄 설명 {photo_count}개
"""
