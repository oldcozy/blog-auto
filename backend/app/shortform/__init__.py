"""숏폼: AI가 주제를 내고 사람이 세 번 승인하는 세로 영상(docs/tasks/shortform-design.md). 블로그 클립(app/clips)과 표·API를 나눈다.

- states.py: 상태 바꾸기 규칙과 승인(①②③) · limits.py: 장면·길이 상한 · budget.py: 월 상한·하루 편 수 상한(ai_usage 합계)
- providers.py: 그림·음성 제공자 자리(none|fake|gemini, 기본 none) · review.py: 승인 ② 잠금·예상 값
- jobs.py: 워커 걸음(app/worker.py process_shortform) · api.py: /api/shortforms
"""
