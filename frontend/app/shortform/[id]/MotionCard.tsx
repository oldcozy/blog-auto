"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { shortformApi, type Shortform, type ShortformMotion } from "@/lib/api";
import { usePolling } from "@/lib/poll";

import css from "../shortform.module.css";
import { easyWords, plainText } from "../shortformText";
import type { StepProps } from "./common";

const ONLINE_CHECK_MS = 15000;

/** 노트북 움직임 프로그램이 켜져 있는지. 화면을 열어 둔 사이 켜고 끌 수 있어 사람 차례에도 가끔 다시 본다(편 내용은 바꾸지 않는다). */
function useAgentState(sf: Shortform, enabled: boolean): ShortformMotion["agent_state"] {
  const now = sf.motion?.agent_state ?? "off";
  const [state, setState] = useState(now);
  useEffect(() => setState(now), [now]);
  usePolling(
    async (live) => {
      const next = await shortformApi.get(sf.id);
      if (live()) setState(next.motion?.agent_state ?? "off");
      return live();
    },
    ONLINE_CHECK_MS,
    { enabled, key: `motion-${sf.id}` },
  );
  return state;
}

/** [영상 만들기] 옆 "그림에 움직임 넣기". 프로그램이 꺼져 있으면 누르기 전에 알린다. */
export function MotionChoice({ sf, checked, onChange, disabled }: { sf: Shortform; checked: boolean; onChange: (on: boolean) => void; disabled: boolean }) {
  const state = useAgentState(sf, checked);
  return (
    <>
      <label className="check-row">
        <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
        그림에 움직임 넣기
        <span className="hint">물·김·빛처럼 그림에 있는 것이 움직여요. 영상이 나오기까지 더 오래 걸려요.</span>
      </label>
      {checked && state === "memory" && (
        <p className="notice warn" role="status">
          노트북 메모리가 모자라 기다리는 중이에요. 지금 누르면 확대 방식으로 만들어질 수 있어요.
        </p>
      )}
      {checked && state === "off" && (
        <p className="notice warn" role="status">
          움직임 프로그램이 꺼져 있어 확대 방식으로 만들어요. 움직임을 넣으려면 서버 노트북에서 프로그램을 켠 뒤 눌러 주세요.
        </p>
      )}
    </>
  );
}

type Pick = "redo" | "off";

/** 영상 탭: 장면마다 들어간 움직임. 영상 확인에서는 장면을 골라 [움직임 다시]·[움직임 빼기]를 한 번에 한다. */
export function MotionCard({ sf, canEdit, busy, run }: StepProps) {
  const info = sf.motion;
  const editable = canEdit && sf.status === "final_review";
  const state = useAgentState(sf, editable && Boolean(info?.scenes.length));
  const online = state === "on";
  const [picks, setPicks] = useState<Record<number, Pick>>({});
  useEffect(() => setPicks({}), [sf.updated_at]);
  if (!info || info.scenes.length === 0) return null;

  const texts = new Map(sf.scenes.map((s) => [s.n, plainText(s.text).replace(/\n/g, " ")]));
  const numbers = (kind: Pick) => info.scenes.filter((s) => picks[s.n] === kind).map((s) => s.n);
  const redo = numbers("redo");
  const off = numbers("off");
  const toggle = (n: number, kind: Pick) =>
    setPicks((now) => {
      const next = { ...now };
      if (next[n] === kind) delete next[n];
      else next[n] = kind;
      return next;
    });

  return (
    <section className="card" aria-labelledby="motion-heading">
      <h2 id="motion-heading">그림 움직임</h2>
      {info.note && <p className="notice warn">{info.note}</p>}
      {editable && <p className="card-sub">이상한 장면만 골라 주세요. 목소리와 자막은 그대로 두고 영상을 다시 만들어요.</p>}
      <ol className={css.motionList}>
        {info.scenes.map((scene) => (
          <li key={scene.n}>
            <p className={css.motionText}>
              {scene.n}. {texts.get(scene.n)}
            </p>
            <p className={scene.state === "failed" ? "warn-text small" : "muted small"}>
              {easyWords(scene.label)}
              {scene.note && <span className={css.motionNote}>{easyWords(scene.note)}</span>}
            </p>
            {editable && (
              <div className={css.motionPicks}>
                <button type="button" className="chip" aria-pressed={picks[scene.n] === "redo"} disabled={busy || !online} onClick={() => toggle(scene.n, "redo")}>
                  {scene.state === "done" ? "움직임 다시" : "움직임 넣기"}
                </button>
                {scene.state === "done" && (
                  <button type="button" className="chip" aria-pressed={picks[scene.n] === "off"} disabled={busy} onClick={() => toggle(scene.n, "off")}>
                    움직임 빼기
                  </button>
                )}
              </div>
            )}
          </li>
        ))}
      </ol>
      {editable && !online && (
        <p className="hint">
          {state === "memory" ? "노트북 메모리가 모자라 기다리는 중이에요." : "움직임 프로그램이 꺼져 있어요."} 지금은 빼기만 할 수 있어요.
        </p>
      )}
      {editable && redo.length + off.length > 0 && (
        <>
          {sf.muse_voice?.result?.results.some((r) => r.variant === "with_voice") && (
            <p className="hint">새 영상이 만들어지면 예전 목소리 판은 지워져요.</p>
          )}
          <div className="actions">
            <Button disabled={busy} onClick={() => run(() => shortformApi.changeMotion(sf, redo, off))}>
              고른 {redo.length + off.length}장면 바꿔 영상 다시 만들기
            </Button>
          </div>
        </>
      )}
    </section>
  );
}
