"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import { api } from "@/lib/api";

/** 상단 메뉴. match: 이 메뉴에 속하는 주소인지(현재 위치 표시용). */
const MENU: { href: string; label: string; match: (path: string) => boolean }[] = [
  { href: "/", label: "내 글", match: (path) => path === "/" || path.startsWith("/posts") },
  { href: "/collections", label: "카드뉴스", match: (path) => path.startsWith("/collections") },
  { href: "/style", label: "내 문체", match: (path) => path.startsWith("/style") },
  { href: "/trials", label: "체험단", match: (path) => path.startsWith("/trials") },
];

/**
 * 위쪽 막대: 앱 이름, 내 글, 카드뉴스, 내 문체, 체험단, 로그아웃(잠금을 켰을 때만), 새 글(카드뉴스 탭에서는 새 카드뉴스).
 * 좁은 휴대폰에서는 앱 이름, 로그아웃, 새 카드뉴스 글자를 줄여 보여 준다.
 */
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

  // 카드뉴스 탭에서는 오른쪽 버튼이 '새 카드뉴스'로 바뀐다
  const inCollections = pathname.startsWith("/collections");

  return (
    <header className="appbar">
      <div className="appbar-inner">
        <Link href="/" className="brand" aria-label="blog-auto 처음 화면">
          <span className="brand-full">blog-auto</span>
          <span className="brand-mark" aria-hidden="true">
            b
          </span>
        </Link>
        <nav aria-label="주요 메뉴" className="appbar-nav">
          {MENU.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="appbar-link"
              aria-current={item.match(pathname) ? "page" : undefined}
            >
              {item.label}
            </Link>
          ))}
        </nav>
        {canLogout && (
          <button
            type="button"
            className="appbar-link appbar-logout"
            disabled={busy}
            onClick={logout}
            aria-label="로그아웃"
            title="로그아웃"
          >
            <svg className="appbar-icon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
              <path
                d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3M10 16l-4-4 4-4M6 12h10"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            <span className="appbar-logout-text">로그아웃</span>
          </button>
        )}
        {inCollections
          ? pathname !== "/collections/new" && (
              <Link href="/collections/new" className="appbar-new" aria-label="새 카드뉴스 만들기">
                <span className="appbar-new-full">+ 새 카드뉴스</span>
                <span className="appbar-new-short" aria-hidden="true">
                  + 새 카드
                </span>
              </Link>
            )
          : pathname !== "/new" && (
              <Link href="/new" className="appbar-new">
                + 새 글
              </Link>
            )}
      </div>
      {error && (
        <p className="notice error" role="alert" style={{ margin: 0, borderRadius: 0 }}>
          {error}
        </p>
      )}
    </header>
  );
}
