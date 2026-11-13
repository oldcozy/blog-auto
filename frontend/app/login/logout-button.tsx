"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { api } from "../../lib/api";

export default function LogoutButton() {
  const pathname = usePathname();
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api.session().then((session) => {
      if (active) setVisible(session.locked && session.authenticated);
    }).catch(() => { if (active) setVisible(false); });
    return () => { active = false; };
  }, [pathname]);
  if (!visible || pathname === "/login") return null;
  return (
    <div style={{ marginBottom: 12, textAlign: "right" }}>
      <button className="btn" disabled={busy} onClick={async () => {
        setBusy(true);
        setError("");
        try {
          await api.logout();
          window.location.replace("/login");
        } catch {
          setError("로그아웃에 실패했습니다. 다시 시도해 주세요.");
          setBusy(false);
        }
      }}>로그아웃</button>
      {error && <p className="notice error" role="alert">{error}</p>}
    </div>
  );
}
