"use client";

import Link from "next/link";
import { useRef, useState } from "react";

import { trialApi, type TrialAgentStatus, type TrialExecution, type TrialSettings } from "@/lib/api";

import { FINISHED, newRequestId, policyText } from "./TrialAgentPanel";
import { APPLY_BUSY_NOTE } from "./TrialStatusStrip";
import { isValidDelay, readDelay } from "./TrialTools";
import styles from "./Trials.module.css";

const LIMIT = 100; // 에이전트 신청 한 묶음 최대

type Props = {
  ids: number[];
  /** 고른 것 중 옵션이 비어 신청할 수 없는 상품 수. */
  missingOptions: number;
  settings: TrialSettings | null;
  /** 옵션 저장이 끝나기를 기다린다(실패하면 throw). */
  beforeStart: () => Promise<void>;
  /** 작업을 만들었을 때(체크를 모두 풀고 목록·상태 줄을 다시 읽는다). */
  onStarted: (execution: TrialExecution) => void;
  /** 내 신청 작업이 아직 끝나지 않음(상태 줄 폴링 기준): 버튼을 끄고 이유를 보인다. */
  applyBusy?: boolean;
  /** 지금 신청 마감이 지났는지(보내기 직전에 다시 본다). */
  isClosed?: (id: number) => boolean;
  /** 보내기 직전 마감이 지난 상품을 찾았을 때(목록이 그 체크를 풀게 한다). */
  onClosed?: () => void;
};

/**
 * 하단 막대: 'N개 선택 · [N개 신청하기]'. 누르면 막대 안에 확인 창(선택 수·동의 대행·배송·대기 시간)을 열고
 * [신청 시작]으로 바로 신청 작업을 만든다. 진행 상태·중단·이어서 신청은 맨 위 상태 줄이 맡는다.
 */
export function TrialApplyDock({ ids, missingOptions, settings, beforeStart, onStarted, isClosed, onClosed, applyBusy = false }: Props) {
  const [open, setOpen] = useState(false);
  const [agent, setAgent] = useState<TrialAgentStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const busyRef = useRef(false);
  const requestRef = useRef<{ signature: string; id: string } | null>(null);
  const delay = open ? readDelay() : null;

  async function openConfirm() {
    setOpen(true);
    setError("");
    try {
      setAgent(await trialApi.agentStatus());
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const job = agent?.execution ?? null;
  const running = applyBusy || Boolean(job && !FINISHED.includes(job.status));
  const problems = [
    ids.length > LIMIT ? `한 번에 최대 ${LIMIT}개까지 신청할 수 있어요. 체크를 ${ids.length - LIMIT}개 줄여 주세요.` : "",
    missingOptions > 0
      ? `옵션이 빈 상품 ${missingOptions}개가 있어요. 카드에 옵션을 적거나, 체험단 설정에 옵션 고르는 기준을 적거나, 체크를 풀어 주세요.`
      : "",
    agent && !agent.connected ? "PC 실행기가 연결되지 않았어요. PC에서 연결기를 켠 뒤 신청해 주세요." : "",
    running ? "진행 중인 신청이 끝나야 새로 신청할 수 있어요(맨 위 상태 줄)." : "",
    delay && !isValidDelay(delay) ? "체험단 설정의 대기 시간을 확인해 주세요." : "",
  ].filter(Boolean);
  const canStart = Boolean(agent) && !busy && problems.length === 0;

  async function start() {
    if (busyRef.current || !canStart || !delay) return;
    busyRef.current = true;
    setBusy(true);
    setError("");
    try {
      await beforeStart();
      // 화면을 켜 둔 사이 마감이 지난 상품이 있으면 보내지 않고 체크를 풀어 다시 확인받는다
      // (확인 창의 개수와 실제로 보내는 상품이 같게)
      const closed = isClosed ? ids.filter(isClosed).length : 0;
      if (closed > 0) {
        onClosed?.();
        setError(`그 사이 신청 마감이 지난 ${closed}개의 체크를 풀었어요. 개수를 확인하고 다시 눌러 주세요.`);
        return;
      }
      const signature = JSON.stringify([ids, delay.min, delay.max]);
      // 응답이 유실되어도 같은 요청 번호로 보내 중복 실행을 막는다.
      if (requestRef.current?.signature !== signature) requestRef.current = { signature, id: newRequestId() };
      const execution = await trialApi.startAgent({
        ids,
        request_id: requestRef.current.id,
        delay_min_seconds: delay.min,
        delay_max_seconds: delay.max,
        pilot_confirmed: true,
      });
      requestRef.current = null;
      setOpen(false);
      onStarted(execution);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  return (
    <div className="dock">
      <div className={styles.dockInner}>
        {open && (
          <div id="trial-apply" className={styles.applyConfirm} role="dialog" aria-label="신청 확인">
            <p>
              <strong>선택 {ids.length}개를 Aside가 실제로 신청해요.</strong>
            </p>
            <p className={styles.applyPolicy}>
              {policyText(settings) || "설정을 불러오지 못했어요"}
              {delay && isValidDelay(delay) && ` · 대기 ${delay.min}~${delay.max}초`}{" "}
              <Link href="/trials/settings" className="link-btn">
                체험단 설정에서 바꾸기
              </Link>
            </p>
            {!agent && !error && <p className="hint">PC 연결 상태를 확인하는 중…</p>}
            {problems.map((p) => (
              <p key={p} className="warn-text">
                {p}
              </p>
            ))}
            {error && (
              <p className="warn-text" role="alert">
                {error}
              </p>
            )}
          </div>
        )}
        <div className={styles.dockRow}>
          {open ? (
            <>
              <button type="button" className="btn" disabled={busy} onClick={() => setOpen(false)}>
                취소
              </button>
              <button type="button" className="btn primary" disabled={!canStart} onClick={start}>
                {busy ? "신청 만드는 중…" : "신청 시작"}
              </button>
            </>
          ) : (
            <>
              <span className={styles.dockCount}>{ids.length}개 선택</span>
              <button type="button" className="btn primary" disabled={applyBusy} onClick={openConfirm}>
                {ids.length}개 신청하기
              </button>
            </>
          )}
        </div>
        {!open && applyBusy && <p className={styles.dockNote}>{APPLY_BUSY_NOTE}(맨 위 상태 줄)</p>}
        {!open && missingOptions > 0 && (
          <p className={styles.dockNote}>옵션이 빈 상품 {missingOptions}개는 옵션이나 옵션 고르는 기준을 적어야 신청할 수 있어요.</p>
        )}
      </div>
    </div>
  );
}
