"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { ApiError, PASSWORD_MIN, USERNAME_PATTERN, userApi, type AdminUser } from "@/lib/api";
import { SHOW_TRIALS } from "@/lib/features";
import { refreshSession, useSession } from "@/lib/session";

type Message = { text: string; error?: boolean } | null;

const ASIDE_HINT = "PC에서 aside host profiles로 본 PROFILE 값. 이 사람의 무신사 로그인이 된 프로필이어야 해요";

function Note({ message }: { message: Message }) {
  if (!message) return null;
  return (
    <p className={message.error ? "notice error" : "notice ok"} role={message.error ? "alert" : "status"}>
      {message.text}
    </p>
  );
}

/** 사용자 한 명: 이름, Aside 프로필, 비밀번호 재설정, 사용 중지. */
function UserCard({ user, isMe, onSaved }: { user: AdminUser; isMe: boolean; onSaved: (user: AdminUser) => void }) {
  const [name, setName] = useState(user.display_name);
  const [profile, setProfile] = useState(user.aside_profile ?? "");
  const [email, setEmail] = useState(user.notify_email ?? "");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<Message>(null);
  const [confirmDisable, setConfirmDisable] = useState(false);

  useEffect(() => {
    setName(user.display_name);
    setProfile(user.aside_profile ?? "");
    setEmail(user.notify_email ?? "");
  }, [user.display_name, user.aside_profile, user.notify_email]);

  async function save(changes: Parameters<typeof userApi.update>[1], done: string) {
    setBusy(true);
    setMessage(null);
    try {
      const saved = await userApi.update(user.id, changes);
      onSaved(saved);
      setMessage({ text: done });
      // 내 이름이나 내 Aside 프로필을 바꿨으면 메뉴와 체험단 화면에도 반영한다
      if (isMe) refreshSession().catch(() => {});
      return true;
    } catch (e) {
      setMessage({ text: (e as Error).message, error: true });
      return false;
    } finally {
      setBusy(false);
    }
  }

  const nameChanged = name.trim() !== user.display_name;
  const profileChanged = profile.trim() !== (user.aside_profile ?? "");
  const emailChanged = email.trim() !== (user.notify_email ?? "");

  function saveInfo(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim()) return setMessage({ text: "이름을 적어 주세요.", error: true });
    const changes: Parameters<typeof userApi.update>[1] = {};
    if (nameChanged) changes.display_name = name.trim();
    // 빈 문자열이면 연결 해제(그 계정은 체험단 신청·고르기를 못 한다). null은 '바꾸지 않음'이라 쓰지 않는다
    if (profileChanged) changes.aside_profile = profile.trim();
    if (emailChanged) changes.notify_email = email.trim();
    void save(changes, "저장했어요.");
  }

  async function resetPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (password.length < PASSWORD_MIN) return setMessage({ text: "새 비밀번호를 적어 주세요.", error: true });
    const done = isMe
      ? "비밀번호를 바꿨어요. 이 기기는 로그인이 그대로이고, 다른 기기는 다시 로그인해야 해요."
      : "비밀번호를 새로 정했어요. 그 사람에게 알려 주고, 로그인한 뒤 계정 화면에서 바꾸게 하세요.";
    if (await save({ password }, done)) setPassword("");
  }

  async function toggleDisabled() {
    if (await save({ disabled: !user.disabled }, user.disabled ? "다시 쓸 수 있게 했어요." : "사용을 멈췄어요. 이 사람은 로그인할 수 없어요."))
      setConfirmDisable(false);
  }

  return (
    <li className="card user-card">
      <div className="user-head">
        <div className="user-name">
          <strong>{user.display_name}</strong>
          <span className="muted small">{user.username}</span>
        </div>
        <div className="user-badges">
          {isMe && <span className="badge">나</span>}
          {user.is_admin && <span className="badge approved">관리자</span>}
          {user.disabled && <span className="badge failed">사용 중지</span>}
        </div>
      </div>
      {SHOW_TRIALS && <p className="muted small" style={{ margin: "4px 0 0", overflowWrap: "anywhere" }}>
        Aside 프로필: {user.aside_profile ? <code>{user.aside_profile}</code> : <span className="warn-text">연결 안 됨 (체험단 신청·고르기 못 함)</span>}
      </p>}

      <details className="fold">
        <summary>고치기</summary>
        <form onSubmit={saveInfo}>
          <label htmlFor={`user-name-${user.id}`}>
            이름
            <span className="hint">메뉴와 다른 사람 글 목록에 보이는 이름</span>
          </label>
          <input id={`user-name-${user.id}`} type="text" maxLength={50} value={name} disabled={busy} onChange={(e) => setName(e.target.value)} />
          <label htmlFor={`user-aside-${user.id}`}>
            Aside 프로필 id
            <span className="hint">{ASIDE_HINT}. 비우면 연결을 끊어요</span>
          </label>
          <input
            id={`user-aside-${user.id}`}
            type="text"
            maxLength={100}
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            placeholder="예: work-2"
            value={profile}
            disabled={busy}
            onChange={(e) => setProfile(e.target.value)}
          />
          <label htmlFor={`user-email-${user.id}`}>
            알림 메일
            <span className="hint">로그인 풀림·자동 작업 알림을 받을 주소. 비우면 공용 주소</span>
          </label>
          <input
            id={`user-email-${user.id}`}
            type="email"
            inputMode="email"
            maxLength={254}
            placeholder="me@example.com"
            value={email}
            disabled={busy}
            onChange={(e) => setEmail(e.target.value)}
          />
          <div className="actions">
            <button className="btn grow" disabled={busy || (!nameChanged && !profileChanged && !emailChanged)}>
              {busy ? "저장 중…" : "저장"}
            </button>
          </div>
        </form>

        <form onSubmit={resetPassword}>
          <input type="text" name="username" autoComplete="username" value={user.username} readOnly hidden />
          <label htmlFor={`user-pw-${user.id}`}>
            비밀번호 새로 정하기
            <span className="hint">비밀번호를 잊었을 때. 정하면 그 사람의 다른 기기 로그인은 풀려요</span>
          </label>
          <input
            id={`user-pw-${user.id}`}
            type="password"
            autoComplete="new-password"
            minLength={PASSWORD_MIN}
            value={password}
            disabled={busy}
            onChange={(e) => setPassword(e.target.value)}
          />
          <div className="actions">
            <button className="btn grow" disabled={busy || !password}>
              비밀번호 새로 정하기
            </button>
          </div>
        </form>

        {!isMe && (
          <div style={{ marginTop: 16 }}>
            {user.disabled ? (
              <button type="button" className="btn grow" disabled={busy} onClick={toggleDisabled}>
                다시 쓸 수 있게 하기
              </button>
            ) : confirmDisable ? (
              <div className="confirm" role="alert">
                <p>이 사람은 로그인할 수 없게 돼요. 쓴 글과 카드뉴스는 그대로 남아요.</p>
                <div className="actions">
                  <button type="button" className="btn danger solid grow" disabled={busy} onClick={toggleDisabled}>
                    사용 중지
                  </button>
                  <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirmDisable(false)}>
                    그만두기
                  </button>
                </div>
              </div>
            ) : (
              <button type="button" className="link-btn danger" disabled={busy} onClick={() => setConfirmDisable(true)}>
                사용 중지
              </button>
            )}
          </div>
        )}
      </details>
      <Note message={message} />
    </li>
  );
}

/** 새 사용자 만들기. */
function CreateUser({ onCreated }: { onCreated: (user: AdminUser) => void }) {
  const [username, setUsername] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [profile, setProfile] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<Message>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const id = username.trim().toLowerCase();
    if (!USERNAME_PATTERN.test(id)) return setMessage({ text: "아이디는 영어 소문자, 숫자, 밑줄(_)로 3~30자예요.", error: true });
    if (!name.trim()) return setMessage({ text: "이름을 적어 주세요.", error: true });
    if (password.length < PASSWORD_MIN) return setMessage({ text: "처음 비밀번호를 적어 주세요.", error: true });
    setBusy(true);
    setMessage(null);
    try {
      const created = await userApi.create({
        username: id,
        display_name: name.trim(),
        password,
        aside_profile: profile.trim() || null,
      });
      onCreated(created);
      setUsername("");
      setName("");
      setPassword("");
      setProfile("");
      setMessage({ text: `${created.display_name} 계정을 만들었어요. 아이디와 처음 비밀번호를 알려 주세요.` });
    } catch (e) {
      setMessage({ text: e instanceof ApiError && e.status === 409 ? "이미 있는 아이디예요. 다른 아이디를 적어 주세요." : (e as Error).message, error: true });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="create-heading">
      <h2 id="create-heading">사용자 만들기</h2>
      <p className="card-sub">만든 사람은 {SHOW_TRIALS ? "자기 글, 카드뉴스, 체험단, 말투 샘플만" : "자기 글, 카드뉴스, 말투 샘플만"} 고칠 수 있어요. 다른 사람 글은 보기만 해요.</p>
      <form onSubmit={submit}>
        <label htmlFor="new-username" style={{ marginTop: 0 }}>
          아이디
          <span className="hint">로그인할 때 써요. 영어 소문자·숫자·밑줄 3~30자. 예: minji</span>
        </label>
        <input
          id="new-username"
          type="text"
          autoComplete="off"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          maxLength={30}
          required
          value={username}
          disabled={busy}
          onChange={(e) => setUsername(e.target.value)}
        />
        <label htmlFor="new-name">
          이름
          <span className="hint">메뉴와 다른 사람 글 목록에 보이는 이름. 예: 민지</span>
        </label>
        <input id="new-name" type="text" maxLength={50} required value={name} disabled={busy} onChange={(e) => setName(e.target.value)} />
        <label htmlFor="new-password">
          처음 비밀번호
          <span className="hint">알려 주고, 로그인한 뒤 계정 화면에서 바꾸게 하세요</span>
        </label>
        <input
          id="new-password"
          type="password"
          autoComplete="new-password"
          minLength={PASSWORD_MIN}
          required
          value={password}
          disabled={busy}
          onChange={(e) => setPassword(e.target.value)}
        />
        <label htmlFor="new-aside">
          Aside 프로필 id <span className="hint">(선택) {ASIDE_HINT}. 나중에 넣어도 돼요</span>
        </label>
        <input
          id="new-aside"
          type="text"
          maxLength={100}
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          value={profile}
          disabled={busy}
          onChange={(e) => setProfile(e.target.value)}
        />
        <Note message={message} />
        <div className="actions">
          <button className="btn primary grow" disabled={busy}>
            {busy ? "만드는 중…" : "사용자 만들기"}
          </button>
        </div>
      </form>
    </section>
  );
}

export default function AdminUsersPage() {
  const session = useSession();
  const me = session?.user ?? null;
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [error, setError] = useState("");
  const [forbidden, setForbidden] = useState(false);

  const load = useCallback(async () => {
    try {
      setUsers(await userApi.list());
      setError("");
    } catch (e) {
      if (e instanceof ApiError && (e.status === 403 || e.status === 404)) setForbidden(true);
      else setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    if (me?.is_admin) void load();
  }, [me?.is_admin, load]);

  const notAdmin = forbidden || (session !== null && !me?.is_admin);
  const replace = (user: AdminUser) => setUsers((current) => (current ?? []).map((u) => (u.id === user.id ? user : u)));

  return (
    <main>
      <div className="page-head">
        <h1>사용자 관리</h1>
        <p className="page-lead">같이 쓰는 사람의 계정을 만들고, {SHOW_TRIALS ? "비밀번호와 체험단 신청용 Aside 프로필을 정해요." : "비밀번호를 정해요."}</p>
      </div>

      {notAdmin ? (
        <p className="notice warn">관리자만 볼 수 있는 화면이에요.</p>
      ) : (
        <>
          {error && <p className="notice error">{error}</p>}
          {users === null && !error && <p className="muted">불러오는 중…</p>}
          {users && (
            <ul className="user-list">
              {users.map((user) => (
                <UserCard key={user.id} user={user} isMe={user.id === me?.id} onSaved={replace} />
              ))}
            </ul>
          )}
          {users && <CreateUser onCreated={(user) => setUsers((current) => [...(current ?? []), user])} />}
        </>
      )}
    </main>
  );
}
