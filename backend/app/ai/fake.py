"""AI를 호출하지 않는 가짜 제공자. 테스트와 화면 개발용 (AI_PROVIDER=fake)."""

from pathlib import Path

from app.ai.base import Draft, Memo


class FakeProvider:
    def generate(self, memo: Memo, photos: list[Path], style_samples: list[str]) -> Draft:
        subject = memo.place or "테스트 글"
        parts = [f"## {subject} 이야기", memo.impression or "가짜 제공자가 만든 초안입니다."]
        if style_samples:
            parts.append(f"문체 샘플 {len(style_samples)}편을 참고했습니다.")
        for i in range(1, len(photos) + 1):
            parts += [f"[사진{i}]", f"사진 {i}에 대한 설명 문단입니다."]
        return Draft(
            title=f"{subject} 기록",
            body="\n\n".join(parts),
            tags=["테스트", "초안"],
            captions=[f"사진 {i}" for i in range(1, len(photos) + 1)],
        )
