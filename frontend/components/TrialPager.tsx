"use client";

import styles from "./Trials.module.css";

type Props = {
  /** 0부터 */
  page: number;
  pageCount: number;
  /** 거른 뒤 전체 개수 */
  total: number;
  /** 화면 읽기용 이름(예: "AI 후보 쪽 넘기기") */
  label: string;
  onPage: (page: number) => void;
};

/** 체험단 목록 쪽 넘기기(모든 탭 공용). 한 쪽뿐이면 아무것도 그리지 않는다. */
export function TrialPager({ page, pageCount, total, label, onPage }: Props) {
  if (pageCount <= 1) return null;
  return (
    <nav className={styles.pager} aria-label={label}>
      <button type="button" className="btn" disabled={page === 0} onClick={() => onPage(page - 1)}>
        이전
      </button>
      <span className={styles.pagerInfo} aria-live="polite">
        {page + 1} / {pageCount}
        <span className="muted"> · {total}개</span>
      </span>
      <button type="button" className="btn" disabled={page >= pageCount - 1} onClick={() => onPage(page + 1)}>
        다음
      </button>
    </nav>
  );
}
