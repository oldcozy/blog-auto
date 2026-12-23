import type { ShortformUsage } from "@/lib/api";

import { won } from "./shortformText";

import css from "./shortform.module.css";

/** 위 "이번 달 쓴 돈 ○○원 / 상한 ○○원". 유료 AI를 쓸 수 있거나 쓴 돈이 있을 때(paid_on)만 그린다.
 *  못 불러왔거나 예전 응답(칸 없음)이면 아무것도 그리지 않는다(빈 여백도 남기지 않음). */
export function UsageCard({ usage }: { usage: ShortformUsage | null }) {
  if (!usage || usage.paid_on !== true) return null;
  const ratio = usage.budget_krw > 0 ? Math.min(1, usage.month_spent_krw / usage.budget_krw) : 0;
  return (
    <section className="card" aria-labelledby="usage-heading">
      <div className={css.usage}>
        <h2 id="usage-heading" style={{ margin: 0 }}>
          이번 달 {won(usage.month_spent_krw)} <span className="muted small">/ 상한 {won(usage.budget_krw)}</span>
        </h2>
        <div className={css.usageBar} role="img" aria-label={`상한의 ${Math.round(ratio * 100)}% 씀`}>
          <span className={ratio >= 1 ? css.over : undefined} style={{ width: `${ratio * 100}%` }} />
        </div>
        <p className="hint" style={{ margin: 0 }}>
          내가 쓴 돈 {won(usage.month_spent_mine_krw)} · 남은 돈 {won(usage.left_krw)}
        </p>
      </div>
    </section>
  );
}
