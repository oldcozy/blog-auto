"use client";

import { Button } from "@/components/ui/Button";
import { ANGLE_LABELS, SHORTFORM_LIMITS, type ShortformAngle, type ShortformCandidate } from "@/lib/api";
import { DraftNotice, useDraft, type Draft } from "@/lib/draft";

import css from "./shortform.module.css";

export const angleLabel = (angle?: string) => (angle && angle in ANGLE_LABELS ? ANGLE_LABELS[angle as keyof typeof ANGLE_LABELS] : "");

/** 고른 후보의 제목 다듬기. 후보를 다시 받으면 같은 번호가 다른 후보라 제목으로 갈라 둔다. */
export function usePickedTitle(sfId: number, picked: ShortformCandidate | undefined): Draft {
  const title = (picked?.title ?? "").slice(0, SHORTFORM_LIMITS.titleMax);
  return useDraft(`${sfId}:candidate:${title}`, title, SHORTFORM_LIMITS.titleMax);
}

/** 고른 후보로 시작할 때 보낼 것: 제목을 그대로 두면 후보 번호, 다듬었으면 그 제목으로. */
export function candidateChoice(candidate: ShortformCandidate, index: number, title: string): { candidate: number } | { topic: string; title: string; angle: ShortformAngle } {
  const text = title.trim();
  if (!text || text === candidate.title) return { candidate: index + 1 };
  return { topic: candidate.summary || text, title: text, angle: (candidate.angle as ShortformAngle) || "" };
}

/** 주제 후보 고르기(#216): 새 숏폼 화면과 편의 주제 단계가 같은 목록·같은 버튼을 쓴다. */
export function CandidateList({ candidates, picked, onPick, title, busy, main, onAgain, onStart }: {
  candidates: ShortformCandidate[];
  picked: number | null;
  onPick: (index: number) => void;
  /** 고른 후보의 제목(usePickedTitle) */
  title: Draft;
  busy: boolean;
  /** 후보를 고르면 [이 주제로 시작]이 이 화면의 주 버튼이 되는가 */
  main: boolean;
  onAgain: () => void;
  onStart: () => void;
}) {
  const chosen = picked !== null && picked < candidates.length;
  return (
    <>
      {candidates.length > 0 && (
        <ul className={css.pickList} aria-label="주제 후보">
          {candidates.map((c, index) => (
            <li key={`${index}-${c.title}`}>
              <button type="button" className={css.pickRow} aria-pressed={picked === index} disabled={busy} onClick={() => onPick(index)}>
                <span className={css.pickTitle}>
                  {c.title} {picked === index && <span className="badge approved">✓ 고름</span>}
                </span>
                <span className={css.pickMeta}>{[angleLabel(c.angle), c.summary].filter(Boolean).join(" · ")}</span>
                {c.facts && c.facts.length > 0 && <span className={css.pickMeta}>확인할 사실: {c.facts.join(" · ")}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
      {chosen && (
        <div style={{ marginTop: 12 }}>
          <label htmlFor="sf-picked-title">제목 다듬기</label>
          <input id="sf-picked-title" type="text" {...title.input} />
          <DraftNotice draft={title} />
        </div>
      )}
      <div className="actions" style={{ marginTop: 12 }}>
        <Button disabled={busy} onClick={onAgain}>
          {candidates.length ? "다른 후보 5개 받기" : "AI 후보 5개 받기"}
        </Button>
        {candidates.length > 0 && (
          <Button kind={main && chosen ? "primary" : "secondary"} disabled={busy || !chosen || !title.text.trim()} onClick={onStart}>
            이 주제로 시작
          </Button>
        )}
      </div>
    </>
  );
}
