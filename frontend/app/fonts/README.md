# 글꼴 파일 (저장소 안에 둠)

배포 빌드가 구글 글꼴 서버(fonts.googleapis.com)에 기대지 않게 `next/font/local`로 쓴다(2026-12-21, 이슈 #100).

- 파일은 npm 패키지 `@fontsource/noto-sans-kr@5.3.2`, `@fontsource/hahmlet@5.3.1`, `@fontsource/gowun-batang@5.3.1`의 조각(woff2)을 fontTools로 굵기별 하나로 합친 것이다(한글·라틴·기호 조각만, 키릴·그리스·베트남 조각은 뺌).
- 쓰는 굵기만 있다: Noto Sans KR 400/500/700/800/900, Hahmlet 600/700, Gowun Batang 700. 굵기를 하나 늘릴 때마다 약 1.4MB(노토) 늘어난다.
- 라이선스: SIL Open Font License 1.1(`OFL-*.txt`).
