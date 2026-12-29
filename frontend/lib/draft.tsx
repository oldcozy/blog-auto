"use client";

import { useEffect, useRef, useState, type ChangeEvent, type ClipboardEvent } from "react";

import { useSession } from "@/lib/session";
import { readJson, removeKey, writeJson } from "@/lib/storage";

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
 * initial은 저장돼 있는 값이다. 그 값이 바뀌면(다른 곳에서 고쳤거나 장면이 달라졌으면) 예전 값을 고치던 글은 버린다.
 */
const PREFIX = "blog-auto:draft:";
const KEEP_MS = 7 * 86400000;

type Kept = { text: string; base: string; at: number };
type Typed = { user: number | null; field: string; base: string; text: string; restored?: boolean };

function readKept(key: string): Kept | null {
  const kept = readJson<Kept>(key);
  return kept && typeof kept.text === "string" && Date.now() - kept.at < KEEP_MS ? kept : null;
}

export type Draft = {
  text: string;
  set: (text: string) => void;
  /** 저장했거나 보냈거나 그만뒀다: 보관한 글을 지우고 initial로 */
  clear: () => void;
  /** 보관해 둔 글을 되살린 것(아직 저장하지 않았다) */
  restored: boolean;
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
  const [typed, setTyped] = useState<Typed | null>(null);
  const [lost, setLost] = useState(0);
  // 계정·칸·저장된 값 가운데 하나라도 달라지면 적던 글이 아니다(계정을 알기 전에 적은 글은 그 계정 것)
  const mine = typed && typed.field === field && typed.base === initial && (typed.user === null || typed.user === user) ? typed : null;
  const text = mine ? mine.text : initial;

  useEffect(() => {
    if (!key) return;
    const kept = readKept(key);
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
  }, [key, field, initial, user]);

  useEffect(() => {
    if (!key || !mine) return;
    if (mine.text === initial) removeKey(key);
    else writeJson(key, { text: mine.text, base: initial, at: Date.now() } satisfies Kept);
  }, [key, mine, initial]);

  useEffect(() => setLost(0), [field, initial]);

  const set = (next: string) => setTyped({ user, field, base: initial, text: next });
  return {
    text,
    set,
    clear: () => {
      if (key) removeKey(key);
      setTyped(null);
      setLost(0);
    },
    restored: Boolean(mine?.restored) && text !== initial,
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

/** 글 칸 바로 아래: 글이 잘렸다는 알림과, 되살린 글이라는 한 줄. */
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
    </>
  );
}

/** 닫혀 있는 칸의 여는 버튼 옆: 보관해 둔 글이 있으면 알린다. */
export function DraftKept({ draft }: { draft: Draft }) {
  return draft.restored ? <span className="hint">적던 글이 남아 있어요</span> : null;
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
      document.getElementById(openerId)?.focus();
      return;
    }
    const first = panel.current?.querySelector<HTMLElement>("input, textarea, select") ?? panel.current;
    first?.focus();
  }, [open, openerId]);
  return panel;
}
