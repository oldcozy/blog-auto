import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { AppBar } from "@/components/AppBar";

import "./globals.css";

export const metadata: Metadata = {
  // 앱 이름(2026-11-17 사용자 결정): 써봄 — 써 보고(체험단) 쓰고(블로그) 올린다(카드뉴스). 저장소·폴더 이름은 blog-auto 그대로
  title: "써봄",
  description: "체험단으로 써 보고, 블로그 후기를 쓰고, 카드뉴스로 올려요",
  applicationName: "써봄",
  appleWebApp: { title: "써봄" },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#ffffff" },
    { media: "(prefers-color-scheme: dark)", color: "#1b1c1f" },
  ],
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ko">
      <head>
        {/* 나눔고딕. 못 받으면 globals.css의 시스템 글꼴(애플 SD 고딕, 맑은 고딕)로 대체된다 */}
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="" />
        {/* eslint-disable-next-line @next/next/no-page-custom-font */}
        <link
          rel="stylesheet"
          href="https://fonts.googleapis.com/css2?family=Nanum+Gothic:wght@400;700;800&display=swap"
        />
      </head>
      <body>
        <AppBar />
        <div className="shell">{children}</div>
      </body>
    </html>
  );
}
