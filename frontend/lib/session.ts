"use client";

import { useEffect, useState } from "react";

import { api, type Session } from "@/lib/api";

/**
 * 로그인한 계정 정보. 화면 여러 곳(상단 메뉴, 체험단, 계정 화면)이 한 번 받은 것을 같이 쓴다.
 * 이름을 바꾸는 등 세션이 바뀌면 refreshSession()으로 다시 받아 모두에게 알린다.
 */
let cached: Promise<Session> | null = null;
const listeners = new Set<(session: Session) => void>();

export function loadSession(force = false): Promise<Session> {
  if (!cached || force) {
    const pending = api.session();
    cached = pending;
    pending.then(
      (session) => listeners.forEach((listener) => listener(session)),
      () => {
        if (cached === pending) cached = null;
      },
    );
  }
  return cached;
}

export const refreshSession = () => loadSession(true);

/** 계정 정보. 받기 전이나 못 받았으면 null. */
export function useSession(): Session | null {
  const [session, setSession] = useState<Session | null>(null);
  useEffect(() => {
    let active = true;
    const listener = (next: Session) => {
      if (active) setSession(next);
    };
    listeners.add(listener);
    loadSession().then(listener, () => {});
    return () => {
      active = false;
      listeners.delete(listener);
    };
  }, []);
  return session;
}

/** Aside 프로필이 없는 계정에 보이는 안내. */
export const NO_ASIDE_PROFILE = "관리자에게 Aside 프로필 연결을 요청하세요. 연결되면 여기서 바로 쓸 수 있어요.";
