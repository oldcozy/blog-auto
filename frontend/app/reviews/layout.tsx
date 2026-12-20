import { redirect } from "next/navigation";
import type { ReactNode } from "react";

import { SHOW_TRIALS } from "@/lib/features";

// SHOW_TRIALS가 false면 이 아래 주소로 바로 들어와도 홈으로 보낸다(lib/features.ts)
export default function Layout({ children }: { children: ReactNode }) {
  if (!SHOW_TRIALS) redirect("/");
  return <>{children}</>;
}
