import type { NextConfig } from "next";

// 브라우저는 프런트 주소만 알면 된다. /api 요청은 프런트가 백엔드로 넘긴다.
// (휴대폰에서 접속해도 백엔드 주소를 따로 알 필요가 없다)
const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backendUrl}/api/:path*` }];
  },
};

export default nextConfig;
