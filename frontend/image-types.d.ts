// 그림 파일(jpg·png 등)을 import할 때 쓰는 Next 타입. 보통은 next-env.d.ts가 넣지만 그 파일은 저장소에 없어서(.gitignore)
// GitHub 시험(CI)의 `tsc --noEmit`이 클립 스타일 견본 그림 import를 모르는 모듈로 본다(2026-12-04). 같은 참조가 두 번이어도 한 번만 읽힌다.
/// <reference types="next/image-types/global" />
