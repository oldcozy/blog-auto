import type { Shortform, ShortformUsage } from "@/lib/api";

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
  /** 다시 읽은 값을 화면에 넣는다(뮤즈 목소리처럼 워커 밖에서 바뀌는 것을 따로 다시 읽을 때). */
  accept: (next: Shortform) => void;
};

/** 그림·영상을 바꿀 수 있는 상태(서버 assets.EDIT_STATES). 영상 확인에서 바꾸면 그림·목소리 고르기로 돌아간다. */
export const ASSET_EDIT: ReadonlySet<string> = new Set(["voice_wait", "final_review"]);
