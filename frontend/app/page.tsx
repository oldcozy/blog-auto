"use client";

import { useEffect, useState } from "react";

// 1단계 확인용 화면: 프런트 → 백엔드 → DB / 워드프레스 연결 상태를 보여준다.
// 실제 화면 디자인은 4단계에서 만든다.

type Status = { backend: string; db: string; wordpress: string };

const LABELS: Record<keyof Status, string> = {
  backend: "백엔드",
  db: "데이터베이스",
  wordpress: "워드프레스",
};

export default function Home() {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    fetch("/api/status")
      .then((res) => {
        if (!res.ok) throw new Error(String(res.status));
        return res.json();
      })
      .then(setStatus)
      .catch(() => setError(true));
  }, []);

  return (
    <main style={{ maxWidth: 480, margin: "0 auto", padding: 16 }}>
      <h1>blog-auto</h1>
      <h2>연결 상태</h2>
      {error && <p>백엔드에 연결할 수 없습니다.</p>}
      {!error && !status && <p>확인 중…</p>}
      {status && (
        <ul>
          {(Object.keys(LABELS) as (keyof Status)[]).map((key) => (
            <li key={key}>
              {LABELS[key]}: <strong>{status[key]}</strong>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
