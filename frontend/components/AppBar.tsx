"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import { api } from "@/lib/api";

/** 위쪽 막대: 앱 이름(목록으로), 모음(인스타 카드), 내 문체, 새 글, 로그아웃(잠금을 켰을 때만). */
export function AppBar() {
  const pathname = usePathname();
  const [canLogout, setCanLogout] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    if (pathname === "/login") {
      setCanLogout(false);
      return;
    }
    api
      .session()
      .then((session) => {
        if (active) setCanLogout(session.locked && session.authenticated);
      })
      .catch(() => {
        if (active) setCanLogout(false);
      });
    return () => {
      active = false;
    };
  }, [pathname]);

  async function logout() {
    setBusy(true);
    setError("");
    try {
      await api.logout();
      window.location.replace("/login");
    } catch {
      setError("로그아웃하지 못했습니다. 다시 눌러 주세요.");
      setBusy(false);
    }
  }

  if (pathname === "/login") {
    return (
      <header className="appbar">
        <div className="appbar-inner">
          <span className="brand">blog-auto</span>
        </div>
      </header>
    );
  }

  return (
    <header className="appbar">
      <div className="appbar-inner">
        <Link href="/" className="brand">
          blog-auto
        </Link>
        <nav aria-label="주요 메뉴" style={{ display: "flex", alignItems: "center" }}>
          <Link
            href="/collections"
            className="appbar-link"
            aria-current={pathname.startsWith("/collections") ? "page" : undefined}
          >
            모음
          </Link>
          <Link href="/style" className="appbar-link" aria-current={pathname === "/style" ? "page" : undefined}>
            내 문체
          </Link>
          {canLogout && (
            <button type="button" className="appbar-link" disabled={busy} onClick={logout}>
              로그아웃
            </button>
          )}
          {pathname !== "/new" && (
            <Link href="/new" className="appbar-new">
              + 새 글
            </Link>
          )}
        </nav>
      </div>
      {error && (
        <p className="notice error" role="alert" style={{ margin: 0, borderRadius: 0 }}>
          {error}
        </p>
      )}
    </header>
  );
}
