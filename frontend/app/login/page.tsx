"use client";

import { useState, type FormEvent } from "react";
import { api, returnDestination } from "../../lib/api";

export default function LoginPage() {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.login(password);
      window.location.replace(returnDestination(new URLSearchParams(window.location.search).get("next")));
    } catch (error) {
      setError(error instanceof Error ? error.message : "로그인에 실패했습니다.");
      setBusy(false);
    }
  }

  return (
    <main className="card" style={{ marginTop: 32 }}>
      <h1>블로그 잠금 해제</h1>
      <p className="muted">계속하려면 서비스 비밀번호를 입력해 주세요.</p>
      <form onSubmit={submit}>
        <label htmlFor="password">비밀번호</label>
        <input id="password" type="password" autoComplete="current-password" autoFocus required
          value={password} onChange={(event) => setPassword(event.target.value)}
          style={{ width: "100%", padding: "12px", border: "1px solid var(--border)", borderRadius: 10,
            background: "var(--surface)", color: "var(--text)", font: "inherit" }} />
        {error && <p className="notice error" role="alert">{error}</p>}
        <div className="actions">
          <button className="btn primary grow" disabled={busy}>{busy ? "확인 중…" : "잠금 해제"}</button>
        </div>
      </form>
    </main>
  );
}
