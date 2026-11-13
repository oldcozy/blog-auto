"""AI를 호출하지 않는 가짜 제공자. 테스트와 화면 개발용 (AI_PROVIDER=fake)."""

from pathlib import Path

from app.ai.base import Draft, Memo


class FakeProvider:
    def generate(self, memo: Memo, photos: list[Path], style_samples: list[str]) -> Draft:
        subject = memo.place or "테스트 글"
        naver = memo.decor_style != "plain"
        parts = [f"## {subject} 이야기"]
        if memo.store.items():
            parts.append("[가게정보]")
        parts.append(memo.impression or "가짜 제공자가 만든 초안입니다.")
        if naver:
            # 꾸미기 블록이 화면과 복사에서 어떻게 보이는지 확인할 수 있게 하나씩 넣는다
            parts.append(":::center\n짧은 줄로 쓴 감상이에요 😋\n가운데 정렬로 보여요\n:::")
        if style_samples:
            parts.append(f"문체 샘플 {len(style_samples)}편을 참고했습니다.")
        for i in range(1, len(photos) + 1):
            parts += [f"[사진{i}]", f"사진 {i}에 대한 **설명** 문단입니다."]
        if naver:
            parts += ["---", "> 또 오고 싶은 곳이에요"]
        return Draft(
            title=f"{subject} 기록",
            body="\n\n".join(parts),
            tags=["테스트", "초안"],
            # 사진별 메모가 있으면 그대로 설명으로 써서 메모가 제공자까지 전달되는지 확인할 수 있게 한다
            captions=[_note(memo, i) or f"사진 {i}" for i in range(1, len(photos) + 1)],
        )


def _note(memo: Memo, position: int) -> str:
    return memo.photo_notes[position - 1].strip() if position <= len(memo.photo_notes) else ""
