import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { AppBar } from "@/components/AppBar";

import "./globals.css";

export const metadata: Metadata = {
  title: "blog-auto",
  description: "사진과 메모로 블로그 글을 만들어 발행합니다",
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
