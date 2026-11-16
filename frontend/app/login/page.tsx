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
      // 서버가 로그인 화면으로 보낼 때 next에는 주소 조각(#...)이 빠지고 이 화면 주소에 남는다.
      // 체험단 가져오기(#d=<데이터>)가 로그인 뒤에도 이어지도록 다시 붙인다.
      const next = new URLSearchParams(window.location.search).get("next");
      const hash = window.location.hash;
      window.location.replace(returnDestination(next && hash && !next.includes("#") ? next + hash : next));
    } catch (error) {
      setError(error instanceof Error ? error.message : "로그인하지 못했어요.");
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <div className="card">
        <div className="login-mark" aria-hidden="true" />
        <h1>잠금 해제</h1>
        <p className="card-sub" style={{ marginTop: 6 }}>
          서비스 비밀번호를 넣어 주세요. 쓰거나 고치던 글이 있었다면 로그인한 뒤 그대로 이어서 쓸 수 있어요.
        </p>
        <form onSubmit={submit}>
          <label htmlFor="password">비밀번호</label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            autoFocus
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          {error && (
            <p className="notice error" role="alert">
              {error}
            </p>
          )}
          <div className="actions">
            <button className="btn primary grow" disabled={busy}>
              {busy ? "확인 중…" : "잠금 해제"}
            </button>
          </div>
        </form>
      </div>
    </main>
  );
}
