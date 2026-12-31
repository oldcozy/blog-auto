"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";

import { MuseConnect } from "@/components/MuseConnect";
import { SHOW_TRIALS } from "@/lib/features";
import { meApi, PASSWORD_MIN } from "@/lib/api";
import { refreshSession, useSession } from "@/lib/session";

import { InstagramConnect } from "./InstagramConnect";
import { YoutubeConnect } from "./YoutubeConnect";

/** 내 계정: 이름 바꾸기, 비밀번호 바꾸기, Aside 프로필 연결 상태. */
export default function AccountPage() {
  const session = useSession();
  const user = session?.user ?? null;

  const [name, setName] = useState("");
  const [nameBusy, setNameBusy] = useState(false);
  const [nameMessage, setNameMessage] = useState<{ text: string; error?: boolean } | null>(null);

  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [pwBusy, setPwBusy] = useState(false);
  const [pwMessage, setPwMessage] = useState<{ text: string; error?: boolean } | null>(null);

  const [email, setEmail] = useState("");
  const [emailBusy, setEmailBusy] = useState(false);
  const [emailMessage, setEmailMessage] = useState<{ text: string; error?: boolean } | null>(null);

  useEffect(() => {
    if (user) {
      setName(user.display_name);
      setEmail(user.notify_email ?? "");
    }
  }, [user]);

  async function saveEmail(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setEmailBusy(true);
    setEmailMessage(null);
    try {
      await meApi.update({ notify_email: email.trim() });
      await refreshSession().catch(() => {});
      setEmailMessage({ text: email.trim() ? "알림 메일을 저장했어요." : "비웠어요. 알림은 공용 주소로 가요." });
    } catch (e) {
      setEmailMessage({ text: (e as Error).message, error: true });
    } finally {
      setEmailBusy(false);
    }
  }

  async function saveName(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = name.trim();
    if (!value) return setNameMessage({ text: "이름을 적어 주세요.", error: true });
    setNameBusy(true);
    setNameMessage(null);
    try {
      await meApi.update({ display_name: value });
      await refreshSession().catch(() => {});
      setNameMessage({ text: "이름을 바꿨어요." });
    } catch (e) {
      setNameMessage({ text: (e as Error).message, error: true });
    } finally {
      setNameBusy(false);
    }
  }

  async function savePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (next.length < PASSWORD_MIN) return setPwMessage({ text: "새 비밀번호를 적어 주세요.", error: true });
    if (next !== confirm) return setPwMessage({ text: "새 비밀번호 두 칸이 서로 달라요.", error: true });
    if (next === current) return setPwMessage({ text: "지금 비밀번호와 다른 비밀번호를 적어 주세요.", error: true });
    setPwBusy(true);
    setPwMessage(null);
    try {
      await meApi.update({ current_password: current, new_password: next });
      setCurrent("");
      setNext("");
      setConfirm("");
      setPwMessage({ text: "비밀번호를 바꿨어요. 다른 기기에서는 새 비밀번호로 다시 로그인해야 해요." });
    } catch (e) {
      setPwMessage({ text: (e as Error).message, error: true });
    } finally {
      setPwBusy(false);
    }
  }

  if (session && !user) {
    return (
      <main>
        <div className="page-head">
          <h1>계정 관리</h1>
        </div>
        <p className="notice warn">서버가 아직 계정 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>
      </main>
    );
  }

  return (
    <main>
      <div className="page-head">
        <h1>계정 관리</h1>
        <p className="page-lead">내 이름과 비밀번호를 바꿔요.</p>
      </div>
      {!user && <p className="muted">불러오는 중…</p>}

      {user && (
        <>
          <section className="card" aria-labelledby="me-heading">
            <h2 id="me-heading">내 정보</h2>
            <p className="card-sub">
              아이디 <strong>{user.username}</strong>
              {user.is_admin ? " · 관리자" : ""}
            </p>
            <form onSubmit={saveName}>
              <label htmlFor="display-name" style={{ marginTop: 0 }}>
                이름
                <span className="hint">메뉴와, 다른 사람이 내 글을 볼 때 작성자로 보여요</span>
              </label>
              <input
                id="display-name"
                type="text"
                maxLength={50}
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
              {nameMessage && (
                <p className={nameMessage.error ? "notice error" : "notice ok"} role={nameMessage.error ? "alert" : "status"}>
                  {nameMessage.text}
                </p>
              )}
              <div className="actions">
                <button className="btn grow" disabled={nameBusy || name.trim() === user.display_name}>
                  {nameBusy ? "저장 중…" : "이름 저장"}
                </button>
              </div>
            </form>
          </section>

          <section className="card" aria-labelledby="notify-heading">
            <h2 id="notify-heading">알림 메일</h2>
            <p className="card-sub">
              무신사·쿠팡 로그인이 풀리거나 자동 작업에 문제가 생기면 이 주소로 알려요. 비워 두면 서버에 정한 공용 주소로 가요.
            </p>
            <form onSubmit={saveEmail}>
              <label htmlFor="notify-email" style={{ marginTop: 0 }}>
                받을 메일
              </label>
              <input
                id="notify-email"
                type="email"
                inputMode="email"
                autoComplete="email"
                maxLength={254}
                placeholder="me@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
              {emailMessage && (
                <p className={emailMessage.error ? "notice error" : "notice ok"} role={emailMessage.error ? "alert" : "status"}>
                  {emailMessage.text}
                </p>
              )}
              <div className="actions">
                <button className="btn grow" disabled={emailBusy || email.trim() === (user.notify_email ?? "")}>
                  {emailBusy ? "저장 중…" : "알림 메일 저장"}
                </button>
              </div>
            </form>
          </section>

          <section className="card" aria-labelledby="pw-heading">
            <h2 id="pw-heading">비밀번호 바꾸기</h2>
            <p className="card-sub">바꾸면 다른 기기의 로그인은 풀려요. 이 기기는 그대로 써요.</p>
            <form onSubmit={savePassword}>
              {/* 비밀번호 관리자가 어느 계정의 비밀번호인지 알 수 있게 아이디를 숨겨서 같이 둔다 */}
              <input type="text" name="username" autoComplete="username" value={user.username} readOnly hidden />
              <label htmlFor="current-password" style={{ marginTop: 0 }}>
                지금 비밀번호
              </label>
              <input
                id="current-password"
                type="password"
                autoComplete="current-password"
                required
                value={current}
                onChange={(e) => setCurrent(e.target.value)}
              />
              <label htmlFor="new-password">
                새 비밀번호
                <span className="hint">다른 곳에서 쓰지 않는 것으로 정해 주세요</span>
              </label>
              <input
                id="new-password"
                type="password"
                autoComplete="new-password"
                required
                minLength={PASSWORD_MIN}
                value={next}
                onChange={(e) => setNext(e.target.value)}
              />
              <label htmlFor="confirm-password">새 비밀번호 한 번 더</label>
              <input
                id="confirm-password"
                type="password"
                autoComplete="new-password"
                required
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
              />
              {pwMessage && (
                <p className={pwMessage.error ? "notice error" : "notice ok"} role={pwMessage.error ? "alert" : "status"}>
                  {pwMessage.text}
                </p>
              )}
              <div className="actions">
                <button className="btn primary grow" disabled={pwBusy}>
                  {pwBusy ? "바꾸는 중…" : "비밀번호 바꾸기"}
                </button>
              </div>
            </form>
          </section>

          {SHOW_TRIALS && (
          <section className="card" aria-labelledby="aside-heading">
            <h2 id="aside-heading">체험단 신청용 Aside 프로필</h2>
            {user.has_aside_profile ? (
              <p className="card-sub" style={{ marginBottom: 0 }}>
                연결돼 있어요. 체험단 고르기와 신청은 내 Aside 프로필(내 무신사 로그인)로만 해요.
              </p>
            ) : (
              <p className="notice warn" style={{ marginBottom: 0 }}>
                아직 연결되지 않았어요. 연결되기 전에는 체험단 고르기와 신청을 할 수 없어요.{" "}
                {user.is_admin ? (
                  <>
                    <Link href="/admin/users">사용자 관리</Link>에서 내 Aside 프로필 id를 넣어 주세요.
                  </>
                ) : (
                  "관리자에게 연결을 요청하세요."
                )}
              </p>
            )}
          </section>
          )}

          <YoutubeConnect />
          <InstagramConnect />
          <MuseConnect />
        </>
      )}
    </main>
  );
}
