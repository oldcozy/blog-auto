"use client";

import { useState } from "react";

import type { ClipConcept, ClipPlan } from "@/lib/api";

import css from "../clips.module.css";

type Pending = { kind: "concept"; concept: ClipConcept } | { kind: "more" } | null;

/**
 * 대본 기획 칸(docs/tasks/clips.md '기획'): AI가 글을 어떻게 이해했고 어떤 각도로 만들었는지,
 * 6단계부터 접어 둔다. 고르지 않은 기획으로 다시 만들기, 다른 기획 3개 더 보기. 예전 클립(기획 없음)은 부르는 쪽이 숨긴다.
 */
export function PlanPanel({
  plan,
  canAct,
  locked,
  scripting,
  hasScript,
  dirty,
  onConcept,
  onMore,
}: {
  plan: ClipPlan;
  /** 내 클립이고 글이 남아 있음(버튼을 보인다). */
  canAct: boolean;
  /** 저장·대본·영상 작업 중(버튼을 막는다). */
  locked: boolean;
  scripting: boolean;
  /** 지금 장면 표가 있음(있으면 새 대본으로 바뀐다고 한 번 묻는다). */
  hasScript: boolean;
  dirty: boolean;
  onConcept: (concept: ClipConcept) => Promise<unknown>;
  onMore: () => Promise<unknown>;
}) {
  const [pending, setPending] = useState<Pending>(null);
  const concepts = plan.concepts ?? [];
  const chosenIndex = Math.min(Math.max(plan.chosen ?? 0, 0), concepts.length - 1);
  const chosen = concepts[chosenIndex];
  const others = concepts.filter((_, index) => index !== chosenIndex);
  if (!chosen) return null;

  async function go(next: Exclude<Pending, null>) {
    setPending(null);
    if (next.kind === "concept") await onConcept(next.concept);
    else await onMore();
  }

  const ask = (next: Exclude<Pending, null>) => (hasScript ? setPending(next) : go(next));

  return (
    <details className="card">
      <summary>
        <strong>기획</strong> <span className="muted">· {chosen.title}</span>
      </summary>
      <p className="card-sub" style={{ marginTop: 8 }}>AI가 글을 재료로 읽고 정한 영상의 각도예요. 글 순서대로 줄인 게 아니라 이 기획에 맞게 장면을 골랐어요.</p>
      {scripting && <p className="notice">새 기획으로 대본을 쓰고 있어요. 끝나면 여기가 바뀌어요.</p>}

      {plan.understanding && (
        <div className={css.planBlock}>
          <span className={css.planLabel}>AI가 이해한 이 글</span>
          <p>{plan.understanding}</p>
        </div>
      )}

      <div className={`${css.planBlock} ${css.planChosen}`}>
        <span className={css.planLabel}>고른 기획</span>
        <p className={css.planTitle}>{chosen.title}</p>
        {chosen.idea && <p>{chosen.idea}</p>}
        {chosen.hook && <p className="hint">첫 장면 훅: “{chosen.hook}”</p>}
        {plan.why && <p className="hint">고른 이유: {plan.why}</p>}
      </div>

      {others.length > 0 && (
        <>
          <span className={css.planLabel}>다른 기획</span>
          <ul className={css.planList}>
            {others.map((concept) => (
              <li key={concept.title} className={css.planOther}>
                <p className={css.planTitle}>{concept.title}</p>
                {concept.idea && <p>{concept.idea}</p>}
                {concept.hook && <p className="hint">첫 장면 훅: “{concept.hook}”</p>}
                {canAct && (
                  <div className="actions">
                    <button
                      type="button"
                      className="btn small"
                      disabled={locked}
                      onClick={() => ask({ kind: "concept", concept })}
                    >
                      이 기획으로 대본 다시 만들기
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      {canAct &&
        (pending ? (
          <div className="confirm">
            <p>
              {pending.kind === "concept" ? `'${pending.concept.title}' 기획으로` : "새 기획 3개를 받고"} 대본을 다시 만들면 지금
              장면·설명글·해시태그가 새 대본으로 바뀌어요{dirty ? "(저장하지 않은 수정도 사라져요)" : ""}. 할까요?
            </p>
            <div className="actions">
              <button type="button" className="btn primary grow" disabled={locked} onClick={() => go(pending)}>
                다시 만들기
              </button>
              <button type="button" className="btn grow" onClick={() => setPending(null)}>
                그만두기
              </button>
            </div>
          </div>
        ) : (
          <div className="actions">
            <button type="button" className="btn grow" disabled={locked} onClick={() => ask({ kind: "more" })}>
              다른 기획 3개 더 보기
            </button>
          </div>
        ))}
      {canAct && !pending && (
        <p className="hint" style={{ marginTop: 8 }}>
          다른 기획 3개 더 보기는 지금까지 나온 기획과 다른 각도로 새로 생각해서 그중 하나로 대본을 써요.
        </p>
      )}
    </details>
  );
}
