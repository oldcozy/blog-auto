"use client";

import { useId, useState } from "react";

import { Button } from "@/components/ui/Button";
import { shortformApi, type Shortform } from "@/lib/api";
import { DraftKept, DraftNotice, useDraft, usePanelFocus } from "@/lib/draft";

import css from "../shortform.module.css";
import { isDoll, ownPicture, plainText, secondsLabel, waitingToldAbove } from "../shortformText";
import { aiImageApi, aiRedrawable } from "./aiImages";
import { DraftClear } from "./DraftClear";
import type { StepProps } from "./common";
import { wayToVisual } from "./ways";

const WISH_MAX = 200; // 서버 doll.WISH_MAX
const REMAKE_ALL = "인형 장면 전체 다시 짜기";

/** [이 장면 다시 짜기](#179): 바람을 한 줄 적어 그 장면만 다시 짠다. 비워도 된다. 영상 확인에서는 그 장면만 다시 그려 영상을 새로 만든다. */
export function RemakeScene({ sf, n, busy, run }: { sf: Shortform; n: number } & Pick<StepProps, "busy" | "run">) {
  const [open, setOpen] = useState(false);
  const wish = useDraft(`${sf.id}:remake:${sf.scenes.find((scene) => scene.n === n)?.text ?? n}`, "", WISH_MAX);
  const id = useId();
  const panel = usePanelFocus<HTMLDivElement>(open, `${id}-open`);
  if (!open) {
    return (
      <>
        <Button id={`${id}-open`} small grow={false} disabled={busy} onClick={() => setOpen(true)}>
          이 장면 다시 짜기
        </Button>
        <DraftKept draft={wish} />
      </>
    );
  }
  const send = async () => {
    if (await run(() => shortformApi.scene.remake(sf, n, wish.text.trim()))) {
      setOpen(false);
      wish.clear();
    }
  };
  return (
    <div ref={panel} className="confirm neutral" style={{ flexBasis: "100%", minWidth: 0, boxSizing: "border-box" }}>
      <label htmlFor={id}>
        장면 {n}에서 바라는 것 <span className="hint">비워도 돼요. 예: 강아지가 그릇을 물고 가게, 냄비를 더 크게</span>
      </label>
      <input id={id} type="text" disabled={busy} {...wish.input} />
      <DraftNotice draft={wish} />
      <p className="hint">
        {sf.status === "final_review"
          ? "이 장면만 다시 짜서 그리고 영상을 새로 만들어요. 다른 장면과 목소리·자막은 그대로예요. 잘 안 되면 지금 영상이 그대로 남아요."
          : "이 장면만 다시 짜서 한 장을 새로 그려요."}{" "}
        등장인물의 생김새(색·옷)는 편 전체에서 같아서 여기서는 바뀌지 않아요.{" "}
        {aiRedrawable(sf).length > 0 && <>{wayToVisual(sf)}[{REMAKE_ALL}]에서 바꿀 수 있어요.</>}
      </p>
      <div className="actions">
        <Button small disabled={busy} onClick={send}>
          다시 짜기
        </Button>
        <Button
          small
          disabled={busy}
          onClick={() => setOpen(false)}
        >
          닫기
        </Button>
        <DraftClear fields={[[wish, ""]]} inputId={id} disabled={busy} />
      </div>
    </div>
  );
}

/** [인형 장면 전체 다시 짜기](#185): 등장인물부터 새로 정한다. 생김새를 바꾸는 길은 이것뿐이라 바람을 한 줄 받는다. */
export function RemakeAll({ sf, what, count, disabled, run }: { sf: Shortform; what: string; count: number; disabled: boolean } & Pick<StepProps, "run">) {
  const [open, setOpen] = useState(false);
  const wish = useDraft(`${sf.id}:remake-all`, "", WISH_MAX);
  const panel = usePanelFocus<HTMLDivElement>(open, "wish-all-open");
  if (!open) {
    return (
      <>
        <Button id="wish-all-open" small disabled={disabled} onClick={() => setOpen(true)}>
          {REMAKE_ALL}
        </Button>
        <DraftKept draft={wish} />
      </>
    );
  }
  const send = async () => {
    if (await run(() => aiImageApi.redrawAll(sf, wish.text.trim()))) {
      setOpen(false);
      wish.clear();
    }
  };
  return (
    <div ref={panel} className="confirm neutral" style={{ flexBasis: "100%", minWidth: 0, boxSizing: "border-box" }}>
      <p>{what}</p>
      <label htmlFor="wish-all">
        바라는 것 <span className="hint">비워도 돼요. 예: 강아지를 하얀색으로, 엄마는 파란 옷</span>
      </label>
      <input id="wish-all" type="text" disabled={disabled} {...wish.input} />
      <DraftNotice draft={wish} />
      <div className="actions">
        <Button small disabled={disabled} onClick={send}>
          {count}장면 다시 짜기
        </Button>
        <Button
          small
          disabled={disabled}
          onClick={() => setOpen(false)}
        >
          닫기
        </Button>
        <DraftClear fields={[[wish, ""]]} inputId="wish-all" disabled={disabled} />
      </div>
    </div>
  );
}

/** 노트북 프로그램이 꺼졌거나 예전 것이라 기다리는 까닭(서버 doll.agent_note). 맨 위 진행 칸이 이미 말하면 또 말하지 않는다(#205). */
export function DollWaiting({ sf }: { sf: Shortform }) {
  const waiting = sf.motion?.doll?.waiting;
  if (!waiting || waitingToldAbove(sf)) return null;
  return (
    <p className="notice warn" role="status">
      {waiting}
    </p>
  );
}

/** 그림을 보고 고친 것(#186·#191): 짧은 한 줄. 더 있으면 눌러서 지적을 모두 본다. */
export function Looked({ line, more }: { line: string; more?: string[] }) {
  if (!more?.length) {
    return (
      <p className="muted small" style={{ margin: "4px 0", overflowWrap: "anywhere" }}>
        {line}
      </p>
    );
  }
  return (
    <details>
      <summary className="muted small" style={{ fontWeight: 400, overflowWrap: "anywhere" }}>
        <span style={{ minWidth: 0 }}>{line}</span>
      </summary>
      <ul className="muted small" style={{ margin: "0 0 6px", paddingLeft: 18, overflowWrap: "anywhere" }}>
        {more.map((text) => (
          <li key={text}>{text}</li>
        ))}
      </ul>
    </details>
  );
}

/** 화질마다, 장면마다 걸린 시간(서버 노트북의 빠르기를 보려고 남긴다). 만드는 데는 필요 없는 말이라 접어 둔다(#205). */
function Times({ sf }: { sf: Shortform }) {
  const times = sf.motion?.doll?.times;
  const rows = [
    ["저화질", times?.draft],
    ["고화질", times?.high],
  ] as const;
  const shown = rows.filter(([, t]) => t);
  const each = sf.motion?.scenes.filter((scene) => scene.more) ?? [];
  if (!shown.length && !each.length) return null;
  return (
    <details className="fold">
      <summary>자세히: 그리는 데 걸린 시간</summary>
      {shown.map(([label, t]) => (
        <p key={label} className="muted small" style={{ margin: 0 }}>
          {label} {t!.scenes}장면 {secondsLabel(Math.round(t!.total))} · 준비 {secondsLabel(Math.round(t!.prepare))} · 그리기 {secondsLabel(Math.round(t!.draw))} · 한 장 평균{" "}
          {t!.frame.toFixed(2)}초
        </p>
      ))}
      {each.map((scene) => (
        <p key={scene.n} className="muted small" style={{ margin: 0 }}>
          장면 {scene.n} {scene.more}
        </p>
      ))}
    </details>
  );
}

/** 영상 탭의 인형 장면 칸(#179): 장면마다 어디까지 그렸는지·걸린 시간, 영상 확인에서는 한 장면만 다시 짜기. */
export function DollCard({ sf, canEdit, busy, run }: StepProps) {
  const info = sf.motion;
  if (!isDoll(sf) || !info || info.scenes.length === 0) return null;
  const editable = canEdit && sf.status === "final_review";
  const texts = new Map(sf.scenes.map((s) => [s.n, plainText(s.text).replace(/\n/g, " ")]));
  const looked = new Map(sf.visuals.map((v) => [v.n, v]));
  // 같은 까닭은 한 번만(#205): 맨 위 안내나 앞 장면이 말했으면 "못 그림"만
  const told = (n: number, note: string) => sf.error.includes(note) || info.scenes.find((s) => s.state === "failed" && s.note === note)!.n !== n;
  return (
    <section className="card" aria-labelledby="doll-heading">
      <h2 id="doll-heading">인형 장면</h2>
      {info.note && <p className="notice warn">{info.note}</p>}
      <DollWaiting sf={sf} />
      {editable && <p className="card-sub">마음에 안 드는 장면만 다시 짤 수 있어요.</p>}
      <ol className={css.motionList}>
        {info.scenes.map((scene) => (
          <li key={scene.n}>
            <p className={css.motionText}>
              {scene.n}. {texts.get(scene.n)}
            </p>
            <p className={scene.state === "failed" ? "warn-text small" : "muted small"}>
              {scene.label}
              {scene.note && !(scene.state === "failed" && told(scene.n, scene.note)) && <span className={css.motionNote}>{scene.note}</span>}
            </p>
            {scene.state === "done" && looked.get(scene.n)?.looked && <Looked line={looked.get(scene.n)!.looked!} more={looked.get(scene.n)!.looked_more} />}
            {editable && !ownPicture(sf, scene.n) && (
              <div className={css.motionPicks}>
                <RemakeScene sf={sf} n={scene.n} busy={busy} run={run} />
              </div>
            )}
          </li>
        ))}
      </ol>
      <Times sf={sf} />
    </section>
  );
}
