"use client";

import { useEffect, useState } from "react";

import { copyText } from "@/lib/clipboard";
import { museApi, museTime, type MuseToken } from "@/lib/api/muse";

/** 뮤즈에 줄 지시 예시(docs/tasks/muse-feed.md "뮤즈에 줄 지시"와 같게). */
export function museInstruction(feedUrl: string): string {
  return [
    `이 주소를 3시간마다 읽어 줘: ${feedUrl}`,
    "응답의 items 하나가 영상 요청 하나야. 각 항목의 title·body_text·place·store_name·store_address와 photos의 사진(url)으로 세로 짧은 영상(9:16, 15~30초)을 만들어 줘.",
    "request_note가 있으면 그 요청을 따라 줘.",
    "한 번 읽은 항목은 다시 나오지 않으니 받은 즉시 저장해 둬. 사진 주소는 48시간 뒤에 막히니 그 안에 내려받아.",
    "items가 비어 있으면 아무것도 하지 마. 이 주소는 비밀이니 다른 사람에게 보여 주지 마.",
  ].join("\n");
}

/**
 * 계정 화면의 "뮤즈 연결"(docs/tasks/muse-feed.md): 피드 열쇠 만들기·바꾸기·끄기.
 * 열쇠가 든 피드 주소는 만들거나 바꾼 직후 이 화면에서 한 번만 보인다.
 */
export function MuseConnect() {
  const [state, setState] = useState<MuseToken | null>(null);
  const [feedUrl, setFeedUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState<"rotate" | "disable" | null>(null);
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);

  useEffect(() => {
    museApi.token().then(setState, (e) => setMessage({ text: (e as Error).message, error: true }));
  }, []);

  async function make() {
    setBusy(true);
    setMessage(null);
    setConfirming(null);
    try {
      const next = await museApi.makeToken();
      setState(next);
      setFeedUrl(next.feed_path ? window.location.origin + next.feed_path : "");
      setMessage({ text: "피드 주소를 만들었어요. 이 화면을 떠나면 다시 볼 수 없으니 지금 복사해 뮤즈에 알려 주세요." });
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
      setFeedUrl("");
      setMessage({ text: "껐어요. 뮤즈가 피드와 사진을 더 읽지 못해요." });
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
        Meta 뮤즈가 이 피드 주소를 주기적으로 읽어, 내가 글 화면에서 &quot;뮤즈로 보내기&quot;한 글만 가져가요. 주소를 아는 사람은
        누구나 읽을 수 있으니 뮤즈에게만 알려 주세요.
      </p>
      {!state && !message && <p className="muted small">불러오는 중…</p>}
      {state && (
        <p className="small" style={{ marginTop: 0 }}>
          {active ? "켜짐" : state.exists ? "꺼짐" : "아직 없음"}
          {active && ` · 마지막으로 읽은 시각 ${state.last_read_at ? museTime(state.last_read_at) : "아직 없음"}`}
        </p>
      )}

      {feedUrl && (
        <>
          <label htmlFor="muse-feed-url" style={{ marginTop: 0 }}>
            피드 주소 <span className="hint">지금 한 번만 보여요</span>
          </label>
          <input id="muse-feed-url" type="text" readOnly value={feedUrl} onFocus={(e) => e.currentTarget.select()} />
          <div className="actions">
            <button type="button" className="btn grow" onClick={() => copy(feedUrl, "피드 주소를 복사했어요.")}>
              주소 복사
            </button>
          </div>
        </>
      )}

      {state && confirming ? (
        <div className="confirm" role="alert">
          <p>
            {confirming === "rotate"
              ? "새 주소를 만들면 지금 주소와 이미 나간 사진 주소가 바로 막혀요. 뮤즈에 새 주소를 다시 알려 줘야 해요."
              : "끄면 뮤즈가 피드와 사진을 읽지 못해요. 다시 쓰려면 새 주소를 만들어야 해요."}
          </p>
          <div className="actions">
            <button
              type="button"
              className={confirming === "disable" ? "btn danger solid grow" : "btn primary grow"}
              disabled={busy}
              onClick={confirming === "rotate" ? make : disable}
            >
              {confirming === "rotate" ? "새 주소 만들기" : "끄기"}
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
                  주소 바꾸기
                </button>
                <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirming("disable")}>
                  끄기
                </button>
              </>
            ) : (
              <button type="button" className="btn primary grow" disabled={busy} onClick={make}>
                {busy ? "만드는 중…" : "피드 주소 만들기"}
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
          {museInstruction(feedUrl || "<피드 주소>")}
        </pre>
        <div className="actions">
          <button
            type="button"
            className="btn small grow"
            onClick={() => copy(museInstruction(feedUrl || "<피드 주소>"), "지시 예시를 복사했어요.")}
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
