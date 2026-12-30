import type { Shortform, ShortformUsage } from "@/lib/api";

import type { Bulk } from "./BulkUpload";

/** 단계 카드들이 받는 것. run은 요청을 보내고 화면을 새 값으로 바꾼다(실패하면 알림을 띄우고 false). */
export type StepProps = {
  sf: Shortform;
  /** 내 것이면 true(다른 사람 것은 보기만: 버튼을 그리지 않는다) */
  canEdit: boolean;
  busy: boolean;
  run: (action: () => Promise<Shortform | void>) => Promise<boolean>;
  onError: (message: string) => void;
  usage: ShortformUsage | null;
  go: (step: "topic" | "script" | "visual" | "video" | "share") => void;
  /** 주 버튼 띠가 들어갈 자리(화면 맨 끝, StepAction) */
  dock: HTMLElement | null;
  /** 다시 읽은 값을 화면에 넣는다(뮤즈 목소리처럼 워커 밖에서 바뀌는 것을 따로 다시 읽을 때). */
  accept: (next: Shortform) => void;
  /** 여러 개 올리기(#216)에서 고른 파일과 차례. 탭을 옮겨도 남게 화면이 쥔다 */
  bulk: Bulk;
};
