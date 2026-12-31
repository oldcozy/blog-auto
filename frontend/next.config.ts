import type { NextConfig } from "next";

// 브라우저는 프런트 주소만 알면 된다. /api 요청은 프런트가 백엔드로 넘긴다.
// (휴대폰에서 접속해도 백엔드 주소를 따로 알 필요가 없다)
const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";
type BodySize = NonNullable<NonNullable<NextConfig["experimental"]>["proxyClientMaxBodySize"]>;

const nextConfig: NextConfig = {
  // 개발 서버는 localhost 밖의 주소에서 오는 요청을 막는다. 휴대폰 시험용 Tailscale 주소(*.ts.net)를 허용한다.
  // 다른 주소가 필요하면 DEV_ALLOWED_ORIGINS에 쉼표로 적는다(운영 빌드에는 영향 없음).
  allowedDevOrigins: (process.env.DEV_ALLOWED_ORIGINS ?? "**.ts.net").split(",").map((s) => s.trim()).filter(Boolean),
  experimental: {
    // 16.5부터 `next dev`가 AGENTS.md에 업그레이드 안내 블록을 덧붙이고, 코딩 도구가 빌드를 돌리면 알림으로 한 번
    // 멈출 수 있다. 판 올리기는 배정서로 하므로 끈다.
    agentUpgrade: false,
    // proxy.ts(로그인 확인)를 거치는 요청 본문은 기본 10MB까지만 넘어가서, 휴대폰 사진 여러 장을 올리면
    // 본문이 잘려 백엔드가 500을 냈다. 사진 업로드(백엔드 한도: 장당 25MB, 최대 20장)를 받을 만큼 늘린다.
    proxyClientMaxBodySize: (process.env.PROXY_MAX_BODY ?? "300mb") as BodySize,
  },
  // next/image를 쓰지 않아 이미지 최적화(/_next/image)를 끈다. 켜 두면 proxy.ts의 로그인 확인 없이
  // 그 주소로 앱 안(/api 등)에 요청을 보낼 수 있다(#240). next/image를 쓰게 되면 이 설정부터 다시 본다.
  images: { unoptimized: true },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backendUrl}/api/:path*` }];
  },
};

export default nextConfig;
