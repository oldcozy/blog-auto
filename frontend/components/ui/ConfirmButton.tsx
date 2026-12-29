"use client";

import { useState } from "react";

import { Button } from "./Button";

/**
 * 확인을 한 번 거치는 버튼(docs/ui-rules.md "지우기·취소"). 누르면 그 자리에 확인 상자가 열린다.
 * - tone="danger"(기본): 지우기. 빨간 글자 버튼, 확인 문구는 "<what> 되돌릴 수 없어요." + [지우기]/[닫기]
 * - tone="cancel": 진행 중인 일 취소. 보조 버튼 모양(지우기와 다르게), 확인 문구는 what 그대로
 * 상자를 닫는 버튼은 늘 [닫기]다. [그만두기]는 하던 일을 멈추는 버튼으로 읽힌다(#205).
 * onConfirm이 실패하면 onError로 알리고 확인 상자는 닫는다.
 */
export function ConfirmButton({
  label,
  what,
  confirmLabel,
  tone = "danger",
  disabled,
  onConfirm,
  onError,
}: {
  /** 버튼 이름. 예: "클립 지우기", "뮤즈 영상 지우기", "뮤즈 요청 취소" */
  label: string;
  /** 무엇이 지워지는지(또는 취소하면 어떻게 되는지) 한두 문장 */
  what: string;
  /** 확인 상자의 실행 버튼 이름(기본: 지우기는 "지우기", 취소는 label) */
  confirmLabel?: string;
  tone?: "danger" | "cancel";
  disabled?: boolean;
  onConfirm: () => Promise<unknown> | unknown;
  onError?: (message: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [working, setWorking] = useState(false);
  const danger = tone === "danger";

  async function run() {
    setWorking(true);
    try {
      await onConfirm();
      setOpen(false);
    } catch (e) {
      onError?.((e as Error).message);
      setOpen(false);
    } finally {
      setWorking(false);
    }
  }

  if (!open) {
    return (
      <Button kind={danger ? "danger" : "secondary"} small disabled={disabled} onClick={() => setOpen(true)}>
        {label}
      </Button>
    );
  }
  return (
    <div className={danger ? "confirm" : "confirm neutral"} role="alertdialog" aria-label={label} style={{ flexBasis: "100%" }}>
      <p>{danger ? `${what} 되돌릴 수 없어요.` : what}</p>
      <div className="actions">
        <Button kind={danger ? "danger" : "primary"} small disabled={working || disabled} onClick={run}>
          {working ? (danger ? "지우는 중…" : "하는 중…") : (confirmLabel ?? (danger ? "지우기" : label))}
        </Button>
        <Button small disabled={working} onClick={() => setOpen(false)}>
          닫기
        </Button>
      </div>
    </div>
  );
}
