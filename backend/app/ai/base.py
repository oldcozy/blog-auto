from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


class AIError(RuntimeError):
    """초안 생성 실패. 메시지는 사용자 화면에 그대로 보인다."""


@dataclass
class StoreInfo:
    """사용자가 적은 가게 정보. 본문의 [가게정보] 자리에 정보 상자로 들어간다."""

    name: str = ""
    address: str = ""
    phone: str = ""
    hours: str = ""

    def items(self) -> list[tuple[str, str]]:
        """(항목, 값) 목록. 값이 있는 것만. 영업시간처럼 여러 줄인 값은 ' / '로 잇는다."""
        pairs = [("이름", self.name), ("위치", self.address), ("전화번호", self.phone), ("영업시간", self.hours)]
        result = []
        for label, value in pairs:
            parts = [line.strip() for line in value.splitlines() if line.strip()]
            if parts:
                result.append((label, " / ".join(parts)))
        return result

    def lines(self) -> list[str]:
        return [f"- {label}: {value}" for label, value in self.items()]


@dataclass
class Memo:
    place: str
    impression: str
    highlights: str
    direction: str
    # 사진별 한 줄 메모. 사진 순서대로, 없으면 빈 문자열
    photo_notes: list[str] = field(default_factory=list)
    # 꾸미기 스타일: naver(네이버 감성) | plain(담백하게)
    decor_style: str = "naver"
    store: StoreInfo = field(default_factory=StoreInfo)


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


FORMAT_RULES = """[본문 서식] body에서 쓸 수 있는 표시. 블록 사이에는 빈 줄을 하나 둬.
- `## 소제목`
- `[사진N]`: 사진 자리. 한 줄에 단독으로.
- `[가게정보]`: 가게 정보 상자 자리. 한 줄에 단독으로. [가게 정보]가 주어졌을 때만 글 앞부분(첫 소제목 앞이나 첫 사진 바로 뒤)에 딱 한 번 넣어. 앱이 사용자가 적은 정보로 상자를 그리므로 주소, 전화번호, 영업시간을 본문에 다시 쓰지 마.
- `:::center`로 시작하고 `:::`로 끝나는 블록: 안의 줄을 줄바꿈 그대로 가운데 정렬로 보여줘. 한 줄은 25자 안팎으로 짧게.
- `> 문장`: 가운데 큰 글씨 강조 문장. 한 줄짜리.
- `---`: 구분선.
- 문장 안에서 `**굵게**`, `==형광펜==`: 메뉴 이름이나 핵심 단어에만 써.
- 위에 없는 마크다운(표, 목록, 링크, 이미지, ### 이하 제목)은 쓰지 마."""

NAVER_STYLE_RULES = """[꾸미기: 네이버 감성]
- 감상과 분위기를 말하는 부분은 `:::center` 짧은 줄 블록으로 써(글 전체에서 2~4개). 정보나 설명이 많은 부분은 일반 문단으로.
- 이모지는 내용과 맞는 것만, 블록마다 많아야 1개, 글 전체 4~8개. 'ㅎㅎ' 같은 표현은 1~2번까지.
- 글 마지막 부분에 `> 문장` 강조 문장을 한 번 넣어. `---` 구분선은 큰 흐름이 바뀔 때만 0~1번.
- `**굵게**`와 `==형광펜==`은 합쳐서 3~5번."""

PLAIN_STYLE_RULES = """[꾸미기: 담백하게]
- 소제목과 일반 문단 위주로 써. `:::center`, `>` 강조 문장, `---`, `==형광펜==`, 이모지는 쓰지 마.
- `**굵게**`는 꼭 필요한 곳에만 2번 이하."""

SAMPLE_DECOR_NOTE = "- [문체 샘플]이 있으면 이모지와 'ㅎㅎ' 같은 표현을 쓰는 양은 꾸미기 규칙보다 샘플을 우선해."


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
    store_lines = memo.store.lines()
    store_section = "[가게 정보]\n" + "\n".join(store_lines) + "\n\n" if store_lines else ""
    store_rule = (
        "- [가게 정보]는 블로그 주인이 확인한 사실이야. 본문에 `[가게정보]`를 한 번 넣고, 가게 이름은 본문에서 자연스럽게 불러도 돼.\n"
        if store_lines
        else "- [가게 정보]가 없으므로 `[가게정보]`는 넣지 마.\n"
    )
    decor_rules = PLAIN_STYLE_RULES if memo.decor_style == "plain" else NAVER_STYLE_RULES
    sample_decor_note = SAMPLE_DECOR_NOTE + "\n" if style_section else ""
    markers = ", ".join(f"[사진{i}]" for i in range(1, photo_count + 1))

    return f"""너는 개인 블로그 글을 대신 써주는 작가야. 첨부한 사진 {photo_count}장(첨부 순서대로 사진1부터)과 아래 메모로 네이버 블로그에 올릴 한국어 글을 써줘.

[메모]
{memo_text}

{store_section}{photo_notes_section}{style_section}{FORMAT_RULES}

{decor_rules}

[규칙]
- 명령 실행이나 파일 수정은 하지 말고 결과만 출력해.
- 메모에 적힌 내용과 사진에서 실제로 보이는 것만 근거로 써. 가격, 영업시간, 주소, 날짜처럼 메모와 사진으로 알 수 없는 사실은 지어내지 마.
- 메모의 감상과 강조할 점을 글의 중심으로 삼고, 사진 묘사는 그것을 뒷받침하는 정도로만 써.
{photo_notes_rule}{store_rule}{tone_rule}
{sample_decor_note}- body: 표시를 뺀 글자 기준 800~1200자. [본문 서식]만 써. 소제목(##) 2~3개. 사진이 들어갈 자리에 {markers} 를 각각 한 번씩, 한 줄에 단독으로 넣어.
- title: 검색에 걸릴 만한 자연스러운 제목 1개
- tags: 5~8개, '#' 없이
- photo_captions: 사진 순서대로 한 줄 설명 {photo_count}개
"""
