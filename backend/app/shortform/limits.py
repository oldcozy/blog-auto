"""숏폼 장면·길이 상한(설계 4-3, 이슈 #142부터 55초·#159부터 장면 14개까지, #291부터 줄기가 짧으면 더 짧아도 된다. 지금 클립 해설형 상한 16개 안).

대본 단계(이슈 #2)는 클립 해설형이 장면 넘침을 고친 방식(#57 → #61)을 그대로 쓴다: 장면 글이 길면 자르지 않고 같은 그림의
여러 장면으로 나누고(app/clips/scenes.py `split_scene_text`), 나눈 조각이 상한을 넘으면 같은 그림의 이웃 조각을 합치고
(`merge_pieces`), 합쳐도 넘으면 `SceneFitError`로 한 번 다시 묻는다(`normalize_ai_scenes`, app/clips/script.py `finish`).
여기 값은 그때 넘길 숏폼용 상한이다. 클립(app/clips/scenes.py)의 값은 건드리지 않는다.
"""

TARGET_SECONDS = 55  # 바라는 길이의 위쪽(12-24 사용자 결정, app/ai/story.SECONDS). 60으로 저장된 예전 편도 다시 쓰면 이 길이로
TOTAL_MAX = 60.0  # 전체 길이 상한(초). 2단계(90~180초)에 늘린다
SCENES_TARGET = 14  # AI에게 바라는 장면 수의 위쪽(app/ai/story.SCENES)
SCENES_MAX = 16  # 나누고 합친 뒤에도 이보다 많으면 다시 묻는다(클립 해설형 화면 상한과 같다)
SCENES_MIN = 6
TEXT_MAX = 48  # 장면 글(자막 한 덩어리) 글자 수, 강조 표시 빼고. ai/shortform.SCENE_TEXT_MAX와 같은 값(시험으로 고정, 이슈 #85)
CANDIDATES = 5  # 주제 후보 수
