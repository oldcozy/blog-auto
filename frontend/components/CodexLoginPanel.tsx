"use client";

import { useEffect, useState } from "react";

import { codexLoginApi, loginsApi, type CodexLoginView, type ServiceLoginView } from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { useSession } from "@/lib/session";

/**
 * Codex 다시 로그인(기기 코드, docs/tasks/login-state.md '블로그' 2).
 * 관리자가 [Codex 다시 로그인]을 누르면 서버가 일회용 코드를 받아 보여 주고, 관리자는 휴대폰에서 주소를 열어
 * 회사 ChatGPT로 로그인한 뒤 코드를 넣는다. 앱은 비밀번호를 받지 않는다.
 *
 * mode="banner": Codex 로그인이 풀렸을 때만 보인다(블로그 목록). 관리자가 아니면 '관리자에게 알려 주세요'.
 * mode="settings": 관리자에게 늘 보인다(블로그 설정).
 */
const ACTIVE = new Set(["starting", "waiting"]);
const POLL_MS = 2000;

const timeLeft = (iso: string | null, now: number) => {
  if (!iso) return "";
  const seconds = Math.max(0, Math.round((new Date(iso).getTime() - now) / 1000));
  return `${Math.floor(seconds / 60)}분 ${String(seconds % 60).padStart(2, "0")}초 남음`;
};

export function CodexLoginPanel({ mode }: { mode: "banner" | "settings" }) {
  const session = useSession();
  const isAdmin = !!session?.user?.is_admin;
  const [codex, setCodex] = useState<ServiceLoginView | null>(null);
  const [view, setView] = useState<CodexLoginView | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  // Codex 로그인 상태(앱 전체)
  useEffect(() => {
    let active = true;
    loginsApi
      .list()
      .then((data) => active && setCodex(data.items.find((item) => item.service === "codex") ?? null))
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [view?.status]);

  // 진행 상태(관리자만). 코드를 기다리는 동안 자주 새로 읽는다
  useEffect(() => {
    if (!isAdmin) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = async () => {
      try {
        const next = await codexLoginApi.get();
        if (!active) return;
        setView(next);
        if (ACTIVE.has(next.status)) timer = setTimeout(load, POLL_MS);
      } catch {
        if (active) timer = setTimeout(load, POLL_MS * 3);
      }
    };
    load();
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
  }, [isAdmin, view?.status]);

  useEffect(() => {
    if (view?.status !== "waiting") return;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(tick);
  }, [view?.status]);

  const lost = codex?.state === "lost";
  if (mode === "banner" && !lost) return null;
  if (mode === "settings" && !isAdmin) return null;
  if (!session) return null;

  async function act(action: "start" | "cancel") {
    setBusy(true);
    setError("");
    try {
      setView(action === "start" ? await codexLoginApi.start() : await codexLoginApi.cancel());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function copyCode(code: string) {
    try {
      await copyText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("복사하지 못했어요. 코드를 직접 옮겨 적어 주세요.");
    }
  }

  const status = view?.status ?? "idle";
  const running = ACTIVE.has(status);

  return (
    <section className={mode === "banner" ? "notice error" : "card"} role={mode === "banner" ? "alert" : undefined}>
      {mode === "settings" && <h2 className="card-head">Codex 로그인(AI 글쓰기)</h2>}
      <p>
        {lost
          ? "Codex 로그인이 풀려서 블로그 초안·후기 첨삭·카드뉴스 문구를 쓰지 못하고 있어요."
          : "Codex(회사 ChatGPT 계정)로 AI 글을 써요. 로그인이 풀리면 여기서 휴대폰으로 다시 로그인할 수 있어요."}
      </p>

      {!isAdmin && <p className="hint">관리자에게 알려 주세요. 관리자가 이 화면에서 다시 로그인할 수 있어요.</p>}

      {isAdmin && status === "waiting" && view && (
        <div>
          <p>
            1.{" "}
            <a href={view.url} target="_blank" rel="noreferrer noopener">
              {view.url}
            </a>{" "}
            를 열고 회사 ChatGPT 계정으로 로그인해 주세요.
          </p>
          <p>2. 아래 코드를 넣어 주세요. 내가 방금 누른 게 아니라면 넣지 마세요.</p>
          <p>
            <strong style={{ fontSize: "1.6em", letterSpacing: "0.08em" }}>{view.code}</strong>{" "}
            <button type="button" className="btn small" onClick={() => copyCode(view.code)}>
              {copied ? "복사했어요" : "코드 복사"}
            </button>
          </p>
          <p className="hint">{timeLeft(view.expires_at, now)} · 승인하면 이 화면이 저절로 바뀌어요.</p>
        </div>
      )}

      {isAdmin && view && status !== "waiting" && view.message && <p className="hint">{view.message}</p>}
      {error && <p className="notice error">{error}</p>}

      {isAdmin && (
        <p>
          {running ? (
            <button type="button" className="btn" disabled={busy} onClick={() => act("cancel")}>
              취소
            </button>
          ) : (
            <button type="button" className="btn primary" disabled={busy} onClick={() => act("start")}>
              Codex 다시 로그인
            </button>
          )}
        </p>
      )}
    </section>
  );
}
