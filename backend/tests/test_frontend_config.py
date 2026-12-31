"""프런트 설정 확인(#240): /_next/image는 로그인 확인(proxy.ts)을 거치지 않으므로 이미지 최적화를 꺼 둔다."""

import re
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def _sources():
    for path in FRONTEND.rglob("*.ts*"):
        if not {"node_modules", ".next"} & set(path.relative_to(FRONTEND).parts):
            yield path


def test_image_optimizer_stays_off():
    if not FRONTEND.is_dir():  # backend 폴더만 연결한 컨테이너
        pytest.skip("frontend 폴더 없음")
    config = (FRONTEND / "next.config.ts").read_text(encoding="utf-8")
    assert re.search(r"^\s*images:\s*\{\s*unoptimized:\s*true\s*\}", config, re.MULTILINE)
    # 최적화를 껐으니 next/image를 들여오면 원본이 그대로 나간다. 쓰게 되면 설정부터 다시 정한다.
    users = [p.name for p in _sources() if re.search(r"""["']next/(legacy/)?image["']""", p.read_text(encoding="utf-8"))]
    assert users == []
