"""숏폼 '영상 확인' 편을 준비할 때 같은 입력의 계산을 한 번만 한다(#256).

준비(finished·finished_old_way)는 시험마다 같은 목소리·같은 카드로 ffmpeg와 그림 그리기를 되풀이했다. 여기서는 결과가 입력
(파일 내용과 인자)만으로 정해지는 셋만 기억한다: 카드 PNG, 빠르기 맞춘 소리, 소리 크기 재기. DB 줄·업로드 파일은 시험마다
새로 만들고, 기억하는 것은 바뀌지 않는 바이트·사본이라 시험끼리 섞이지 않는다. 준비가 끝나면 진짜 함수로 되돌리므로 시험
본문은 지금까지와 똑같이 돈다.
"""

import copy
import hashlib
from contextlib import contextmanager
from pathlib import Path

import pytest

from app.shortform import cards, narration, pace

_kept: dict = {}


def _digest(path) -> str:
    return "" if path is None or not Path(path).is_file() else hashlib.sha256(Path(path).read_bytes()).hexdigest()


@contextmanager
def reused():
    save, fit, measure = cards.save, pace.fit, narration.measure

    def saved(text, path, background=None):
        key = ("card", repr(text), _digest(background))
        if key not in _kept:
            _kept[key] = save(text, path, background).read_bytes()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_kept[key])
        return path

    def fitted(source, target, texts, words, speed="normal", steady=False):
        key = ("pace", _digest(source), repr((texts, words, speed, steady)))
        if key not in _kept:
            made = fit(source, target, texts, words, speed, steady)
            _kept[key] = made, target.read_bytes()
        made, data = _kept[key]
        target.write_bytes(data)
        return copy.deepcopy(made)

    def measured(path, seconds):
        key = ("measure", _digest(path), seconds)
        if key not in _kept:
            _kept[key] = measure(path, seconds)
        return copy.deepcopy(_kept[key])

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cards, "save", saved)
        patch.setattr(pace, "fit", fitted)
        patch.setattr(narration, "measure", measured)
        yield
