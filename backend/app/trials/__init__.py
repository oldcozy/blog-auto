"""체험단 탭(docs/tasks/trials.md, trials-agent.md, 지운 기능은 trials-removed.md).

- settings.py: trial_settings 한 줄 읽기·쓰기(동의 대행, 배송 요청사항, 최근 취향 문구)
- routes.py: /api/trials (목록·상태·옵션 고치기·결과 기록·설정·후보 비우기)
- picks.py: AI 고르기(/api/trials/picks)와 연결기용 /api/trials/agent/picks — Aside가 취향 문구로 후보를 고른다(신청 없음)
- executions.py: 실제 신청 작업 큐(/api/trials/executions)와 PC 연결기용 /api/trials/agent (docs/tasks/trials-agent.md)
"""
