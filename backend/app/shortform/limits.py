"""숏폼 장면·길이 상한(설계 4-3: 60초 = 장면 14개 안팎, 지금 클립 해설형 상한 16개 안).

대본 단계(이슈 #2)는 클립 해설형이 장면 넘침을 고친 방식(#57 → #61)을 그대로 쓴다: 장면 글이 길면 자르지 않고 같은 그림의
여러 장면으로 나누고(app/clips/scenes.py `split_scene_text`), 나눈 조각이 상한을 넘으면 같은 그림의 이웃 조각을 합치고
(`merge_pieces`), 합쳐도 넘으면 `SceneFitError`로 한 번 다시 묻는다(`normalize_ai_scenes`, app/clips/script.py `finish`).
여기 값은 그때 넘길 숏폼용 상한이다. 클립(app/clips/scenes.py)의 값은 건드리지 않는다.
"""

TARGET_SECONDS = 60  # 1단계는 60초로 시작(12-21 사용자 결정)
TOTAL_MAX = 60.0  # 전체 길이 상한(초). 2단계(90~180초)에 늘린다
SCENES_TARGET = 14  # AI에게 바라는 장면 수(설계 4-3)
SCENES_MAX = 16  # 나누고 합친 뒤에도 이보다 많으면 다시 묻는다(클립 해설형 화면 상한과 같다)
SCENES_MIN = 6
TEXT_MAX = 48  # 장면 글(자막 한 덩어리) 글자 수, 강조 표시 빼고. ai/shortform.SCENE_TEXT_MAX와 같은 값(시험으로 고정, 이슈 #85)
CANDIDATES = 5  # 주제 후보 수
