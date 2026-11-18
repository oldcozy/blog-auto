"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { loginsApi, type ServiceLoginView } from "@/lib/api";

/**
 * Codex 로그인 상태(GET /api/logins의 codex, docs/tasks/login-state.md 카드뉴스 2).
 * 풀렸으면 그 항목, 아니면(또는 못 읽으면) null. 화면을 열 때 한 번 읽는다.
 */
export function useCodexLost(): ServiceLoginView | null {
  const [lost, setLost] = useState<ServiceLoginView | null>(null);
  useEffect(() => {
    let cancelled = false;
    loginsApi.list().then(
      (data) => {
        if (!cancelled) setLost(data.items.find((item) => item.service === "codex" && item.state === "lost") ?? null);
      },
      () => {},
    );
    return () => {
      cancelled = true;
    };
  }, []);
  return lost;
}

/** 카드뉴스 화면의 Codex 풀림 안내. 풀리지 않았으면 아무것도 그리지 않는다. */
export function CodexLoginNotice({ login }: { login: ServiceLoginView | null }) {
  if (!login) return null;
  return (
    <div className="notice error" role="alert">
      <strong>{login.label} 로그인이 풀렸어요.</strong> 그동안 AI가 카드 문구와 캡션을 쓰지 못해요. 카드뉴스의
      &lsquo;AI 없이 직접 쓰기&rsquo;로 문구를 직접 채우면 카드는 그대로 만들 수 있어요.
      {login.how ? (
        <>
          <br />
          {login.how} {login.href ? <Link href={login.href}>화면으로 가기 ›</Link> : null}
        </>
      ) : null}
    </div>
  );
}
