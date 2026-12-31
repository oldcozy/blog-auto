"use client";

import { useEffect, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { dayLabel, instagramApi, whenLabel, type InstagramConnection } from "@/lib/api/social";
import { copyText } from "@/lib/clipboard";

import { InstagramSteps } from "./InstagramSteps";

type Message = { text: string; tone: "ok" | "warn" | "error" };

/** 끝나는 날이 이만큼 남으면 미리 알린다 */
const SOON_MS = 7 * 24 * 60 * 60 * 1000;

/** 페이스북에서 돌아왔을 때 주소에 달려 오는 결과(?instagram=) */
const RESULTS: Record<string, Message> = {
  connected: { text: "인스타를 연결했어요.", tone: "ok" },
  denied: { text: "페이스북 화면에서 취소해서 연결하지 않았어요.", tone: "warn" },
  expired: { text: "연결을 시작한 지 오래됐거나 이미 끝난 연결이에요. [인스타 연결]을 다시 눌러 주세요.", tone: "warn" },
  scope: { text: "권한이 빠져서 연결하지 않았어요. 다시 연결하면서 모두 허락해 주세요.", tone: "warn" },
  nopage: {
    text: "페이스북 페이지를 찾지 못했어요. 페이지를 만들어 인스타 계정을 연결한 뒤 다시 해 주세요. 이미 있으면 페이스북 화면에서 그 페이지를 골라 주세요.",
    tone: "warn",
  },
  nolink: {
    text: "페이스북 페이지에 연결된 인스타 프로페셔널 계정을 찾지 못했어요. 인스타 계정을 페이지에 연결한 뒤 다시 해 주세요.",
    tone: "warn",
  },
  many: { text: "인스타 계정이 여러 개 골라졌어요. 페이스북 화면에서 인스타 계정을 하나만 골라 다시 연결해 주세요.", tone: "warn" },
  app: { text: "메타가 앱 ID나 앱 시크릿을 받아 주지 않았어요. 관리자가 다시 넣어 주세요.", tone: "error" },
  network: { text: "메타에 닿지 못해 연결하지 못했어요. 잠시 뒤 다시 해 주세요.", tone: "error" },
  failed: { text: "연결하지 못했어요. 다시 해 주세요.", tone: "error" },
};

/** 인스타 연결(#262): 유튜브 연결(YoutubeConnect)과 같은 모양. 상태·연결·끊기는 각자, 메타 앱 값은 관리자만. */
export function InstagramConnect() {
  const [data, setData] = useState<InstagramConnection | null>(null);
  const [loadError, setLoadError] = useState("");
  const [message, setMessage] = useState<Message | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const url = new URL(window.location.href);
    const result = url.searchParams.get("instagram");
    if (result) {
      setMessage(RESULTS[result] ?? RESULTS.failed);
      url.searchParams.delete("instagram");
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
      document.getElementById("instagram")?.scrollIntoView({ block: "start" });
    }
    instagramApi
      .get()
      .then(setData)
      .catch((e) => setLoadError((e as Error).message));
  }, []);

  async function connect() {
    setBusy(true);
    setMessage(null);
    try {
      window.location.assign((await instagramApi.connect()).url);
    } catch (e) {
      setMessage({ text: (e as Error).message, tone: "error" });
      setBusy(false);
    }
  }

  async function disconnect() {
    const { revoked, ...next } = await instagramApi.disconnect();
    setData(next);
    setMessage(
      revoked
        ? { text: "연결을 끊고 저장한 것을 지웠어요.", tone: "ok" }
        : { text: "저장한 것은 지웠어요. 메타 쪽은 확인하지 못했으니 페이스북 설정의 '비즈니스 통합'에서 이 앱을 지워 주세요.", tone: "warn" },
    );
  }

  const elsewhere = Boolean(data?.public_origin) && data?.public_origin !== window.location.origin;
  const left = data?.expires_at ? new Date(data.expires_at).getTime() - Date.now() : Infinity;
  const ending = data?.state === "connected" && left < SOON_MS;
  const calm = data?.state === "connected" && !ending;

  return (
    <section className="card" id="instagram" aria-labelledby="instagram-heading" style={{ scrollMarginTop: 72 }}>
      <h2 id="instagram-heading">인스타 연결</h2>
      <p className="card-sub">완성한 숏폼을 내 인스타 릴스에 올릴 때 쓸 연결이에요. 앱에서 바로 올리는 버튼은 준비하고 있어요.</p>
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
              {data.expires_at && !ending && ` · ${dayLabel(data.expires_at)}까지`}
              {data.checked_at && <span className="field-hint">마지막 확인 {whenLabel(data.checked_at)}</span>}
            </p>
          )}
          {ending && data.expires_at && (
            <p className="notice warn">
              {left > 0
                ? `${dayLabel(data.expires_at)}에 인스타 연결이 끝나요. 미리 다시 연결해 주세요.`
                : `인스타 연결이 ${dayLabel(data.expires_at)}에 끝났어요. 다시 연결해 주세요.`}
            </p>
          )}
          {data.state === "lost" && (
            <p className="notice warn">
              인스타 연결이 풀렸어요{data.channel_title ? `(${data.channel_title})` : ""}. 다시 연결하면 이어서 쓸 수 있어요.
            </p>
          )}
          {data.state === "none" && (
            <p style={{ margin: 0 }}>
              아직 연결하지 않았어요. 처음이면 <strong>페이스북 계정 만들기</strong>부터 해요. 할 일은 아래 &apos;준비 순서&apos;에 있어요.
            </p>
          )}
          {data.problem && <p className="notice">{data.problem}.</p>}
          {!data.problem && elsewhere && (
            <p className="notice" style={{ marginBottom: 0 }}>
              연결은 <a href={`${data.public_origin}/account#instagram`}>{data.public_origin}</a>에서 해 주세요. 페이스북이 그 주소로 돌려보내요.
            </p>
          )}
          <div className="actions">
            {!data.problem && !elsewhere && (
              <Button kind={calm ? "secondary" : "primary"} small={calm} disabled={busy} onClick={connect}>
                {busy ? "페이스북으로 가는 중…" : data.state === "none" ? "인스타 연결" : calm ? "다른 계정으로 바꾸기" : "인스타 다시 연결"}
              </Button>
            )}
            {data.state !== "none" && (
              <ConfirmButton
                label="연결 끊기"
                tone="cancel"
                what="메타에 권한을 거두라고 알리고, 써봄에 저장한 연결 정보를 지워요. 인스타에 있는 게시물은 그대로 있어요."
                disabled={busy}
                onConfirm={disconnect}
                onError={(text) => setMessage({ text, tone: "error" })}
              />
            )}
          </div>
          <InstagramSteps admin={data.can_edit_app} />
          {data.can_edit_app && <MetaAppValues data={data} onSaved={setData} />}
          <details style={{ marginTop: 12 }}>
            <summary>무엇을 저장하나요</summary>
            <ul className="hint" style={{ paddingLeft: 20 }}>
              <li>인스타 계정 이름과 번호, 연결을 이어 가는 열쇠(암호로 바꿔 저장)를 이 앱의 서버에만 저장해요. 다른 사람에게 주지 않아요.</li>
              <li>하루에 한 번 연결이 살아 있는지 읽어 봐요. 인스타에 저절로 올리는 일은 없어요.</li>
              <li>
                [연결 끊기]를 누르면 저장한 연결 정보를 지워요. 페이스북 설정의 &apos;비즈니스 통합&apos;(Business Integrations)에서도 끊을 수 있어요.
              </li>
              <li>
                <a href="https://www.facebook.com/privacy/policy/" target="_blank" rel="noopener noreferrer">
                  메타 개인정보처리방침
                </a>
              </li>
            </ul>
          </details>
        </>
      )}
    </section>
  );
}

/** 관리자: 메타 앱에서 받은 세 값 붙여 넣기와 메타에 적을 돌아올 주소. 결과는 누른 버튼 곁에 보인다(카드 맨 위는 휴대폰에서 멀다). */
function MetaAppValues({ data, onSaved }: {
  data: InstagramConnection;
  onSaved: (next: InstagramConnection) => void;
}) {
  const [appId, setAppId] = useState(data.client_id);
  const [secret, setSecret] = useState("");
  const [configId, setConfigId] = useState(data.config_id);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<Message | null>(null);
  const [copied, setCopied] = useState(false);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setMessage(null);
    try {
      const next = await instagramApi.saveApp(appId.trim(), secret.trim(), configId.trim());
      onSaved(next);
      setSecret("");
      setMessage({
        text: next.state === "connected" ? "메타 앱 값을 저장했어요." : "메타 앱 값을 저장했어요. 이제 이 카드의 [인스타 연결]을 눌러 주세요.",
        tone: "ok",
      });
    } catch (e) {
      setMessage({ text: (e as Error).message, tone: "error" });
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
      setMessage({ text: "복사하지 못했어요. 주소를 길게 눌러 직접 복사해 주세요.", tone: "error" });
    }
  }

  return (
    <details style={{ marginTop: 12 }}>
      <summary>메타 앱 값{data.app_saved ? " · 저장됨" : ""}</summary>
      <p className="hint">관리자가 처음 한 번만 해요. 메타 화면에서 앱을 만들고, 받은 세 값을 여기에 붙여 넣어요.</p>
      {data.redirect_uri && (
        <>
          <label htmlFor="instagram-redirect">
            돌아올 주소
            <span className="hint">메타 화면의 &apos;Valid OAuth Redirect URIs&apos;에 그대로 붙여 넣어 주세요</span>
          </label>
          <input id="instagram-redirect" type="text" readOnly value={data.redirect_uri} onFocus={(e) => e.target.select()} />
          <div className="actions" style={{ marginTop: 6 }}>
            <Button small onClick={copy}>
              {copied ? "복사했어요" : "돌아올 주소 복사"}
            </Button>
          </div>
        </>
      )}
      <form onSubmit={save} autoComplete="off">
        <label htmlFor="instagram-app-id">
          앱 ID
          <span className="hint">App settings → Basic의 App ID</span>
        </label>
        <input
          id="instagram-app-id"
          type="text"
          inputMode="numeric"
          autoComplete="off"
          required
          maxLength={40}
          value={appId}
          onChange={(e) => setAppId(e.target.value)}
        />
        <label htmlFor="instagram-app-secret">
          앱 시크릿
          <span className="hint">
            {data.app_saved ? "저장됨. 저장한 값은 다시 보이지 않아요. 바꿀 때만 새로 넣어 주세요" : "같은 화면의 App secret"}
          </span>
        </label>
        <input
          id="instagram-app-secret"
          type="password"
          autoComplete="new-password"
          required
          maxLength={200}
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
        <label htmlFor="instagram-config-id">
          구성 ID
          <span className="hint">Facebook Login for Business → Configurations의 Configuration ID</span>
        </label>
        <input
          id="instagram-config-id"
          type="text"
          inputMode="numeric"
          autoComplete="off"
          required
          maxLength={40}
          value={configId}
          onChange={(e) => setConfigId(e.target.value)}
        />
        {message && (
          <p className={`notice ${message.tone}`} role={message.tone === "error" ? "alert" : "status"}>
            {message.text}
          </p>
        )}
        <div className="actions">
          <Button type="submit" disabled={saving || !appId.trim() || !secret.trim() || !configId.trim()}>
            {saving ? "저장 중…" : "메타 앱 값 저장"}
          </Button>
        </div>
      </form>
    </details>
  );
}
