import type { NextConfig } from "next";

// 브라우저는 프런트 주소만 알면 된다. /api 요청은 프런트가 백엔드로 넘긴다.
// (휴대폰에서 접속해도 백엔드 주소를 따로 알 필요가 없다)
const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  // 개발 서버는 localhost 밖의 주소에서 오는 요청을 막는다. 휴대폰 시험용 Tailscale 주소(*.ts.net)를 허용한다.
  // 다른 주소가 필요하면 DEV_ALLOWED_ORIGINS에 쉼표로 적는다(운영 빌드에는 영향 없음).
  allowedDevOrigins: (process.env.DEV_ALLOWED_ORIGINS ?? "**.ts.net").split(",").map((s) => s.trim()).filter(Boolean),
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backendUrl}/api/:path*` }];
  },
};

export default nextConfig;
