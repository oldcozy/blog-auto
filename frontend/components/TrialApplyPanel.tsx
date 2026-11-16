"use client";

import { useState } from "react";

import { TRIAL_STATUS_LABEL, trialApi, type Trial } from "@/lib/api";
import { copyText } from "@/lib/clipboard";

import styles from "./Trials.module.css";

type Props = {
  instruction: string;
  /** 이번에 지시문에 넣은 체험단(목록의 최신 값으로 넘겨받는다). */
  trials: Trial[];
  onUpdated: (trials: Trial[]) => void;
  onClose: () => void;
};

/**
 * 일괄 신청 다음 화면: 1) 지시문 복사 → Aside에 붙여넣고 실행 2) Aside 결과 붙여넣기 또는 3) 상품별로 신청됨/실패 표시.
 * 우리 앱은 신청 버튼을 직접 누르지 않는다. 누르는 것은 사용자가 로그인한 Aside다.
 */
export function TrialApplyPanel({ instruction, trials, onUpdated, onClose }: Props) {
  const [copied, setCopied] = useState<"" | "ok" | "fail">("");
  const [resultText, setResultText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [report, setReport] = useState<{ updated: number; unmatched: string[] } | null>(null);
  const [failingId, setFailingId] = useState<number | null>(null);
  const [failReason, setFailReason] = useState("");

  async function copy() {
    try {
      await copyText(instruction);
      setCopied("ok");
    } catch {
      setCopied("fail");
    }
  }

  async function submitResults() {
    setBusy(true);
    setError("");
    try {
      const result = await trialApi.submitTrialResults(resultText);
      onUpdated(result.updated);
      setReport({ updated: result.updated.length, unmatched: result.unmatched });
      if (result.updated.length > 0 && result.unmatched.length === 0) setResultText("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function mark(id: number, ok: boolean) {
    setBusy(true);
    setError("");
    try {
      const updated = await trialApi.markTrialResult(id, ok, ok ? "" : failReason.trim());
      onUpdated([updated]);
      setFailingId(null);
      setFailReason("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const waiting = trials.filter((t) => t.status === "applying").length;

  return (
    <>
      <section className="card" aria-labelledby="apply-step1">
        <h2 id="apply-step1">
          <span className={styles.stepNo}>1</span>지시문 복사
        </h2>
        <p className="card-sub">
          아래 지시문을 복사해 <strong>Aside에 붙여넣고 실행하세요.</strong> 체험단 {trials.length}개를 차례로 열고 옵션을 골라
          신청해요.
        </p>
        <div className="actions" style={{ marginTop: 0 }}>
          <button type="button" className="btn primary grow" onClick={copy}>
            {copied === "ok" ? "복사했어요 ✓" : "지시문 복사"}
          </button>
        </div>
        {copied === "fail" && (
          <p className="notice error">복사하지 못했어요. 아래 글을 길게 눌러 직접 복사해 주세요.</p>
        )}
        <p className={styles.risk}>
          ⚠ 신청 버튼까지만 누르도록 지시돼 있어요(결제·구매·개인정보 변경 금지). 그래도 쇼핑몰 계정 제재 위험은 사용자 책임이에요.
        </p>
        <details className="fold" style={{ marginTop: 12 }}>
          <summary>지시문 내용 보기</summary>
          <pre className={styles.instruction}>{instruction}</pre>
        </details>
      </section>

      <section className="card" aria-labelledby="apply-step2">
        <h2 id="apply-step2">
          <span className={styles.stepNo}>2</span>결과 붙여넣기
        </h2>
        <p className="card-sub">
          Aside가 끝나고 돌려준 보고를 그대로 붙여넣으면 상품마다 신청함/실패로 바꿔요. 예: &quot;#12 신청완료&quot;, &quot;#13 실패:
          품절&quot;
        </p>
        <label htmlFor="trial-results" className="sr-only">
          Aside 결과 보고
        </label>
        <textarea
          id="trial-results"
          rows={5}
          value={resultText}
          onChange={(e) => setResultText(e.target.value)}
          placeholder={"#12 신청완료 (고른 옵션: M / 블랙)\n#13 실패: 원하는 옵션 품절"}
          disabled={busy}
        />
        <div className="actions">
          <button type="button" className="btn primary grow" disabled={busy || !resultText.trim()} onClick={submitResults}>
            {busy ? "반영하는 중…" : "결과 반영"}
          </button>
        </div>
        {error && <p className="notice error">{error}</p>}
        {report && (
          <div className={`notice ${report.unmatched.length ? "warn" : "ok"}`} role="status">
            <p>
              {report.updated > 0 ? `${report.updated}개를 반영했어요.` : "반영한 상품이 없어요."}
              {report.unmatched.length > 0 && " 아래 줄은 알아보지 못했어요. 아래 3번에서 직접 표시해 주세요."}
            </p>
            {report.unmatched.length > 0 && (
              <ul className={styles.unmatched}>
                {report.unmatched.map((line, i) => (
                  <li key={i}>{line}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>

      <section className="card" aria-labelledby="apply-step3">
        <h2 id="apply-step3">
          <span className={styles.stepNo}>3</span>직접 표시하기
        </h2>
        <p className="card-sub">
          결과 보고가 없거나 일부만 왔으면 상품마다 눌러 주세요. {waiting > 0 ? `아직 ${waiting}개의 결과를 기다려요.` : "모두 표시했어요."}
        </p>
        <ul className={styles.markList}>
          {trials.map((trial) => (
            <li key={trial.id}>
              <div className={styles.markHead}>
                <strong>
                  #{trial.id} {trial.title}
                </strong>
                <span className={`badge ${trial.status === "applied" ? "approved" : trial.status === "failed" ? "failed" : "queued"}`}>
                  {TRIAL_STATUS_LABEL[trial.status]}
                </span>
              </div>
              {trial.status === "failed" && trial.last_error && <p className={styles.errorText}>{trial.last_error}</p>}
              {failingId === trial.id ? (
                <div className={styles.failRow}>
                  <input
                    type="text"
                    value={failReason}
                    maxLength={300}
                    onChange={(e) => setFailReason(e.target.value)}
                    placeholder="실패 이유(선택)"
                    aria-label="실패 이유"
                    autoFocus
                  />
                  <button type="button" className="btn small danger solid" disabled={busy} onClick={() => mark(trial.id, false)}>
                    실패로
                  </button>
                  <button type="button" className="btn small" disabled={busy} onClick={() => setFailingId(null)}>
                    취소
                  </button>
                </div>
              ) : (
                (trial.status === "applying" || trial.status === "applied" || trial.status === "failed") && (
                  <div className={styles.rowActions}>
                    <button
                      type="button"
                      className="btn small soft"
                      disabled={busy || trial.status === "applied"}
                      onClick={() => mark(trial.id, true)}
                    >
                      신청됨
                    </button>
                    <button
                      type="button"
                      className="btn small danger"
                      disabled={busy || trial.status === "failed"}
                      onClick={() => {
                        setFailingId(trial.id);
                        setFailReason("");
                      }}
                    >
                      실패
                    </button>
                  </div>
                )
              )}
            </li>
          ))}
        </ul>
      </section>

      <div className="dock">
        <button type="button" className="btn" onClick={onClose}>
          목록으로 돌아가기
        </button>
      </div>
    </>
  );
}
