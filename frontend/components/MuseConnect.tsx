"use client";

import { useEffect, useState } from "react";

import { copyText } from "@/lib/clipboard";
import { MUSE_FEED_PATH, MUSE_RESULTS_PATH, museApi, museTime, type MuseStatusId, type MuseToken } from "@/lib/api/muse";

/** 뮤즈에 줄 지시 예시(docs/tasks/muse-feed.md "뮤즈에 줄 지시"와 같게). */
export function museInstruction(feedUrl: string, token: string, statusUrl = "<상태 주소>"): string {
  const origin = feedUrl.slice(0, Math.max(0, feedUrl.length - MUSE_FEED_PATH.length));
  return [
    `30초마다 상태 주소를 헤더 없이 GET으로 봐: ${statusUrl}`,
    `응답 {"version", "pending"}의 version이 지난번과 달라지면(그리고 10분마다 한 번은) 이 주소를 GET으로 읽어 줘: ${feedUrl}`,
    `읽을 때와 media의 url을 내려받을 때 모두 헤더 \`Authorization: Bearer ${token}\`를 붙여.`,
    "응답의 items 하나가 영상 요청 하나야(id는 바뀌지 않는 요청 번호). 각 항목의 title·body_text·place·store_name·store_address와 media(사진 photo·영상 video, url)로 세로 짧은 영상(9:16, 15~30초)을 만들어 줘.",
    "request_note가 있으면 그 요청을 따라 줘.",
    "한 번 읽은 항목은 다시 나오지 않으니 받은 즉시 저장해 둬. media 주소는 48시간 뒤에 막히니 그 안에 내려받아.",
    `영상을 다 만들면 ${origin}${MUSE_RESULTS_PATH} 로 POST 해 줘(같은 Authorization 헤더). multipart 칸: request_id(항목 id), with_subs(자막 있는 mp4), no_subs(자막 없는 mp4). h264+aac, 120초 이하, 한 번에 95MB까지라 크면 파일을 하나씩 따로 보내.`,
    "items가 비어 있으면 아무것도 하지 마. 열쇠와 상태 주소는 비밀이니 다른 사람에게 보여 주지 마.",
  ].join("\n");
}

/**
 * 계정 화면의 "뮤즈 연결"(docs/tasks/muse-feed.md): 피드 열쇠 만들기·바꾸기·끄기.
 * 피드 주소(열쇠 없음)는 늘 보이고, 열쇠는 만들거나 바꾼 직후 이 화면에서 한 번만 보인다.
 */
export function MuseConnect() {
  const [state, setState] = useState<MuseToken | null>(null);
  const [token, setToken] = useState("");
  const [feedUrl, setFeedUrl] = useState(MUSE_FEED_PATH);
  const [statusState, setStatusState] = useState<MuseStatusId | null>(null);
  const [statusUrl, setStatusUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState<"rotate" | "disable" | null>(null);
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);

  useEffect(() => {
    setFeedUrl(window.location.origin + MUSE_FEED_PATH);
    museApi.token().then(setState, (e) => setMessage({ text: (e as Error).message, error: true }));
    museApi.statusId().then(setStatusState, () => setStatusState({ exists: false, created_at: null }));
  }, []);

  async function makeStatus() {
    setBusy(true);
    setMessage(null);
    try {
      const next = await museApi.makeStatusId();
      setStatusState(next);
      setStatusUrl(next.status_path ? window.location.origin + next.status_path : "");
      setMessage({ text: "상태 주소를 만들었어요. 이 화면을 떠나면 다시 볼 수 없으니 지금 복사해 뮤즈에 알려 주세요." });
    } catch (e) {
      setMessage({ text: (e as Error).message, error: true });
    } finally {
      setBusy(false);
    }
  }

  async function make() {
    setBusy(true);
    setMessage(null);
    setConfirming(null);
    try {
      const next = await museApi.makeToken();
      setState(next);
      setToken(next.token ?? "");
      setMessage({ text: "열쇠를 만들었어요. 이 화면을 떠나면 다시 볼 수 없으니 지금 복사해 뮤즈에 알려 주세요." });
    } catch (e) {
      setMessage({ text: (e as Error).message, error: true });
    } finally {
      setBusy(false);
    }
  }

  async function disable() {
    setBusy(true);
    setMessage(null);
    setConfirming(null);
    try {
      setState(await museApi.disableToken());
      setToken("");
      setMessage({ text: "껐어요. 뮤즈가 피드와 사진·영상을 더 읽지 못해요." });
    } catch (e) {
      setMessage({ text: (e as Error).message, error: true });
    } finally {
      setBusy(false);
    }
  }

  async function copy(text: string, done: string) {
    try {
      await copyText(text);
      setMessage({ text: done });
    } catch {
      setMessage({ text: "복사하지 못했어요. 길게 눌러 직접 복사해 주세요.", error: true });
    }
  }

  const active = state?.exists && state.enabled;

  return (
    <section className="card" aria-labelledby="muse-connect-heading">
      <h2 id="muse-connect-heading">뮤즈 연결</h2>
      <p className="card-sub">
        Meta 뮤즈가 피드 주소를 10분마다 열쇠와 함께 읽어, 내가 클립 화면에서 &quot;뮤즈로 보내기&quot;한 완성 글만 가져가요. 열쇠를
        가진 사람은 누구나 읽을 수 있으니 뮤즈에게만 알려 주세요.
      </p>
      {!state && !message && <p className="muted small">불러오는 중…</p>}
      {state && (
        <p className="small" style={{ marginTop: 0 }}>
          {active ? "켜짐" : state.exists ? "꺼짐" : "아직 없음"}
          {active && ` · 마지막으로 읽은 시각 ${state.last_read_at ? museTime(state.last_read_at) : "아직 없음"}`}
        </p>
      )}

      <label htmlFor="muse-feed-url" style={{ marginTop: 0 }}>
        피드 주소
      </label>
      <input id="muse-feed-url" type="text" readOnly value={feedUrl} onFocus={(e) => e.currentTarget.select()} />
      <div className="actions">
        <button type="button" className="btn grow" onClick={() => copy(feedUrl, "피드 주소를 복사했어요.")}>
          주소 복사
        </button>
      </div>

      {token && (
        <>
          <label htmlFor="muse-token">
            열쇠 <span className="hint">지금 한 번만 보여요</span>
          </label>
          <input id="muse-token" type="text" readOnly value={token} onFocus={(e) => e.currentTarget.select()} />
          <p className="hint" style={{ marginTop: 4 }}>
            뮤즈는 헤더 <code style={{ wordBreak: "break-all" }}>Authorization: Bearer 열쇠</code>로 읽어요.
          </p>
          <div className="actions">
            <button type="button" className="btn grow" onClick={() => copy(token, "열쇠를 복사했어요.")}>
              열쇠 복사
            </button>
          </div>
        </>
      )}

      <label htmlFor="muse-status-url">
        상태 주소 <span className="hint">열쇠 없이 {"{version, pending}"}만 보여요. 뮤즈가 30초마다 보고 바뀔 때만 피드를 읽어요</span>
      </label>
      {statusUrl ? (
        <>
          <input id="muse-status-url" type="text" readOnly value={statusUrl} onFocus={(e) => e.currentTarget.select()} />
          <p className="hint" style={{ marginTop: 4 }}>
            지금 한 번만 보여요.
          </p>
        </>
      ) : (
        <p className="small" id="muse-status-url" style={{ margin: "0 0 4px" }}>
          {statusState === null
            ? "불러오는 중…"
            : statusState.exists
              ? `있음 · 만든 시각 ${museTime(statusState.created_at)} (주소는 새로 만들 때만 보여요)`
              : "아직 없음"}
        </p>
      )}
      <div className="actions">
        {statusUrl && (
          <button type="button" className="btn grow" onClick={() => copy(statusUrl, "상태 주소를 복사했어요.")}>
            상태 주소 복사
          </button>
        )}
        <button type="button" className="btn grow" disabled={busy || statusState === null} onClick={makeStatus}>
          {statusState?.exists ? "상태 주소 새로 만들기" : "상태 주소 만들기"}
        </button>
      </div>
      {statusState?.exists && !statusUrl && (
        <p className="hint" style={{ marginTop: 4 }}>
          새로 만들면 옛 상태 주소는 바로 막혀요.
        </p>
      )}

      {state && confirming ? (
        <div className="confirm" role="alert">
          <p>
            {confirming === "rotate"
              ? "새 열쇠를 만들면 지금 열쇠와 이미 나간 사진·영상 주소가 바로 막혀요. 뮤즈에 새 열쇠를 다시 알려 줘야 해요."
              : "끄면 뮤즈가 피드와 사진·영상을 읽지 못해요. 다시 쓰려면 새 열쇠를 만들어야 해요."}
          </p>
          <div className="actions">
            <button
              type="button"
              className={confirming === "disable" ? "btn danger solid grow" : "btn primary grow"}
              disabled={busy}
              onClick={confirming === "rotate" ? make : disable}
            >
              {confirming === "rotate" ? "새 열쇠 만들기" : "끄기"}
            </button>
            <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirming(null)}>
              그만두기
            </button>
          </div>
        </div>
      ) : (
        state && (
          <div className="actions">
            {active ? (
              <>
                <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirming("rotate")}>
                  열쇠 바꾸기
                </button>
                <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirming("disable")}>
                  끄기
                </button>
              </>
            ) : (
              <button type="button" className="btn primary grow" disabled={busy} onClick={make}>
                {busy ? "만드는 중…" : "열쇠 만들기"}
              </button>
            )}
          </div>
        )
      )}

      <details style={{ marginTop: 8 }}>
        <summary className="muted small" style={{ fontWeight: 700 }}>
          뮤즈에 줄 지시 예시
        </summary>
        <pre className="small" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all", margin: "8px 0", fontFamily: "inherit" }}>
          {museInstruction(feedUrl, token || "<열쇠>", statusUrl || undefined)}
        </pre>
        <div className="actions">
          <button
            type="button"
            className="btn small grow"
            onClick={() => copy(museInstruction(feedUrl, token || "<열쇠>", statusUrl || undefined), "지시 예시를 복사했어요.")}
          >
            지시 복사
          </button>
        </div>
      </details>

      {message && (
        <p className={message.error ? "notice error" : "hint"} role={message.error ? "alert" : "status"}>
          {message.text}
        </p>
      )}
    </section>
  );
}
