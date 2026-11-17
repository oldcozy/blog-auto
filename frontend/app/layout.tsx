import type { Metadata, Viewport } from "next";
import { Gowun_Batang, Hahmlet, Noto_Sans_KR } from "next/font/google";
import type { ReactNode } from "react";

import { AppBar } from "@/components/AppBar";
import { THEME_BOOT } from "@/lib/theme";

import "./globals.css";

// 앱 이름(써봄) 글자에만 쓰는 글꼴. 빌드 때 받아 앱이 직접 내려준다(브라우저가 구글에 따로 요청하지 않음)
const brandFont = Gowun_Batang({ weight: "700", preload: false, display: "swap", variable: "--font-brand" });
// 본문·제목 글꼴(모노 셀렉트 디자인, 2026-11-17): 노토 산스 KR. 굵기 차이를 크게 써서 위계를 만든다
// 홈 큰 인사에만 쓰는 표제 글꼴: 함렛(날이 선 현대 명조). 검은 고딕 본문과 대비되는 한 곳
const displayFont = Hahmlet({ weight: ["600", "700"], preload: false, display: "swap", variable: "--font-display" });
const uiFont = Noto_Sans_KR({ weight: ["400", "500", "700", "800", "900"], preload: false, display: "swap", variable: "--font-ui" });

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
    <html lang="ko" suppressHydrationWarning className={`${brandFont.variable} ${uiFont.variable} ${displayFont.variable}`}>
      <head>
        {/* 나눔고딕. 못 받으면 globals.css의 시스템 글꼴(애플 SD 고딕, 맑은 고딕)로 대체된다 */}
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="" />
        {/* eslint-disable-next-line @next/next/no-page-custom-font */}
        <link
          rel="stylesheet"
          href="https://fonts.googleapis.com/css2?family=Nanum+Gothic:wght@400;700;800&display=swap"
        />
        {/* 저장된 밝기(밝게/어둡게)를 첫 그리기 전에 건다 */}
        <script dangerouslySetInnerHTML={{ __html: THEME_BOOT }} />
      </head>
      <body>
        <AppBar />
        <div className="shell">{children}</div>
      </body>
    </html>
  );
}
