import type { ShortformUsage } from "@/lib/api";

import { won } from "./shortformText";

import css from "./shortform.module.css";

/** 위 "이번 달 쓴 돈 ○○원 / 상한 ○○원"과 오늘 시작한 편 수. failed면 이 칸만 "불러오지 못함"(목록은 그대로 보인다). */
export function UsageCard({ usage, failed = false }: { usage: ShortformUsage | null; failed?: boolean }) {
  if (!usage && failed) {
    return (
      <section className="card" aria-label="이번 달 쓴 돈">
        <p className="muted small" style={{ margin: 0 }}>
          이번 달 쓴 돈: 불러오지 못함
        </p>
      </section>
    );
  }
  if (!usage) return null;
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
          내가 쓴 돈 {won(usage.month_spent_mine_krw)} · 남은 돈 {won(usage.left_krw)} · 오늘 시작 {usage.today_started}/{usage.daily_max}편
        </p>
        {usage.start_blocked && (
          <p className="notice warn" style={{ margin: 0 }}>
            {usage.start_blocked}
          </p>
        )}
      </div>
    </section>
  );
}
