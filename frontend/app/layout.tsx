import type { Metadata, Viewport } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import LogoutButton from "./login/logout-button";

import "./globals.css";

export const metadata: Metadata = {
  title: "blog-auto",
  description: "사진과 메모로 블로그 글을 만들어 발행합니다",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ko">
      <body>
        <div className="shell">
          <header className="topbar">
            <Link href="/" className="brand">
              blog-auto
            </Link>
            <nav className="topnav">
              <Link href="/style" className="btn">
                내 문체
              </Link>
              <Link href="/new" className="btn primary">
                새 글
              </Link>
            </nav>
          </header>
          <LogoutButton />
          {children}
        </div>
      </body>
    </html>
  );
}
