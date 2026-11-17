"use client";

import { useEffect, useState } from "react";

import type { Scope } from "@/lib/api";
import { readJson, writeJson } from "@/lib/storage";

/**
 * 목록 범위(전체 / 내 것, 2026-11-17 사용자 결정). 주소의 ?scope=가 먼저이고, 없으면 이 브라우저에 기억한 값, 그것도 없으면 전체.
 * 예전 주소·기억값의 others(다른 사람 것)는 전체로 연다.
 * 고르면 주소도 바꿔서(기록은 남기지 않음) 뒤로 가기·새로고침 때 그대로 열린다.
 * 처음 값을 정하기 전(첫 화면 그리기)에는 null. 그동안 목록을 읽지 않아 두 번 읽지 않는다.
 */
export function useScope(storageKey: string): [Scope | null, (scope: Scope) => void] {
  const [scope, setScope] = useState<Scope | null>(null);

  useEffect(() => {
    const fromUrl = new URLSearchParams(window.location.search).get("scope");
    const saved = readJson<Scope>(storageKey);
    const initial: Scope = fromUrl === "mine" || fromUrl === "all" ? fromUrl : fromUrl ? "all" : saved === "mine" ? "mine" : "all";
    setScope(initial);
  }, [storageKey]);

  function choose(next: Scope) {
    setScope(next);
    writeJson(storageKey, next);
    const url = new URL(window.location.href);
    if (next === "mine") url.searchParams.set("scope", "mine");
    else url.searchParams.delete("scope");
    window.history.replaceState(null, "", url.pathname + url.search + url.hash);
  }

  return [scope, choose];
}

export function ScopeSwitch({
  scope,
  onChange,
  labels,
}: {
  scope: Scope | null;
  onChange: (scope: Scope) => void;
  labels: [all: string, mine: string];
}) {
  return (
    <div className="scope-switch" role="group" aria-label="누구의 것을 볼지">
      <button type="button" aria-pressed={scope === "all"} onClick={() => onChange("all")}>
        {labels[0]}
      </button>
      <button type="button" aria-pressed={scope === "mine"} onClick={() => onChange("mine")}>
        {labels[1]}
      </button>
    </div>
  );
}
