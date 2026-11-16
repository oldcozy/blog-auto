"use client";

import { useEffect, useState, type FormEvent } from "react";
import { api, returnDestination } from "../../lib/api";

export default function LoginPage() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [setupRequired, setSetupRequired] = useState(false);

  // 계정이 하나도 없으면 첫 관리자 만드는 방법을 알려 준다
  useEffect(() => {
    api.session().then(
      (session) => setSetupRequired(Boolean(session.setup_required)),
      () => {},
    );
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.login(username.trim().toLowerCase(), password);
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
        <h1>로그인</h1>
        <p className="card-sub" style={{ marginTop: 6 }}>
          관리자에게 받은 아이디와 비밀번호를 넣어 주세요. 쓰거나 고치던 글이 있었다면 로그인한 뒤 그대로 이어서 쓸 수 있어요.
        </p>
        {setupRequired && (
          <div className="notice warn" role="note">
            <p>아직 계정이 없어요. 서버 PC에서 첫 관리자 계정을 먼저 만들어 주세요.</p>
            <p style={{ marginTop: 6, overflowWrap: "anywhere" }}>
              <code>docker compose exec backend python -m app.users create --username 아이디 --display-name 이름 --admin</code>
            </p>
          </div>
        )}
        <form onSubmit={submit}>
          <label htmlFor="username">아이디</label>
          <input
            id="username"
            type="text"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            autoFocus
            required
            maxLength={30}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
          <label htmlFor="password">비밀번호</label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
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
              {busy ? "확인 중…" : "로그인"}
            </button>
          </div>
        </form>
      </div>
    </main>
  );
}
