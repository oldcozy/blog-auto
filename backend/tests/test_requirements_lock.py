"""사람이 고치는 목록(*.in)과 잠금 파일(*.txt)이 어긋나지 않았는지 본다. 인터넷을 쓰지 않는다.

어긋나면 docs/cloud-workers.md "파이썬 부품 더하기·올리기"의 명령으로 잠금 파일을 다시 만든다.
"""

import re
from importlib.metadata import requires
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

BACKEND = Path(__file__).resolve().parents[1]


def _wanted(name: str) -> list[Requirement]:
    """.in 한 파일에 직접 적은 부품(`-r`로 끌어오는 파일은 빼고)."""
    lines = (BACKEND / name).read_text(encoding="utf-8").splitlines()
    return [Requirement(line) for line in lines if line.strip() and not line.startswith(("#", "-"))]


def _locked(name: str) -> dict[str, tuple[str, str]]:
    """잠금 파일의 {부품: (버전, 그 부품 아래 설명 줄)}."""
    text = (BACKEND / name).read_text(encoding="utf-8")
    blocks = re.split(r"^(?=[A-Za-z0-9])", text, flags=re.M)[1:]
    found = {}
    for block in blocks:
        package, version = re.match(r"([A-Za-z0-9._-]+)==([^ ;\\\n]+)", block).groups()
        found[canonicalize_name(package)] = (version, block)
    return found


@pytest.mark.parametrize("lock, sources", [
    ("requirements.txt", ["requirements.in"]),
    ("requirements-dev.txt", ["requirements.in", "requirements-dev.in"]),
])
def test_lock_matches_in(lock, sources):
    locked = _locked(lock)
    for source in sources:
        wanted = {canonicalize_name(r.name): r for r in _wanted(source)}
        for package, requirement in wanted.items():
            assert package in locked, f"{source}의 {package}가 {lock}에 없습니다"
            version = locked[package][0]
            assert requirement.specifier.contains(version), f"{lock}의 {package}=={version}이 {requirement}에 안 맞습니다"
            # psycopg[binary] 같은 묶음 선택이 끌어오는 부품
            for extra in requirement.extras:
                for line in requires(package) or []:
                    child = Requirement(line)
                    if child.marker and child.marker.evaluate({"extra": extra}) and not child.marker.evaluate({"extra": ""}):
                        assert canonicalize_name(child.name) in locked, f"{requirement}의 {child.name}이 {lock}에 없습니다"
        # 반대 방향: .in에서 뺐는데 잠금 파일에 남은 것
        for package, (_, block) in locked.items():
            if re.search(rf"(# via|#  ) -r {re.escape(source)}$", block, flags=re.M):
                assert package in wanted, f"{lock}의 {package}는 {source}에 이제 없습니다"


def test_dev_lock_uses_same_versions_as_runtime():
    dev = _locked("requirements-dev.txt")
    for package, (version, _) in _locked("requirements.txt").items():
        assert dev.get(package, ("없음", ""))[0] == version, f"{package} 버전이 두 잠금 파일에서 다릅니다"
