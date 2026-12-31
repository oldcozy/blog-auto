"use client";

import { useEffect, useRef, useState, type ChangeEvent, type ClipboardEvent } from "react";

import { Button } from "@/components/ui/Button";
import { copyText } from "@/lib/clipboard";
import { useSession } from "@/lib/session";
import {
  clearLive,
  readJson,
  readLeft,
  readLive,
  removeKey,
  sweepLeft,
  writeJson,
  writeLeft,
  writeLive,
  type LeftEdit,
} from "@/lib/storage";

/**
 * 글 칸 하나의 적던 글(이슈 #198). 두 가지를 한다.
 * - 새로 고침하거나 다른 화면에 다녀와도 적던 글이 남는다: 이 브라우저에 계정·편·칸마다 7일 보관하고, 저장하거나 보내면 clear()로 지운다.
 *   다른 계정으로 로그인하면 보이지 않는다(열쇠에 계정 번호가 들어간다). 계정을 모르는 동안에는 읽지도 쓰지도 않는다.
 * - 글자 수를 넘겨 붙여 넣어 뒤가 잘리면 바로 알린다(브라우저의 maxLength는 말없이 자른다).
 *
 *   const wish = useDraft(`${sf.id}:wish`, sf.options.wish ?? "", 300);
 *   <textarea {...wish.input} />
 *   <DraftNotice draft={wish} />
 *   if (await send(wish.text)) wish.clear();
 *
 * initial은 저장돼 있는 값이다. 그 값이 다른 곳에서 바뀌면 예전 값을 고치던 글은 칸에 넣지 않고(새 값을 덮지 않게) DraftNotice가 따로 보여 준다.
 * field에 사실·장면 번호만 쓰지 않는다: 다시 조사하거나 장면을 빼면 번호가 다른 것을 가리켜 적던 글이 엉뚱한 칸에 들어간다. 그 글을 쓴다.
 */
const PREFIX = "blog-auto:draft:";
const KEEP_MS = 7 * 86400000;

type Kept = { text: string; base: string; at: number };
type Typed = { user: number | null; field: string; base: string; text: string; restored?: boolean };

function readKept(key: string): Kept | null {
  const kept = readJson<Kept>(key);
  return kept && typeof kept.text === "string" && Date.now() - kept.at < KEEP_MS ? kept : null;
}

function keysFrom(prefix: string): string[] {
  try {
    return Object.keys(window.localStorage).filter((key) => key.startsWith(prefix));
  } catch {
    return [];
  }
}

/** 서버가 띄어쓰기와 자막 끊는 곳( / )만 다듬은 것은 같은 글이다: 방금 저장한 글을 '넣지 않은 글'로 알리지 않게. */
const same = (a: string, b: string) => a.replace(/[\s/]+/g, "") === b.replace(/[\s/]+/g, "");

let swept = false;
/** 칸이 없어져 아무도 읽지 않는 보관 글도 7일이 지나면 지운다(화면을 열 때 한 번). */
function sweep() {
  if (swept) return;
  swept = true;
  for (const key of keysFrom(PREFIX)) if (!readKept(key)) removeKey(key);
}

export type Draft = {
  text: string;
  set: (text: string) => void;
  /** 저장했거나 보냈거나 그만뒀다: 보관한 글을 지우고 initial로 */
  clear: () => void;
  /** 보관해 둔 글을 되살린 것(아직 저장하지 않았다) */
  restored: boolean;
  /** 저장한 값과 다른 글이 칸에 있다 */
  unsaved: boolean;
  /** 저장된 값이 다른 곳에서 바뀌어 칸에 넣지 않은 글. 없으면 빈 값 */
  dropped: string;
  forgetDropped: () => void;
  /** 잘렸거나 꽉 찼으면 그 알림, 아니면 빈 값 */
  notice: string;
  input: {
    value: string;
    maxLength?: number;
    onChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
    onPaste: (event: ClipboardEvent<HTMLInputElement | HTMLTextAreaElement>) => void;
  };
};

export function useDraft(field: string, initial = "", max?: number): Draft {
  const user = useSession()?.user?.id ?? null;
  const key = user === null ? "" : `${PREFIX}${user}:${field}`;
  const droppedKey = user === null ? "" : `${PREFIX}${user}:dropped:${field}`;
  const [typed, setTyped] = useState<Typed | null>(null);
  const [lost, setLost] = useState(0);
  const [dropped, setDropped] = useState<{ key: string; text: string } | null>(null);
  // 계정·칸·저장된 값 가운데 하나라도 달라지면 적던 글이 아니다(계정을 알기 전에 적은 글은 그 계정 것)
  const mine = typed && typed.field === field && typed.base === initial && (typed.user === null || typed.user === user) ? typed : null;
  const text = mine ? mine.text : initial;

  // 저장소가 막힌 브라우저에서도 적던 글을 보여 주려고 마지막으로 적은 것을 들고 있는다
  const latest = useRef(typed);
  latest.current = typed;

  useEffect(() => {
    if (!key) return;
    sweep();
    const held = latest.current?.field === field && (latest.current.user === null || latest.current.user === user) ? latest.current : null;
    const kept = readKept(key) ?? held;
    if (kept && kept.base !== initial && kept.text.trim() && !same(kept.text, initial) && !same(kept.text, kept.base)) {
      writeJson(droppedKey, { text: kept.text, base: kept.base, at: Date.now() } satisfies Kept);
      setDropped({ key: droppedKey, text: kept.text });
    } else {
      const before = readKept(droppedKey);
      if (before) setDropped({ key: droppedKey, text: before.text });
    }
    if (!kept || kept.base !== initial) {
      removeKey(key);
      return;
    }
    // 계정을 알기 전에 벌써 적기 시작했으면 그 글이 먼저다
    setTyped((now) =>
      now && now.field === field && now.base === initial && (now.user === null || now.user === user)
        ? now
        : { user, field, base: initial, text: kept.text, restored: true },
    );
  }, [key, droppedKey, field, initial, user]);

  useEffect(() => {
    if (!key || !mine) return;
    if (mine.text === initial) removeKey(key);
    else writeJson(key, { text: mine.text, base: initial, at: Date.now() } satisfies Kept);
  }, [key, mine, initial]);

  useEffect(() => setLost(0), [field, initial]);

  const forgetDropped = () => {
    if (droppedKey) removeKey(droppedKey);
    setDropped(null);
  };
  const set = (next: string) => setTyped({ user, field, base: initial, text: next });
  return {
    text,
    set,
    clear: () => {
      if (key) removeKey(key);
      setTyped(null);
      setLost(0);
      forgetDropped();
    },
    restored: Boolean(mine?.restored) && text !== initial,
    unsaved: text !== initial,
    dropped: dropped && dropped.key === droppedKey ? dropped.text : "",
    forgetDropped,
    notice:
      max === undefined || text.length < max
        ? ""
        : lost > 0
          ? `${max}자까지만 들어가서 뒤의 ${lost}자가 잘렸어요. 줄여서 다시 넣어 주세요.`
          : `${max}자가 꽉 찼어요. 더 적은 글은 들어가지 않아요.`,
    input: {
      value: text,
      maxLength: max,
      onChange: (event) => {
        if ((event.nativeEvent as InputEvent).inputType !== "insertFromPaste") setLost(0);
        set(event.target.value);
      },
      onPaste: (event) => {
        if (max === undefined) return;
        const box = event.currentTarget;
        const chosen = (box.selectionEnd ?? 0) - (box.selectionStart ?? 0);
        const added = event.clipboardData.getData("text").replace(/\r\n?/g, "\n").replaceAll("\n", box instanceof HTMLInputElement ? "" : "\n");
        setLost(Math.max(0, box.value.length - chosen + added.length - max));
      },
    },
  };
}

/** 칸에 넣지 않은 글: 까닭과 그 글, 복사와 지우기. 저절로 채우지 않는다. */
function Dropped({ why, text, onForget }: { why: string; text: string; onForget: () => void }) {
  const [copied, setCopied] = useState("");
  return (
    <div className="notice warn" role="status" style={{ margin: "6px 0 0" }}>
      {why}
      <p style={{ margin: "6px 0", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>“{text}”</p>
      <div className="actions">
        <Button
          small
          onClick={async () => {
            try {
              await copyText(text);
              setCopied("복사했어요");
            } catch {
              setCopied("복사하지 못했어요. 글을 길게 눌러 복사해 주세요");
            }
          }}
        >
          적던 글 복사
        </Button>
        <Button small onClick={onForget}>
          적던 글 지우기
        </Button>
      </div>
      {copied && <span className="hint">{copied}</span>}
    </div>
  );
}

/**
 * 글로 찾는 칸(field가 `앞부분 + 글`)의 글이 바뀌거나 빠져서 갈 곳이 없어진 적던 글을 보여 준다.
 * texts는 지금 있는 글들. 그 글이 돌아오면(되살리기) 칸에서 다시 이어 쓴다.
 */
export function StrayDrafts({ prefix, texts, why }: { prefix: string; texts: string[]; why: string }) {
  const user = useSession()?.user?.id ?? null;
  const [stray, setStray] = useState<{ key: string; text: string }[]>([]);
  const alive = JSON.stringify(texts);
  useEffect(() => {
    if (user === null) return setStray([]);
    const now: string[] = JSON.parse(alive);
    const head = `${PREFIX}${user}:${prefix}`;
    const found = [];
    for (const key of keysFrom(head)) {
      const kept = readKept(key);
      if (!kept || now.includes(key.slice(head.length))) continue;
      if (kept.text.trim() && !now.some((text) => same(text, kept.text))) found.push({ key, text: kept.text });
    }
    setStray(found);
  }, [user, prefix, alive]);
  return stray.map(({ key, text }) => (
    <Dropped
      key={key}
      why={why}
      text={text}
      onForget={() => {
        removeKey(key);
        setStray((rest) => rest.filter((one) => one.key !== key));
      }}
    />
  ));
}

/** 글 칸 바로 아래: 글이 잘렸다는 알림, 되살린 글이라는 한 줄, 칸에 넣지 않은 글. */
export function DraftNotice({ draft }: { draft: Draft }) {
  return (
    <>
      {draft.notice && (
        <p className="notice warn" role="alert" style={{ margin: "6px 0 0" }}>
          {draft.notice}
        </p>
      )}
      {draft.restored && (
        <p className="hint" role="status" style={{ margin: "4px 0 0" }}>
          적던 글이에요. 아직 저장하지 않았어요.
        </p>
      )}
      {draft.dropped && <Dropped why="다른 곳에서 바뀌어 적던 글을 넣지 않았어요." text={draft.dropped} onForget={draft.forgetDropped} />}
    </>
  );
}

/** 닫혀 있는 칸의 여는 버튼 옆: 저장하지 않은 글이 있으면 알린다. */
export function DraftKept({ draft }: { draft: Draft }) {
  if (draft.dropped) return <span className="hint">다른 곳에서 바뀌어 넣지 않은 글이 있어요</span>;
  return draft.unsaved ? <span className="hint">적던 글이 남아 있어요</span> : null;
}

/** 칸을 닫은 뒤 연 버튼으로 초점을 돌려준다. 그사이 다른 칸을 열어 초점이 이미 옮겨 갔으면 건드리지 않는다. */
export function focusOpener(openerId: string) {
  const at = document.activeElement;
  if (!at || at === document.body) document.getElementById(openerId)?.focus();
}

/**
 * 버튼을 눌러 여는 칸의 초점(키보드·화면 읽기): 열면 칸의 첫 입력으로, 닫으면 연 버튼으로 돌아간다. 입력이 없는 칸이면 칸 자체로.
 * panel을 칸에, openerId를 여는 버튼의 id로 단다.
 */
export function usePanelFocus<T extends HTMLElement>(open: boolean, openerId: string) {
  const panel = useRef<T>(null);
  const before = useRef(open);
  useEffect(() => {
    if (before.current === open) return;
    before.current = open;
    if (!open) {
      focusOpener(openerId);
      return;
    }
    const first = panel.current?.querySelector<HTMLElement>("input, textarea, select") ?? panel.current;
    first?.focus();
  }, [open, openerId]);
  return panel;
}

// ───────── 여러 칸을 한 번에 저장하는 화면(클립·카드뉴스·올리기 글) ─────────

/**
 * 저장하지 않은 고침을 이 브라우저에 적어 두고(블로그 임시 보관과 같은 방식), 다시 열면 되살릴 수 있게 한다.
 * - 고치는 동안: draft가 server와 다르면 적는다. 같아지면(저장·되돌리기·새로 불러오기) 지운다.
 * - 다시 열 때: 남아 있던 것을 left로 옮긴다(지금 고치는 것이 덮어쓰지 않게). 화면은 LeftEdits로 보여 준다.
 * ready는 고칠 수 있는 화면일 때. server는 지금 서버 값, orig는 고치기 시작할 때의 서버 값.
 */
export function useLeftEdits<T>({
  scope,
  id,
  ready,
  server,
  draft,
  orig,
  same,
}: {
  scope: string;
  id: number;
  ready: boolean;
  server: T | null;
  draft: T | null;
  orig: () => T | null;
  same: (a: T, b: T) => boolean;
}) {
  const user = useSession()?.user?.id ?? null;
  const where = user === null ? "" : `${scope}:${user}:${id}`;
  const [held, setHeld] = useState<{ where: string; list: LeftEdit<T>[] }>({ where: "", list: [] });
  /** 이 화면이 지금 임시 보관을 적었는가(안 적었으면 지우지 않는다). */
  const wrote = useRef(false);
  const loaded = useRef("");

  const show = (list: LeftEdit<T>[]) => {
    writeLeft(where, list);
    setHeld({ where, list });
  };
  const sameEdit = (a: T) => (item: LeftEdit<T>) => same(item.value, a);

  /** 편집 칸에서 밀려나는 고침을 남긴다. */
  function keep(value: T, before: T) {
    if (!where) return;
    const rest = readLeft<T>(where).filter((item) => !sameEdit(value)(item));
    show([{ value, orig: before, saved_at: Date.now() }, ...rest]);
    clearLive(where);
    wrote.current = false;
  }

  useEffect(() => {
    if (!where || !ready || loaded.current === where) return;
    loaded.current = where;
    sweepLeft();
    const live = readLive<T>(where);
    const list = readLeft<T>(where);
    const all = live ? [live, ...list.filter((item) => !sameEdit(live.value)(item))] : list;
    // 서버 값과 같은 것은 저장된 것이다: 두면 나중에 서버가 바뀌었을 때 '저장하지 못한 내용'으로 뜬다
    show(all.filter((item) => !server || !same(item.value, server)));
    clearLive(where);
  }, [where, ready]);

  const snapshot = JSON.stringify([draft, server]);
  useEffect(() => {
    if (!where || !ready || !draft || !server) return;
    if (!same(draft, server)) {
      writeLive(where, { value: draft, orig: orig() ?? server, saved_at: Date.now() });
      wrote.current = true;
    } else if (wrote.current) {
      clearLive(where);
      wrote.current = false;
    }
  }, [where, ready, snapshot]);

  return {
    /** 되살릴 수 있는 것(서버 값과 같은 것은 벌써 저장된 것이라 뺀다). */
    left: held.where === where && server ? held.list.filter((item) => !same(item.value, server)) : [],
    keep,
    /** 사람이 버렸다(버리고 다시 쓰기 등). 화면이 고칠 수 없게 바뀌는 길에서도 남지 않게. */
    clear() {
      if (where) clearLive(where);
      wrote.current = false;
    },
    drop(item: LeftEdit<T>) {
      show(readLeft<T>(where).filter((other) => !sameEdit(item.value)(other)));
    },
    /** 저장에 성공했다. 화면을 벗어난 뒤에 끝난 저장도 지운다. */
    saved(sent: T) {
      const live = where ? readLive<T>(where) : null;
      if (live && same(live.value, sent)) clearLive(where);
    },
  };
}

const whenKept = (at: number) =>
  new Date(at).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" });

/**
 * 남아 있는 고침. 서버 값이 그때와 같으면 '이어서 고치기'를 묻고, 그사이 바뀌었으면 덮지 않고 따로 보여 준다
 * (말과 모양은 블로그 글 화면과 같다).
 */
export function LeftEdits<T>({
  items,
  server,
  same,
  fields,
  onResume,
  onDrop,
  disabled,
}: {
  items: LeftEdit<T>[];
  server: T;
  same: (a: T, b: T) => boolean;
  /** 고친 칸만 [이름, 글]로 */
  fields: (value: T, orig: T) => [string, string][];
  onResume: (item: LeftEdit<T>) => void;
  onDrop: (item: LeftEdit<T>) => void;
  disabled?: boolean;
}) {
  const [copied, setCopied] = useState("");
  async function copy(label: string, text: string) {
    try {
      await copyText(text);
      setCopied(`${label}을(를) 복사했어요.`);
    } catch {
      setCopied("복사하지 못했어요. 글을 길게 눌러 복사해 주세요.");
    }
  }
  return items.map((item, index) =>
    same(item.orig, server) ? (
      <div key={`${item.saved_at}-${index}`} className="notice warn" role="status">
        <p>저장하지 못한 수정 내용이 이 기기에 남아 있어요({whenKept(item.saved_at)}).</p>
        <div className="actions">
          <Button kind="primary" disabled={disabled} onClick={() => onResume(item)}>
            이어서 고치기
          </Button>
          <Button disabled={disabled} onClick={() => onDrop(item)}>
            버리기
          </Button>
        </div>
      </div>
    ) : (
      <details key={`${item.saved_at}-${index}`} className="card kept-draft" open>
        <summary>
          내가 고치던 내용
          <span className="hint">저장하지 못한 내용이에요 · {whenKept(item.saved_at)}</span>
        </summary>
        {fields(item.value, item.orig).map(([label, text]) => (
          <div key={label}>
            <label style={{ marginTop: 8 }}>
              {label}
              <textarea readOnly rows={Math.min(6, text.split("\n").length + 1)} value={text} />
            </label>
            <div className="actions">
              <Button small onClick={() => copy(label, text)}>
                {label} 복사
              </Button>
            </div>
          </div>
        ))}
        <div className="actions">
          <Button disabled={disabled} onClick={() => onResume(item)}>
            내 내용으로 다시 채우기
          </Button>
          <Button kind="danger" onClick={() => window.confirm("남겨 둔 내용을 버릴까요? 되돌릴 수 없어요.") && onDrop(item)}>
            버리기
          </Button>
        </div>
        {copied && (
          <p className="hint" role="status">
            {copied}
          </p>
        )}
      </details>
    ),
  );
}

/** 남겨 둔 것에서 내가 고친 칸만 지금 값 위에 얹는다(다른 곳에서 고친 다른 칸은 그대로). 함께 가야 하는 칸은 groups로. */
export function applyLeft<T extends object>(now: T, item: LeftEdit<T>, groups: (keyof T)[][] = []): T {
  const changed = (key: keyof T) => JSON.stringify(item.value[key]) !== JSON.stringify(item.orig[key]);
  const next = { ...now };
  for (const key of Object.keys(item.value) as (keyof T)[]) {
    const group = groups.find((keys) => keys.includes(key)) ?? [key];
    if (group.some(changed)) next[key] = item.value[key];
  }
  return next;
}
