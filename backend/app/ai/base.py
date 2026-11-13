from dataclasses import dataclass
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


@dataclass
class Draft:
    title: str
    body: str  # 마크다운. 사진 자리는 [사진1], [사진2] ...
    tags: list[str]
    captions: list[str]  # 사진 순서대로


class Provider(Protocol):
    def generate(self, memo: Memo, photos: list[Path]) -> Draft: ...


def build_prompt(memo: Memo, photo_count: int) -> str:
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
    markers = ", ".join(f"[사진{i}]" for i in range(1, photo_count + 1))

    return f"""너는 개인 블로그 글을 대신 써주는 작가야. 첨부한 사진 {photo_count}장(첨부 순서대로 사진1부터)과 아래 메모로 네이버 블로그에 올릴 한국어 글을 써줘.

[메모]
{memo_text}

[규칙]
- 명령 실행이나 파일 수정은 하지 말고 결과만 출력해.
- 메모에 적힌 내용과 사진에서 실제로 보이는 것만 근거로 써. 가격, 영업시간, 주소, 날짜처럼 메모와 사진으로 알 수 없는 사실은 지어내지 마.
- 메모의 감상과 강조할 점을 글의 중심으로 삼고, 사진 묘사는 그것을 뒷받침하는 정도로만 써.
- 1인칭, 편안한 존댓말. 문장 끝을 '~했어요'로만 반복하지 말고 길이와 어미를 섞어. 광고 문구나 과장된 감탄은 피해.
- body: 800~1200자, 마크다운. 소제목(##) 2~3개. 사진이 들어갈 자리에 {markers} 를 각각 한 번씩, 한 줄에 단독으로 넣어.
- title: 검색에 걸릴 만한 자연스러운 제목 1개
- tags: 5~8개, '#' 없이
- photo_captions: 사진 순서대로 한 줄 설명 {photo_count}개
"""
