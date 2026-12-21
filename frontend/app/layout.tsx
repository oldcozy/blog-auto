import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";

import { AppBar } from "@/components/AppBar";
import { SHOW_TRIALS } from "@/lib/features";
import { THEME_BOOT } from "@/lib/theme";

import "./globals.css";

// 글꼴 파일은 저장소 안(app/fonts)에 있다: 배포 빌드가 구글 글꼴 서버에 접속하지 않게(2026-12-21, 노트북 빌드가 구글 접속 실패로 3번 깨짐)
// 앱 이름(써봄) 글자에만 쓰는 글꼴
const brandFont = localFont({
  src: [{ path: "./fonts/GowunBatang-700.woff2", weight: "700", style: "normal" }],
  preload: false, display: "swap", variable: "--font-brand",
});
// 본문·제목 글꼴(모노 셀렉트 디자인, 2026-11-17): 노토 산스 KR. 굵기 차이를 크게 써서 위계를 만든다
// 홈 큰 인사에만 쓰는 표제 글꼴: 함렛(날이 선 현대 명조). 검은 고딕 본문과 대비되는 한 곳
const displayFont = localFont({
  src: [
    { path: "./fonts/Hahmlet-600.woff2", weight: "600", style: "normal" },
    { path: "./fonts/Hahmlet-700.woff2", weight: "700", style: "normal" },
  ],
  preload: false, display: "swap", variable: "--font-display",
});
const uiFont = localFont({
  src: [
    { path: "./fonts/NotoSansKR-400.woff2", weight: "400", style: "normal" },
    { path: "./fonts/NotoSansKR-500.woff2", weight: "500", style: "normal" },
    { path: "./fonts/NotoSansKR-700.woff2", weight: "700", style: "normal" },
    { path: "./fonts/NotoSansKR-800.woff2", weight: "800", style: "normal" },
    { path: "./fonts/NotoSansKR-900.woff2", weight: "900", style: "normal" },
  ],
  preload: false, display: "swap", variable: "--font-ui",
});

export const metadata: Metadata = {
  // 앱 이름(2026-11-17 사용자 결정): 써봄 — 써 보고(체험단) 쓰고(블로그) 올린다(카드뉴스). 저장소·폴더 이름은 blog-auto 그대로
  title: "써봄",
  description: SHOW_TRIALS
    ? "체험단으로 써 보고, 블로그 후기를 쓰고, 카드뉴스로 올려요"
    : "블로그 글을 쓰고, 클립과 카드뉴스로 올려요",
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
        {/* 예전 나눔고딕 외부 스타일시트는 뺐다(2026-12-03): 모노 디자인 블록(globals.css)이 --font를 uiFont로 덮어
            쓰이지 않았는데 화면을 열 때마다 구글에 그리기를 막는 요청을 보냈다. 글꼴은 next/font로 이 앱이 직접 낸다 */}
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
