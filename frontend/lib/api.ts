// 기능별 파일로 나눴다(2026-12-02, lib/api/). 화면은 지금처럼 "@/lib/api"에서 가져다 쓴다.
// 새 타입·함수는 그 기능의 파일에 넣는다(담당은 .claude/agent-rules.md).
export * from "./api/core";
export * from "./api/posts";
export * from "./api/collections";
export * from "./api/trials";
export * from "./api/account";
export * from "./api/reviews";
export * from "./api/clips";
export * from "./api/shortform";
