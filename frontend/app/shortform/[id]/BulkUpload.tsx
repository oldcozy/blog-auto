"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/Button";
import { SHORTFORM_UPLOAD, isConflict, shortformApi, type Shortform } from "@/lib/api";
import { usePanelFocus } from "@/lib/draft";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import css from "../shortform.module.css";
import { plainText } from "../shortformText";
import { aiFillable, aiImageApi } from "./aiImages";
import type { StepProps } from "./common";
import { StepAction, jumpTo } from "./StepAction";

/** 고른 파일 하나. error는 올리지 못한 까닭. */
type Picked = { key: number; file: File; url: string; video: boolean; error: string };
/** 장면 번호 → 넣을 파일, 그리고 들어갈 장면이 없는 파일들. */
type Plan = { at: Record<number, Picked>; extra: Picked[] };
type Going = { k: number; total: number; n: number; ratio: number };

const TAKEN = "그사이 이 장면에 다른 것이 들어가서 올리지 않았어요.";
const EMPTY: Plan = { at: {}, extra: [] };
/** 보이는 차례 한 줄. n이 null이면 들어갈 장면이 없는 파일. */
type Row = { n: number | null; item: Picked | null };

/** 지금 빈 장면과 맞춘 차례. 고른 사이 다른 것이 들어간 장면의 파일은 "남는 파일"로 간다. */
function rowsOf(plan: Plan, empty: number[]): Row[] {
  const lost = Object.entries(plan.at).filter(([n]) => !empty.includes(Number(n)));
  return [...empty.map((n) => ({ n, item: plan.at[n] ?? null })), ...[...lost.map(([, item]) => item), ...plan.extra].map((item) => ({ n: null, item }))];
}

function planOf(rows: Row[]): Plan {
  const plan: Plan = { at: {}, extra: [] };
  for (const { n, item } of rows) {
    if (!item) continue;
    if (n === null) plan.extra.push(item);
    else plan.at[n] = item;
  }
  return plan;
}

export type Bulk = {
  rows: Row[];
  /** 장면에 들어갈 파일 수 */
  ready: number;
  /** 들어갈 장면이 없는 파일 수 */
  left: number;
  failed: number;
  /** "영상" 또는 섞였으면 "파일" */
  noun: string;
  going: Going | null;
  /** 파일 창을 연다. n을 주면 그 장면부터 채운다. */
  pick: (n?: number) => void;
  move: (index: number, step: -1 | 1) => void;
  drop: (index: number) => void;
  clear: () => void;
  send: () => Promise<boolean>;
  /** 파일 창과 화면 읽기용 알림. 화면에 늘 하나 있다 */
  input: ReactNode;
};

/**
 * 파일 여러 개를 빈 장면에 차례로 올리기(#216). 서버에는 "장면 하나 올리기"를 하나씩 부른다.
 * 이미 그림·영상이 있는 장면은 고르지 않고, 올리기 직전에도 비었는지 다시 본다. 다른 탭을 보고 와도 고른 파일이 남게 page.tsx가 쥔다.
 */
export function useBulkUpload(sf: Shortform | null, { run, accept }: Pick<StepProps, "run" | "accept">): Bulk {
  const [plan, setPlan] = useState<Plan>(EMPTY);
  const [going, setGoing] = useState<Going | null>(null);
  const [said, setSaid] = useState("");
  const [started, setStarted] = useState(false); // 올리기 시작한 뒤에는 뒤의 파일을 당기지 않는다(이미 올린 것과 어긋난다)
  const input = useRef<HTMLInputElement>(null);
  const from = useRef<number | undefined>(undefined);
  const keys = useRef(0);
  const urls = useRef(new Set<string>());
  useEffect(() => {
    const all = urls.current;
    return () => all.forEach((url) => URL.revokeObjectURL(url));
  }, []);

  const empty = sf ? aiFillable(sf) : [];
  const rows = rowsOf(plan, empty);
  const files = rows.flatMap((row) => (row.item ? [row.item] : []));
  const targets = rows.filter((row): row is { n: number; item: Picked } => row.n !== null && row.item !== null);
  useLeaveGuard(
    files.length > 0,
    going ? "아직 올리는 중이에요. 나가면 남은 파일은 올라가지 않아요. 나갈까요?" : "고른 파일을 아직 올리지 않았어요. 나가면 다시 골라야 해요. 나갈까요?",
  );

  const forget = (item: Picked) => {
    URL.revokeObjectURL(item.url);
    urls.current.delete(item.url);
  };

  function add(list: File[]) {
    if (!list.length) return;
    const fresh = list.map((file): Picked => {
      const url = URL.createObjectURL(file);
      urls.current.add(url);
      return { key: (keys.current += 1), file, url, video: file.type.startsWith("video/") || /\.(mp4|mov|webm)$/i.test(file.name), error: "" };
    });
    const next = rows.filter((row) => row.n !== null).map((row) => ({ ...row }));
    const waiting = [...fresh];
    const start = from.current === undefined ? 0 : next.findIndex((row) => row.n === from.current);
    // 누른 장면부터 끝까지, 그래도 남으면 앞의 빈 장면에
    for (const row of [...next.slice(Math.max(start, 0)), ...next.slice(0, Math.max(start, 0))]) {
      if (!row.item && waiting.length) row.item = waiting.shift()!;
    }
    const over: Row[] = [...rows.filter((row) => row.n === null), ...waiting.map((item) => ({ n: null, item }))];
    setPlan(planOf([...next, ...over]));
    if (!files.length) window.setTimeout(() => jumpTo("bulk-heading"), 0);
    setSaid(`파일 ${list.length}개를 골랐어요.${over.length ? ` 들어갈 장면이 없는 파일이 ${over.length}개 있어요.` : ""}`);
  }

  function move(index: number, step: -1 | 1) {
    const to = index + step;
    if (!rows[index]?.item || !rows[to]) return;
    const next = rows.map((row) => ({ ...row }));
    [next[index].item, next[to].item] = [next[to].item, next[index].item];
    setPlan(planOf(next));
    setSaid(rows[to].n === null ? "들어갈 장면이 없는 파일로 옮겼어요." : `장면 ${rows[to].n} 자리로 옮겼어요.`);
  }

  function drop(index: number) {
    const item = rows[index]?.item;
    if (!item) return;
    forget(item);
    const items = rows.map((row) => row.item);
    if (started) items[index] = null;
    else items.splice(index, 1);
    setPlan(planOf(rows.map((row, i) => ({ n: row.n, item: items[i] ?? null }))));
    setSaid(started ? `${item.file.name}을 뺐어요.` : `${item.file.name}을 뺐어요. 뒤의 파일을 한 칸씩 당겼어요.`);
  }

  function clear() {
    files.forEach(forget);
    setPlan(EMPTY);
    setStarted(false);
    setSaid("고른 파일을 모두 뺐어요.");
  }

  /** 하나 올리기. 그사이 편이 바뀌었으면(409) 새로 읽어 그 장면이 아직 비었을 때만 한 번 더 한다. */
  async function sendOne(now: Shortform, n: number, file: File, onRatio: (ratio: number) => void): Promise<Shortform> {
    if (!aiFillable(now).includes(n)) throw new Error(TAKEN); // 앞의 파일을 올리다 편을 새로 읽었을 수 있다
    try {
      return await shortformApi.scene.upload(now, n, file, onRatio);
    } catch (e) {
      const lost = !isConflict(e) && (e as { status?: number }).status === 0; // 응답을 못 받았다: 올라갔을 수도 있다
      if (!isConflict(e) && !lost) throw e;
      const fresh = await shortformApi.get(now.id).catch(() => {
        throw e;
      });
      accept(fresh);
      if (lost) {
        if (!aiFillable(fresh).includes(n)) return fresh;
        throw e;
      }
      if (fresh.status !== "voice_wait") throw e;
      if (!aiFillable(fresh).includes(n)) throw new Error(TAKEN);
      return shortformApi.scene.upload(fresh, n, file, onRatio);
    }
  }

  async function send(): Promise<boolean> {
    if (!sf || !targets.length) return true;
    setStarted(true);
    setPlan(planOf(rows.map((row) => ({ n: row.n, item: row.item && { ...row.item, error: "" } }))));
    const total = targets.length;
    let now = sf;
    let failed = 0;
    const done = await run(async () => {
      for (const [index, { n, item }] of targets.entries()) {
        setGoing({ k: index + 1, total, n, ratio: 0 });
        try {
          const next = await sendOne(now, n, item.file, (ratio) => setGoing({ k: index + 1, total, n, ratio }));
          now = next;
          accept(next);
          setPlan((old) => {
            const at = { ...old.at };
            delete at[n];
            return { ...old, at };
          });
          forget(item);
        } catch (e) {
          failed += 1;
          const error = (e as Error).message;
          setPlan((old) => (old.at[n] ? { ...old, at: { ...old.at, [n]: { ...old.at[n], error } } } : old));
          now = await shortformApi.get(now.id).catch(() => now); // 다음 파일은 지금 값으로 이어 간다
          accept(now);
          if (now.status !== "voice_wait") throw new Error(`${total}개 가운데 ${index}번째까지 하고 멈췄어요. ${error}`);
        }
      }
      if (failed) throw new Error(`${total}개 가운데 ${failed}개를 올리지 못했어요. 아래 목록에 까닭이 있어요. 나머지는 올렸어요.`);
    });
    setGoing(null);
    if (done) {
      setSaid(`${total}개를 모두 올렸어요.`);
      window.setTimeout(() => jumpTo("todo-heading"), 0);
    }
    return done;
  }

  return {
    rows,
    ready: targets.length,
    left: rows.filter((row) => row.n === null).length,
    failed: files.filter((item) => item.error).length,
    noun: files.length > 0 && files.every((item) => item.video) ? "영상" : "파일",
    going,
    pick: (n) => {
      from.current = n;
      input.current?.click();
    },
    move,
    drop,
    clear,
    send,
    input: (
      <>
        <p className="sr-only" role="status">
          {said}
        </p>
        <input
          ref={input}
          type="file"
          hidden
          multiple
          aria-label="장면에 넣을 파일"
          accept={SHORTFORM_UPLOAD.visualAccept}
          onChange={(e) => {
            add([...(e.target.files ?? [])]);
            e.target.value = "";
          }}
        />
      </>
    ),
  };
}

/** 차례 한 줄: 그림, 장면 번호와 문장, [위로]·[아래로]. 고른 파일의 차례와 올린 뒤의 차례가 같이 쓴다. */
function OrderRow({ id, media, head, text, up, down, onMove, children }: {
  id: string;
  media: ReactNode;
  head: ReactNode;
  text: string;
  /** 누를 수 있으면 true. undefined면 그 줄에는 옮길 것이 없다 */
  up?: boolean;
  down?: boolean;
  onMove: (step: -1 | 1) => void;
  children?: ReactNode;
}) {
  return (
    <li className={css.orderRow}>
      {media}
      <div style={{ minWidth: 0 }}>
        <div className={css.sceneHead}>{head}</div>
        {text && <p className={css.orderText}>{text}</p>}
        <div className="actions" style={{ marginTop: 6 }}>
          {up !== undefined && (
            <Button id={`${id}-up`} small grow={false} disabled={!up} onClick={() => onMove(-1)}>
              위로
            </Button>
          )}
          {down !== undefined && (
            <Button id={`${id}-down`} small grow={false} disabled={!down} onClick={() => onMove(1)}>
              아래로
            </Button>
          )}
          {children}
        </div>
      </div>
    </li>
  );
}

/** 옮긴 줄을 초점이 따라간다: 같은 쪽 버튼, 끝에 닿아 꺼졌으면 반대쪽 버튼. */
function follow(id: string, step: -1 | 1) {
  window.setTimeout(() => {
    const [same, other] = (step < 0 ? ["up", "down"] : ["down", "up"]).map((side) => document.getElementById(`${id}-${side}`) as HTMLButtonElement | null);
    (same && !same.disabled ? same : other)?.focus();
  }, 0);
}

const textOf = (sf: Shortform, n: number | null) => plainText(sf.scenes.find((s) => s.n === n)?.text ?? "").replace(/\n/g, " ");

/** 고른 파일이 어느 장면으로 가는지. 올리기 전에 순서를 바꾸거나 뺀다. */
export function BulkList({ sf, bulk, busy }: Pick<StepProps, "sf" | "busy"> & { bulk: Bulk }) {
  const { rows, left, going } = bulk;
  return (
    <section className="card" aria-labelledby="bulk-heading">
      <h2 id="bulk-heading" tabIndex={-1}>
        올릴 순서
      </h2>
      {left > 0 && (
        <p className="notice warn" role="note">
          들어갈 빈 장면이 없는 {bulk.noun}이 {left}개 있어요. 이 {bulk.noun}은 올리지 않아요. 쓰려면 위로 옮겨 주세요.
        </p>
      )}
      <ol className={css.sceneList}>
        {rows.map(({ n, item }, index) => (
          <OrderRow
            key={n ?? `left-${item?.key}`}
            id={`bulk-${index}`}
            media={
              !item ? (
                <span className={css.orderEmpty}>비어 있음</span>
              ) : item.video ? (
                <video className={css.orderMedia} src={`${item.url}#t=0.1`} muted playsInline preload="metadata" />
              ) : (
                // eslint-disable-next-line @next/next/no-img-element
                <img className={css.orderMedia} src={item.url} alt="" />
              )
            }
            head={
              <>
                <strong>{n === null ? "들어갈 장면 없음" : `장면 ${n}`}</strong>
                {item && <span className={css.fileName}>{item.file.name}</span>}
                {going && going.n === n && <span className="badge generating">올리는 중</span>}
                {item?.error && <span className="badge failed">못 올림</span>}
              </>
            }
            text={textOf(sf, n)}
            up={item ? !busy && index > 0 : undefined}
            down={item ? !busy && index < rows.length - 1 : undefined}
            onMove={(step) => {
              bulk.move(index, step);
              follow(`bulk-${index + step}`, step);
            }}
          >
            {item ? (
              <Button small grow={false} disabled={busy} aria-label={`${item.file.name} 빼기`} onClick={() => bulk.drop(index)}>
                빼기
              </Button>
            ) : (
              <Button small grow={false} disabled={busy} aria-label={`장면 ${n}에 넣을 파일 고르기`} onClick={() => bulk.pick(n ?? undefined)}>
                파일 고르기
              </Button>
            )}
            {item?.error && <p className={`notice warn ${css.orderWhy}`}>{item.error}</p>}
          </OrderRow>
        ))}
      </ol>
      <div className="actions" style={{ marginTop: 12 }}>
        <Button small grow={false} disabled={busy} onClick={() => bulk.pick()}>
          파일 더 고르기
        </Button>
        <Button small grow={false} disabled={busy} onClick={bulk.clear}>
          모두 취소
        </Button>
      </div>
    </section>
  );
}

/**
 * 빈 장면을 채울 차례의 "지금 할 일"과 주 버튼(#216). 파일을 골랐으면 올리기, 내가 올리기로 한 편이면 고르기나 나머지를 AI에게 맡기기.
 * canDraw는 빈 장면을 AI(그림 제공자나 인형)로 채울 수 있는가, empty는 "장면 3, 4" 같은 가는 길.
 */
export function FillAction({ sf, bulk, busy, dock, run, canDraw, empty, children }: Pick<StepProps, "sf" | "busy" | "dock" | "run" | "bulk"> & {
  canDraw: boolean;
  empty: ReactNode;
  children?: ReactNode;
}) {
  const { going, noun, ready, failed } = bulk;
  if (going || ready > 0) {
    const retry = failed > 0 && failed === ready;
    return (
      <StepAction
        busy={busy}
        dock={dock}
        todo={going ? "다 올릴 때까지 기다리기" : retry ? "못 올린 것 다시 올리기" : "순서 보고 올리기"}
        starts={
          going
            ? "이 화면을 켜 두세요. 하나를 못 올려도 나머지는 이어서 올려요."
            : retry
              ? "까닭을 보고 그대로 다시 올리거나, 빼고 다른 파일을 골라 주세요."
              : `${noun} ${ready}개를 고른 차례대로 빈 장면에 넣었어요. 순서가 다르면 아래에서 옮겨 주세요. 이미 그림이나 영상이 있는 장면은 그대로 둬요.`
        }
        button={{ label: going ? `${going.total}개 가운데 ${going.k}번째 올리는 중` : retry ? `못 올린 ${failed}개 다시 올리기` : `${noun} ${ready}개 올리기`, press: bulk.send }}
      >
        {going && (
          <p className="notice" role="status">
            {going.total}개 가운데 {going.k}번째를 장면 {going.n}에 올리는 중이에요. <span aria-hidden="true">{Math.round(going.ratio * 100)}%</span>
          </p>
        )}
      </StepAction>
    );
  }
  const count = aiFillable(sf).length;
  const none = count === sf.visuals.length;
  const pick = {
    label: "올릴 파일 고르기",
    press: async () => {
      bulk.pick();
      return true;
    },
  };
  const byAi = !none && canDraw;
  return (
    <StepAction
      busy={busy}
      dock={dock}
      todo={none ? "장면 영상 올리기" : "빈 장면 채우기"}
      starts={
        none
          ? "여러 개를 한 번에 골라도 돼요. 올리기 전에 어느 장면에 들어가는지 보여 드려요."
          : byAi
            ? "남은 장면은 AI에게 맡기거나 더 올려 주세요. 올린 것은 그대로 둬요."
            : "남은 장면에 넣을 영상이나 그림을 올려 주세요."
      }
      button={byAi ? { label: `빈 장면 ${count}개는 AI가 만들기`, press: () => run(() => aiImageApi.missing(sf)) } : pick}
    >
      {!none && (
        <p className={css.stepReady}>
          <span className="badge approved">✓ 채운 장면 {sf.visuals.length - count}개</span>
          <span>비어 있는 곳: {empty}</span>
        </p>
      )}
      {byAi && (
        <div className="actions" style={{ marginTop: 8 }}>
          <Button small grow={false} disabled={busy} onClick={() => bulk.pick()}>
            {pick.label}
          </Button>
        </div>
      )}
      {byAi && children}
    </StepAction>
  );
}

/** [순서 고치기]에서 옮길 수 있는 장면: 직접 올린 것이 있는 장면과 빈 장면. AI가 만든 그림은 문장에 맞춘 것이라 옮기지 않는다. */
export function movableScenes(sf: Shortform): { n: number; uploaded: boolean }[] {
  const empty = new Set(aiFillable(sf));
  return sf.visuals
    .map((v) => ({ n: v.n, uploaded: v.asset_kind.startsWith("upload") && v.has_file }))
    .filter((row) => row.uploaded || empty.has(row.n));
}

/** 올린 뒤 순서 고치기(#216): 누를 때마다 옆 장면과 서로 바꾼다. */
export function OrderEditor({ sf, busy, run }: Pick<StepProps, "sf" | "busy" | "run">) {
  const [open, setOpen] = useState(false);
  const panel = usePanelFocus<HTMLDivElement>(open, "order-open");
  const rows = movableScenes(sf);
  const [said, setSaid] = useState("");
  if (rows.length < 2 || !rows.some((row) => row.uploaded)) return null;
  if (!open) {
    return (
      <Button id="order-open" small grow={false} disabled={busy} onClick={() => setOpen(true)}>
        순서 고치기
      </Button>
    );
  }
  return (
    <div ref={panel} tabIndex={-1} className="confirm neutral" role="group" aria-labelledby="order-heading" style={{ flexBasis: "100%", minWidth: 0, boxSizing: "border-box" }}>
      <h3 id="order-heading" style={{ margin: 0 }}>
        올린 순서 고치기
      </h3>
      <p className="card-sub" style={{ margin: "4px 0 12px" }}>누르면 바로 옆 장면과 서로 바뀌어요.{rows.length < sf.visuals.length ? " AI가 만든 그림이 있는 장면은 여기 없어요." : ""}</p>
      <p className="sr-only" role="status">
        {said}
      </p>
      <ol className={css.sceneList}>
        {rows.map(({ n, uploaded }, index) => {
          const visual = sf.visuals.find((v) => v.n === n)!;
          const src = shortformApi.scene.fileUrl(sf.id, n, visual.file_v, visual.asset_kind !== "upload_video");
          return (
            <OrderRow
              key={n}
              id={`order-${n}`}
              media={
                !uploaded ? (
                  <span className={css.orderEmpty}>비어 있음</span>
                ) : visual.asset_kind === "upload_video" ? (
                  <video key={src} className={css.orderMedia} src={`${src}#t=0.1`} muted playsInline preload="metadata" />
                ) : (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img className={css.orderMedia} src={src} alt="" />
                )
              }
              head={<strong>장면 {n}</strong>}
              text={textOf(sf, n)}
              up={uploaded ? !busy && index > 0 : undefined}
              down={uploaded ? !busy && index < rows.length - 1 : undefined}
              onMove={async (step) => {
                const other = rows[index + step].n;
                if (!(await run(() => shortformApi.scene.swap(sf, n, other)))) return;
                setSaid(`장면 ${n}에 있던 것을 장면 ${other}${rows[index + step].uploaded ? "의 것과 바꿨어요" : "로 옮겼어요"}.`);
                follow(`order-${other}`, step);
              }}
            />
          );
        })}
      </ol>
      <div className="actions" style={{ marginTop: 12 }}>
        <Button small grow={false} disabled={busy} onClick={() => setOpen(false)}>
          닫기
        </Button>
      </div>
    </div>
  );
}
