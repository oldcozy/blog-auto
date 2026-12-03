"""클립: 블로그 글 하나로 만드는 세로 짧은 영상(docs/tasks/clips.md).

- scenes.py: 장면 표 상한과 맞추기(대본·화면 수정 공용)
- script.py: 대본 만들기(Claude 지시문, 답 검사, 가짜 제공자)
- render.py: 영상 만들기(PIL 자막 + ffmpeg)
- music.py: 계정별 배경 음악 파일
- api.py: /api/clips 경로
워커 작업(대본·영상)은 app/worker.py의 클립 부분에 있다.
"""
