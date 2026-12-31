"use client";

import { useEffect, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { whenLabel, youtubeApi, type YoutubeConnection } from "@/lib/api/social";
import { copyText } from "@/lib/clipboard";

type Message = { text: string; tone: "ok" | "warn" | "error" };

/** 구글에서 돌아왔을 때 주소에 달려 오는 결과(?youtube=) */
const RESULTS: Record<string, Message> = {
  connected: { text: "유튜브를 연결했어요.", tone: "ok" },
  denied: { text: "구글 화면에서 취소해서 연결하지 않았어요.", tone: "warn" },
  expired: { text: "연결을 시작한 지 오래됐거나 이미 끝난 연결이에요. [유튜브 연결]을 다시 눌러 주세요.", tone: "warn" },
  scope: { text: "권한이 빠져서 연결하지 않았어요. 다시 연결하면서 구글 화면의 두 가지(영상 올리기, 유튜브 보기)를 모두 체크해 주세요.", tone: "warn" },
  nochannel: { text: "그 구글 계정에는 유튜브 채널이 없어요. 유튜브에서 채널을 만든 뒤 다시 연결해 주세요.", tone: "warn" },
  app: { text: "구글이 Client ID나 Client secret을 받아 주지 않았어요. 관리자가 다시 넣어 주세요.", tone: "error" },
  network: { text: "구글에 닿지 못해 연결하지 못했어요. 잠시 뒤 다시 해 주세요.", tone: "error" },
  failed: { text: "연결하지 못했어요. 다시 해 주세요.", tone: "error" },
};

/** 유튜브 연결(#226): 상태·연결·끊기는 각자, 구글 앱 값은 관리자만. 저장한 비밀값은 서버가 돌려주지 않는다. */
export function YoutubeConnect() {
  const [data, setData] = useState<YoutubeConnection | null>(null);
  const [loadError, setLoadError] = useState("");
  const [message, setMessage] = useState<Message | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const url = new URL(window.location.href);
    const result = url.searchParams.get("youtube");
    if (result) {
      setMessage(RESULTS[result] ?? RESULTS.failed);
      url.searchParams.delete("youtube");
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
      document.getElementById("youtube")?.scrollIntoView({ block: "start" });
    }
    youtubeApi
      .get()
      .then(setData)
      .catch((e) => setLoadError((e as Error).message));
  }, []);

  async function connect() {
    setBusy(true);
    setMessage(null);
    try {
      window.location.assign((await youtubeApi.connect()).url);
    } catch (e) {
      setMessage({ text: (e as Error).message, tone: "error" });
      setBusy(false);
    }
  }

  async function disconnect() {
    const { revoked, ...next } = await youtubeApi.disconnect();
    setData(next);
    setMessage(
      revoked
        ? { text: "연결을 끊고 저장한 것을 지웠어요.", tone: "ok" }
        : { text: "저장한 것은 지웠어요. 구글 쪽은 확인하지 못했으니 구글 계정의 '타사 앱 및 서비스'에서 이 앱을 지워 주세요.", tone: "warn" },
    );
  }

  const elsewhere = Boolean(data?.public_origin) && data?.public_origin !== window.location.origin;

  return (
    <section className="card" id="youtube" aria-labelledby="youtube-heading">
      <h2 id="youtube-heading">유튜브 연결</h2>
      <p className="card-sub">완성한 숏폼을 내 유튜브 채널에 올릴 때 써요. 올리기는 언제나 내가 누를 때만 해요.</p>
      {message && (
        <p className={`notice ${message.tone}`} role={message.tone === "error" ? "alert" : "status"}>
          {message.text}
        </p>
      )}
      {loadError && <p className="notice error">{loadError}</p>}
      {!data && !loadError && <p className="muted">불러오는 중…</p>}
      {data && (
        <>
          {data.state === "connected" && (
            <p style={{ margin: 0, overflowWrap: "anywhere" }}>
              <span className="badge approved">연결됨</span> <strong>{data.channel_title}</strong>
              {data.checked_at && <span className="field-hint">마지막 확인 {whenLabel(data.checked_at)}</span>}
            </p>
          )}
          {data.state === "lost" && (
            <p className="notice warn">
              연결이 풀렸어요{data.channel_title ? `(${data.channel_title})` : ""}. 다시 연결하면 이어서 쓸 수 있어요.
            </p>
          )}
          {data.state === "none" && !data.problem && <p style={{ margin: 0 }}>아직 연결하지 않았어요.</p>}
          {data.problem && <p className="notice">{data.problem}.</p>}
          {!data.problem && elsewhere && (
            <p className="notice" style={{ marginBottom: 0 }}>
              연결은 <a href={`${data.public_origin}/account#youtube`}>{data.public_origin}</a>에서 해 주세요. 구글이 그 주소로 돌려보내요.
            </p>
          )}
          <div className="actions">
            {!data.problem && !elsewhere && (
              <Button kind={data.state === "connected" ? "secondary" : "primary"} small={data.state === "connected"} disabled={busy} onClick={connect}>
                {busy ? "구글로 가는 중…" : data.state === "none" ? "유튜브 연결" : data.state === "lost" ? "유튜브 다시 연결" : "다른 채널로 바꾸기"}
              </Button>
            )}
            {data.state !== "none" && (
              <ConfirmButton
                label="연결 끊기"
                tone="cancel"
                what="구글에 권한을 거두라고 알리고, 써봄에 저장한 연결 정보를 지워요. 이미 올린 영상은 유튜브에 그대로 있어요."
                disabled={busy}
                onConfirm={disconnect}
                onError={(text) => setMessage({ text, tone: "error" })}
              />
            )}
          </div>
          {data.can_edit_app && <AppValues data={data} onSaved={setData} onMessage={setMessage} />}
          <details style={{ marginTop: 12 }}>
            <summary>무엇을 저장하나요</summary>
            <ul className="hint" style={{ paddingLeft: 20 }}>
              <li>채널 이름과 번호, 연결을 이어 가는 열쇠(암호로 바꿔 저장), 올린 글과 영상 주소를 이 앱의 서버에만 저장해요. 다른 사람에게 주지 않아요.</li>
              <li>영상 올리기와, 올라갔는지 확인하려고 내 채널·내 영상 목록을 읽는 데만 써요.</li>
              <li>
                [연결 끊기]를 누르면 저장한 연결 정보를 지워요.{" "}
                <a href="https://myaccount.google.com/connections" target="_blank" rel="noopener noreferrer">
                  구글 계정의 연결 관리
                </a>
                에서도 끊을 수 있어요.
              </li>
              <li>
                <a href="https://policies.google.com/privacy" target="_blank" rel="noopener noreferrer">
                  구글 개인정보처리방침
                </a>{" "}
                ·{" "}
                <a href="https://www.youtube.com/t/terms" target="_blank" rel="noopener noreferrer">
                  유튜브 약관
                </a>
                (연결하면 이 약관을 따라요)
              </li>
            </ul>
          </details>
        </>
      )}
    </section>
  );
}

/** 관리자: 구글에서 받은 앱 값 붙여 넣기와 구글에 적을 돌아올 주소. */
function AppValues({ data, onSaved, onMessage }: {
  data: YoutubeConnection;
  onSaved: (next: YoutubeConnection) => void;
  onMessage: (message: Message | null) => void;
}) {
  const [clientId, setClientId] = useState(data.client_id);
  const [secret, setSecret] = useState("");
  const [saving, setSaving] = useState(false);
  const [copied, setCopied] = useState(false);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    onMessage(null);
    try {
      onSaved(await youtubeApi.saveApp(clientId.trim(), secret.trim()));
      setSecret("");
      onMessage({ text: "구글 앱 값을 저장했어요. 이제 [유튜브 연결]을 눌러 주세요.", tone: "ok" });
    } catch (e) {
      onMessage({ text: (e as Error).message, tone: "error" });
    } finally {
      setSaving(false);
    }
  }

  async function copy() {
    try {
      await copyText(data.redirect_uri);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      onMessage({ text: "복사하지 못했어요. 주소를 길게 눌러 직접 복사해 주세요.", tone: "error" });
    }
  }

  return (
    <details open={!data.app_saved} style={{ marginTop: 12 }}>
      <summary>구글 앱 값{data.app_saved ? " · 저장됨" : ""}</summary>
      <p className="hint">관리자가 처음 한 번만 해요. 구글 클라우드 화면에서 이 앱을 만들고, 받은 두 값을 여기에 붙여 넣어요.</p>
      {data.redirect_uri && (
        <>
          <label htmlFor="youtube-redirect">
            돌아올 주소
            <span className="hint">구글 화면의 &apos;승인된 리디렉션 URI&apos;에 그대로 붙여 넣어 주세요</span>
          </label>
          <input id="youtube-redirect" type="text" readOnly value={data.redirect_uri} onFocus={(e) => e.target.select()} />
          <div className="actions" style={{ marginTop: 6 }}>
            <Button small onClick={copy}>
              {copied ? "복사했어요" : "돌아올 주소 복사"}
            </Button>
          </div>
        </>
      )}
      <form onSubmit={save} autoComplete="off">
        <label htmlFor="youtube-client-id">Client ID</label>
        <input
          id="youtube-client-id"
          type="text"
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          required
          maxLength={280}
          value={clientId}
          onChange={(e) => setClientId(e.target.value)}
        />
        <label htmlFor="youtube-client-secret">
          Client secret
          {data.app_saved && <span className="hint">저장됨. 저장한 값은 다시 보이지 않아요. 바꿀 때만 새로 넣어 주세요</span>}
        </label>
        <input
          id="youtube-client-secret"
          type="password"
          autoComplete="new-password"
          required
          maxLength={200}
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
        <div className="actions">
          <Button type="submit" disabled={saving || !clientId.trim() || !secret.trim()}>
            {saving ? "저장 중…" : "구글 앱 값 저장"}
          </Button>
        </div>
      </form>
    </details>
  );
}
