"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { shortformApi, type Shortform, type ShortformScene } from "@/lib/api";

import css from "../shortform.module.css";
import type { StepProps } from "./common";

/** ==낱말== 강조가 있는 장면인지(표시 모양은 그대로, 서버 clips.scenes.has_marks와 같은 뜻) */
export const hasMarks = (text: string) => /==[^=]+==/.test(text);

/** 강조 색을 고를 것이 있는 장면인지 */
export const hasAccent = (sf: Shortform, scene: ShortformScene) => hasMarks(scene.text) && Boolean(scene.accent) && Boolean(sf.accents?.length);

/**
 * 장면의 강조 글자 색(이슈 #120): 작은 색 동그라미 6개, 지금 색에 테두리. 누르면 바뀐다(AI 호출·돈 없음).
 * 영상 확인에서 바꾸면 영상을 다시 만들어야 하므로 한 번 확인을 거친다(그림·목소리는 그대로).
 */
export function AccentPicker({ sf, scene, editable, busy, run }: {
  sf: Shortform;
  scene: ShortformScene;
  editable: boolean;
  busy: boolean;
  run: StepProps["run"];
}) {
  const [pending, setPending] = useState<string | null>(null);
  if (!hasAccent(sf, scene) || !sf.accents) return null;
  const current = sf.accents.find((a) => a.name === scene.accent) ?? sf.accents[0];
  const rebuild = sf.status === "final_review";

  async function choose(name: string) {
    if (name === scene.accent) return;
    if (rebuild) {
      setPending(name);
      return;
    }
    await run(() => shortformApi.scene.accent(sf, scene.n, name));
  }

  return (
    <div className={css.accentRow}>
      <span className="muted small">강조 색 · {current.label}</span>
      <span className={css.accentDots} role="group" aria-label={`장면 ${scene.n} 강조 글자 색`}>
        {sf.accents.map((a) => {
          const on = a.name === scene.accent;
          return (
            <button
              key={a.name}
              type="button"
              className={`${css.accentDot}${on ? ` ${css.accentOn}` : ""}`}
              style={{ background: `rgb(${a.rgb.join(",")})` }}
              aria-label={`${a.label} (${a.use})`}
              aria-pressed={on}
              title={`${a.label} · ${a.use}`}
              disabled={!editable || busy}
              onClick={() => choose(a.name)}
            />
          );
        })}
      </span>
      {pending && (
        <span className="small" role="alert">
          영상을 다시 만들어야 해요(그림·목소리는 그대로예요).{" "}
          <Button
            kind="primary"
            small
            grow={false}
            disabled={busy}
            onClick={async () => {
              const name = pending;
              setPending(null);
              await run(() => shortformApi.scene.accent(sf, scene.n, name));
            }}
          >
            바꾸기
          </Button>{" "}
          <Button small grow={false} disabled={busy} onClick={() => setPending(null)}>
            닫기
          </Button>
        </span>
      )}
    </div>
  );
}
