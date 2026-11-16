"use client";

import { useEffect, useState } from "react";

import type { Scope } from "@/lib/api";
import { readJson, writeJson } from "@/lib/storage";

/**
 * 목록 범위(내 것 / 다른 사람 것). 주소의 ?scope=others가 먼저이고, 없으면 이 브라우저에 기억한 값.
 * 고르면 주소도 바꿔서(기록은 남기지 않음) 뒤로 가기·새로고침 때 그대로 열린다.
 * 처음 값을 정하기 전(첫 화면 그리기)에는 null. 그동안 목록을 읽지 않아 두 번 읽지 않는다.
 */
export function useScope(storageKey: string): [Scope | null, (scope: Scope) => void] {
  const [scope, setScope] = useState<Scope | null>(null);

  useEffect(() => {
    const fromUrl = new URLSearchParams(window.location.search).get("scope");
    const saved = readJson<Scope>(storageKey);
    const initial = fromUrl === "others" || fromUrl === "mine" ? fromUrl : saved === "others" ? "others" : "mine";
    setScope(initial);
  }, [storageKey]);

  function choose(next: Scope) {
    setScope(next);
    writeJson(storageKey, next);
    const url = new URL(window.location.href);
    if (next === "others") url.searchParams.set("scope", "others");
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
  labels: [mine: string, others: string];
}) {
  return (
    <div className="scope-switch" role="group" aria-label="누구의 것을 볼지">
      <button type="button" aria-pressed={scope === "mine"} onClick={() => onChange("mine")}>
        {labels[0]}
      </button>
      <button type="button" aria-pressed={scope === "others"} onClick={() => onChange("others")}>
        {labels[1]}
      </button>
    </div>
  );
}
