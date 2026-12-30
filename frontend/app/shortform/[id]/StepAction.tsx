"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { Button } from "@/components/ui/Button";
import { usePanelFocus } from "@/lib/draft";

import css from "../shortform.module.css";
import type { StepProps } from "./common";

/** 주 버튼 자리(#208). "dock": 화면 아래에 늘 보이는 띠(안 2, 지금 정한 것), "top": 맨 위 "지금 할 일" 칸 안(안 1). 이 값 하나만 바꾸면 네 화면이 같이 바뀐다. */
const PLACE: "dock" | "top" = "dock";

/** 같은 자리에 다른 주 버튼이나 확인 상자가 막 나왔을 때, 앞 버튼을 두 번 누른 것이 새 버튼에 들어가지 않게 잠깐 받지 않는다. */
const SETTLE_MS = 600;
/** 글 칸을 떠난 뒤 띠를 다시 붙이기까지. 바로 붙이면 [저장]을 누르는 손가락 밑으로 띠가 들어와 누른 것이 사라진다. */
const RETURN_MS = 400;
const KEYBOARD_MIN = 120; // 화면 높이가 이만큼 넘게 바뀌면 휴대폰 자판이 오르내린 것

export type MainButton = {
  label: string;
  /** 거절되면 false(까닭은 page.tsx가 맨 위에 보인다) */
  press: () => Promise<boolean>;
  /** 누르면 먼저 물을 것 */
  confirm?: { what: string; label: string };
};

export type Blocked = {
  /** 맨 위 칸에 줄마다 */
  why: ReactNode[];
  /** 띠에 한 줄로 */
  short: string;
  /** 푸는 곳으로 가는 길 */
  way?: { label: string; go: () => void };
};

/** 그 자리로 가서 초점까지 옮긴다. */
export function jumpTo(target: string | HTMLElement | null) {
  const found = typeof target === "string" ? document.getElementById(target) : target;
  found?.scrollIntoView({ block: "center" });
  found?.focus({ preventScroll: true });
}

/** 휴대폰 자판으로 글을 적는 중인가. 그동안 띠를 화면에 붙이지 않아야 적는 칸과 [저장]을 가리지 않는다. */
function useTyping(): boolean {
  const [typing, setTyping] = useState(false);
  useEffect(() => {
    const small = window.matchMedia("(pointer: coarse), (max-height: 560px)");
    const view = window.visualViewport;
    let height = view?.height ?? 0;
    let timer = 0;
    const writing = () => small.matches && Boolean(document.activeElement?.matches(":read-write"));
    const look = () => {
      window.clearTimeout(timer);
      if (writing()) setTyping(true);
      else timer = window.setTimeout(() => setTyping(writing()), RETURN_MS);
    };
    const resized = () => {
      const change = (view?.height ?? 0) - height;
      if (Math.abs(change) < KEYBOARD_MIN) return;
      height += change;
      if (change > 0) setTyping(false); // 글 칸에 둔 채 자판만 내렸다
      else look();
    };
    document.addEventListener("focusin", look);
    document.addEventListener("focusout", look);
    view?.addEventListener("resize", resized);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("focusin", look);
      document.removeEventListener("focusout", look);
      view?.removeEventListener("resize", resized);
    };
  }, []);
  return typing;
}

/** 주 버튼 하나. 물을 것이 있으면 그 자리에 확인 상자가 열린다. */
function Main({ button, disabled, describedBy }: { button: MainButton; disabled: boolean; describedBy?: string }) {
  const [asking, setAsking] = useState(false);
  const [working, setWorking] = useState(false);
  const since = useRef(0);
  useEffect(() => {
    since.current = performance.now();
  }, []);
  const open = asking && Boolean(button.confirm);
  const panel = usePanelFocus<HTMLDivElement>(open, "step-main");
  const settling = () => performance.now() - since.current < SETTLE_MS;
  const send = async () => {
    setWorking(true);
    const done = await button.press();
    setWorking(false);
    setAsking(false);
    // 못 한 까닭은 맨 위에 나온다: 어디까지 내려와 있든 보이게 데려간다
    if (!done) window.setTimeout(() => jumpTo("step-alert"), 0);
  };
  if (open && button.confirm) {
    return (
      <div ref={panel} tabIndex={-1} className={`confirm neutral ${css.stepAsk}`} role="alertdialog" aria-label={button.label}>
        <p>{button.confirm.what}</p>
        <div className="actions">
          <Button kind="primary" small disabled={disabled || working} onClick={() => !settling() && send()}>
            {working ? "하는 중…" : button.confirm.label}
          </Button>
          <Button small disabled={working} onClick={() => setAsking(false)}>
            닫기
          </Button>
        </div>
      </div>
    );
  }
  return (
    <Button
      id="step-main"
      kind="primary"
      disabled={disabled || working}
      aria-describedby={describedBy}
      onClick={() => {
        if (settling()) return;
        if (button.confirm) {
          since.current = performance.now();
          setAsking(true);
        } else send();
      }}
    >
      {button.label}
    </Button>
  );
}

/**
 * 단계 맨 위의 "지금 할 일" 칸과 주 버튼(#208). 단계는 할 일·누르면 시작되는 것·버튼·누를 수 없는 까닭만 넘기고, 버튼 자리는 PLACE가 정한다.
 * 사람이 할 일이 있는 단계에서만 그린다: 하는 중·다른 사람의 편·그만둔 편·지난 단계를 보는 중에는 부르지 않는다(빈 띠도 없다).
 * 기다리기만 하면 되는 때(button 없음)에는 칸만 있고 띠는 없다. bare는 칸 없이 띠만(새 숏폼 화면, #211). children은 버튼에 딸린 고르기(목소리 맡기기, 움직임)와 접어 둔 설명.
 */
export function StepAction({ todo = "", starts, button, blocked, busy, dock, bare = false, children }: Pick<StepProps, "busy" | "dock"> & {
  todo?: string;
  bare?: boolean;
  starts?: ReactNode;
  button?: MainButton;
  blocked?: Blocked;
  children?: ReactNode;
}) {
  const typing = useTyping();
  const way = blocked?.way && (
    <button type="button" className={`link-btn ${css.stepWay}`} onClick={blocked.way.go}>
      {blocked.way.label}
    </button>
  );
  const main = button && (
    <Main key={button.label} button={button} disabled={busy || Boolean(blocked)} describedBy={blocked ? "step-why" : starts && !bare ? "step-starts" : undefined} />
  );
  return (
    <>
      {!bare && (
        <section className="card" aria-labelledby="todo-heading">
          <h2 id="todo-heading">{button ? `지금 할 일: ${todo}` : todo}</h2>
          {blocked && (
            <div className="notice warn" role="note" id={PLACE === "top" ? "step-why" : undefined}>
              {blocked.why.length > 1 ? (
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {blocked.why.map((why, i) => (
                    <li key={i}>{why}</li>
                  ))}
                </ul>
              ) : (
                blocked.why[0]
              )}
              {way && <div>{way}</div>}
            </div>
          )}
          {starts && (
            <p className="card-sub" id="step-starts">
              {starts}
            </p>
          )}
          {children}
          {PLACE === "top" && main && (
            <div className="actions" style={{ marginTop: 12 }}>
              {main}
            </div>
          )}
        </section>
      )}
      {PLACE === "dock" &&
        main &&
        dock &&
        createPortal(
          <div className={`dock ${typing ? css.stepDockAway : css.stepDock}`}>
            <div className={css.stepDockInner}>
              {blocked && (
                <p className={css.stepWhy}>
                  <span id="step-why">{blocked.short}</span> {way}
                </p>
              )}
              {main}
            </div>
          </div>,
          dock,
        )}
    </>
  );
}
