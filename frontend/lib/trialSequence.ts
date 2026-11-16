/**
 * 체험단 화면 브라우저 저장 키와 "차례로 신청" 진행 상태. 저장소를 못 쓰면 새로 고침 때 이어 하기만 안 될 뿐이다.
 */
import type { Trial, TrialVerdict } from "./api";
import { readJson, removeKey, writeJson } from "./storage";

/** 고르던 탭. 가져오기 화면도 끝나면 추천 탭으로 보내려고 같이 쓴다. */
export const TRIALS_TAB_KEY = "blog-auto:trials-tab";
const SEQUENCE_KEY = "blog-auto:trials-sequence";

export type SequenceResult = "applied" | "skipped" | "failed";

export type SequenceState = {
  ids: number[];
  index: number; // 지금 보고 있는 순서(ids.length면 끝남)
  results: Record<string, { result: SequenceResult; reason?: string; saved: boolean }>;
  started_at: number;
};

export function readSequence(): SequenceState | null {
  const state = readJson<SequenceState>(SEQUENCE_KEY);
  if (!state || !Array.isArray(state.ids) || typeof state.index !== "number" || !state.results) return null;
  // 일주일 넘게 묵은 진행은 버린다
  if (Date.now() - (state.started_at ?? 0) > 7 * 86400000) {
    removeKey(SEQUENCE_KEY);
    return null;
  }
  return state;
}

export const writeSequence = (state: SequenceState) => writeJson(SEQUENCE_KEY, state);
export const clearSequence = () => removeKey(SEQUENCE_KEY);

/**
 * 화면에서 쓰는 분류. 서버 verdict를 따르되, 사용자가 "그래도 신청 대상에 넣기"(planned)로 옮긴 것은 제외로 두지 않는다.
 * 2차 이전 서버(verdict 없음)면 전부 추천으로 본다.
 */
export function effectiveVerdict(trial: Trial): TrialVerdict {
  const verdict = trial.verdict ?? "recommend";
  if (trial.status === "planned" && verdict === "exclude") return optionToPick(trial) ? "recommend" : "check";
  return verdict;
}

/** 카드와 차례로 신청에서 보여 줄 "고를 옵션". */
export function optionToPick(trial: Trial): string {
  return (trial.options.trim() || trial.planned_option || "").trim();
}

/** 새 탭으로 상품 페이지를 연다. 사용자 클릭 처리 안에서 바로 불러야 팝업 차단에 걸리지 않는다. */
export function openProductTab(url: string): void {
  window.open(url, "_blank", "noopener,noreferrer");
}
