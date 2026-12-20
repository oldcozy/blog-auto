---
name: cloud-worker
description: 이 저장소의 코드 일을 클라우드 작업자 세션에 맡긴다(배정서 이슈 → `claude --cloud`로 세션 열기 → PR 지켜보기·검토·합치기). "작업자에게 맡겨", "#N 맡겨" 같은 요청이나 코드 고칠 일이 생겼을 때 쓴다.
---

# 클라우드 작업자 맡기기 (infra 표준을 따름)

손순서·스크립트·첫 지시 틀은 infra가 한 곳에서 관리한다. **`D:\dev\infra\.claude\skills\cloud-worker\SKILL.md`를 읽고 그대로 한다.**
- `-Repo`에는 이 저장소의 로컬 경로를 넣는다(예: `D:\dev\blog-auto`).
- 이름은 이 앱 이름 + 이슈 번호(예: `sseobom #57`, `ruda #12`, `mygpt #9`).
- 장부는 infra와 같은 `D:\dev\infra\.tmp\cloud-sessions.tsv`를 쓴다(이 PC에서만, 커밋 안 함).
- 그 파일이 없으면(infra를 안 받은 PC) infra 메인에 알리고 맡기지 않는다.
- 옛 라벨 루틴(`작업자-시작` 라벨)은 2026-12-20부터 쓰지 않는다.
