"""완성한 숏폼을 바깥(유튜브·인스타)에 올리기와 계정 연결. 규칙과 비밀값이 지나가는 길은 docs/tasks/shortform-upload.md·instagram-upload.md.

- vault.py: 비밀값 암호화 · google.py: 구글 호출 · accounts.py: 앱 값과 계정 연결
- meta.py: 메타 호출의 바탕 · meta_login.py: 메타 로그인 방식(이것만 갈아 끼울 수 있다) · instagram.py: 메타 앱 값과 인스타 연결
- uploads.py: 올릴 글과 마지막 확인 · line.py: 올리기 줄에서 같이 쓰는 것 · runner.py: 워커에서 따로 도는 올리기 줄과 유튜브의 걸음
- reels.py: 인스타 릴스 호출 · ig_runner.py: 인스타의 걸음 · api.py: /api/social, /api/shortforms/{id}/uploads
"""
