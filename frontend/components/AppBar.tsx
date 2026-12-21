"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { api } from "@/lib/api";
import { SHOW_TRIALS } from "@/lib/features";
import { useSession } from "@/lib/session";
import { applyTheme, readTheme, type ThemeChoice } from "@/lib/theme";

const THEMES: { id: ThemeChoice; label: string }[] = [
  { id: "system", label: "자동" },
  { id: "light", label: "밝게" },
  { id: "dark", label: "어둡게" },
];

/** 상단 메뉴. match: 이 메뉴에 속하는 주소인지(현재 위치 표시용). */
const MENU: { href: string; label: string; match: (path: string) => boolean }[] = [
  // 블로그 설정(문체 샘플·참고 블로그, /style)은 블로그에, 카드뉴스 설정(/collections/settings)은 카드뉴스에 속한다(2026-11-17)
  { href: "/", label: "홈", match: (path) => path === "/" },
  { href: "/blog", label: "블로그", match: (path) => path.startsWith("/blog") || path.startsWith("/posts") || path.startsWith("/style") },
  { href: "/clips", label: "클립", match: (path) => path.startsWith("/clips") },
  { href: "/shortform", label: "숏폼", match: (path) => path.startsWith("/shortform") },
  { href: "/collections", label: "카드뉴스", match: (path) => path.startsWith("/collections") },
  // 체험단·후기는 lib/features.ts의 SHOW_TRIALS가 true일 때만 막대에 나온다
  ...(SHOW_TRIALS
    ? [
        { href: "/trials", label: "체험단", match: (path: string) => path.startsWith("/trials") },
        { href: "/reviews", label: "후기", match: (path: string) => path.startsWith("/reviews") },
      ]
    : []),
];

/**
 * 위쪽 막대: 앱 이름, 홈, 블로그, 클립, 카드뉴스, (체험단, 후기는 SHOW_TRIALS일 때만), 계정 메뉴(내 이름 · 계정 · 사용자 관리 · 로그아웃).
 * 새 글·새 카드뉴스 버튼은 2026-11-17부터 각 목록 화면 머리에 있다(NewLink). 좁은 휴대폰에서는 앱 이름, 계정 메뉴(아이콘만)를 줄여 보여 준다.
 */
export function AppBar() {
  const pathname = usePathname();
  const session = useSession();
  const [menuOpen, setMenuOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const menuRef = useRef<HTMLDivElement>(null);

  // 다른 화면으로 가면 메뉴를 닫는다
  useEffect(() => setMenuOpen(false), [pathname]);

  // 화면 밝기(자동/밝게/어둡게). 처음 값은 layout의 스크립트가 이미 걸어 두었다
  const [theme, setTheme] = useState<ThemeChoice>("system");
  useEffect(() => setTheme(readTheme()), []);
  function chooseTheme(next: ThemeChoice) {
    setTheme(next);
    applyTheme(next);
  }

  useEffect(() => {
    if (!menuOpen) return;
    const close = (event: Event) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) setMenuOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", onKey);
    };
  }, [menuOpen]);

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
          <span className="brand">써봄</span>
        </div>
      </header>
    );
  }

  const user = session?.authenticated ? session.user ?? null : null;
  // 잠금이 꺼진 개발 모드(locked=false)에서는 로그아웃할 게 없다
  const canLogout = Boolean(session?.authenticated && session.locked !== false);
  const inAccount = pathname.startsWith("/account") || pathname.startsWith("/admin");

  return (
    <header className="appbar">
      <div className="appbar-inner">
        <Link href="/" className="brand" aria-label="써봄 처음 화면">
          <span className="brand-full">써봄</span>
          <span className="brand-mark" aria-hidden="true">
            써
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
        {user ? (
          <div className="appbar-account" ref={menuRef}>
            <button
              type="button"
              className="appbar-link appbar-logout"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-current={inAccount ? "page" : undefined}
              title={`${user.display_name} 계정 메뉴`}
              onClick={() => setMenuOpen((open) => !open)}
            >
              <svg className="appbar-icon" viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
                <path
                  d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM4 20c0-3.3 3.6-6 8-6s8 2.7 8 6"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              <span className="appbar-logout-text appbar-name">{user.display_name}</span>
              <span className="appbar-caret" aria-hidden="true">
                ▾
              </span>
            </button>
            {menuOpen && (
              <div className="account-menu" role="menu" aria-label="계정 메뉴">
                <p className="account-menu-who">
                  <strong>{user.display_name}</strong>
                  <span>
                    {user.username}
                    {user.is_admin ? " · 관리자" : ""}
                  </span>
                </p>
                <div className="theme-switch" role="group" aria-label="화면 밝기">
                  <span>화면</span>
                  {THEMES.map((t) => (
                    <button key={t.id} type="button" aria-pressed={theme === t.id} onClick={() => chooseTheme(t.id)}>
                      {t.label}
                    </button>
                  ))}
                </div>
                <Link href="/account" role="menuitem" onClick={() => setMenuOpen(false)}>
                  계정 관리
                </Link>
                {user.is_admin && (
                  <Link href="/admin/users" role="menuitem" onClick={() => setMenuOpen(false)}>
                    사용자 관리
                  </Link>
                )}
                {canLogout && (
                  <button type="button" role="menuitem" disabled={busy} onClick={logout}>
                    {busy ? "로그아웃 중…" : "로그아웃"}
                  </button>
                )}
              </div>
            )}
          </div>
        ) : (
          canLogout && (
            // 계정 기능 이전 서버: 예전처럼 로그아웃 버튼만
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
          )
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
