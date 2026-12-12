"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import {
  MUSE_STATUS_LABEL,
  MUSE_VARIANT_LABEL,
  museApi,
  museResultUrl,
  museTime,
  type MuseRequest,
  type MuseResult,
} from "@/lib/api/muse";

import css from "@/app/clips/clips.module.css";

/**
 * 뮤즈로 영상 만들기(docs/tasks/muse-feed.md) 화면 조각. 2단계(12-12)부터 클립 화면에만 있다.
 * - 3단계(12-12)부터 보내기는 클립에서 한다: /clips/new에서 만들 곳을 뮤즈로 고르고, 클립 화면 [뮤즈에게 맡기기].
 * - MuseRequests: 클립 목록(/clips) 위 "뮤즈 요청" 묶음(취소·다시 보내기, 결과 영상 보기·내려받기).
 * - MuseClipResults: 클립 화면(/clips/[id])에서 이 글의 뮤즈 결과 영상.
 * 열쇠는 계정 화면 "뮤즈 연결"(MuseConnect)에서 만든다.
 */

const BADGE: Record<string, string> = { waiting: "queued", taken: "draft", done: "published" };
const sizeLabel = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(1)}MB`;
const secondsLabel = (seconds: number) => `${Math.round(seconds)}초`;

export function MuseStatusBadge({ request }: { request: MuseRequest }) {
  return <span className={`badge ${BADGE[request.status] ?? ""}`}>뮤즈 {MUSE_STATUS_LABEL[request.status]}</span>;
}

export function statusLine(request: MuseRequest): string {
  if (request.status === "waiting") return `보낸 시각 ${museTime(request.updated_at ?? request.created_at)}`;
  if (request.status === "taken") return `가져간 시각 ${museTime(request.taken_at)}`;
  if (request.status === "done") return `받은 시각 ${museTime(request.updated_at)}`;
  return "";
}

/** 뮤즈가 결과를 올리며 알려 준 바꾼 점(3단계 notes). */
export function MuseNotes({ notes }: { notes: string }) {
  return (
    <p className="small" style={{ whiteSpace: "pre-line", margin: "8px 0 0" }}>
      <strong>뮤즈가 바꾼 점</strong> {notes}
    </p>
  );
}

/** 결과 영상(자막 있음/없음) 재생과 내려받기. */
export function MuseResultVideos({ results }: { results: MuseResult[] }) {
  if (!results.length) return null;
  return (
    <div>
      {results.map((result) => (
        <figure key={result.id} style={{ margin: "12px 0 0" }}>
          <figcaption className="muted small" style={{ marginBottom: 6 }}>
            {MUSE_VARIANT_LABEL[result.variant]} · {secondsLabel(result.seconds)} · {sizeLabel(result.size_bytes)}
          </figcaption>
          <video
            src={museResultUrl(result)}
            controls
            playsInline
            preload="metadata"
            className={css.museVideo}
            style={{ aspectRatio: result.width && result.height ? `${result.width} / ${result.height}` : "9 / 16" }}
          />
          <div className="actions">
            <a className="btn small grow" href={museResultUrl(result, true)} download>
              {MUSE_VARIANT_LABEL[result.variant]} 내려받기
            </a>
          </div>
        </figure>
      ))}
    </div>
  );
}

/** 클립 목록 위 "뮤즈 요청" 묶음. 요청이 없으면 아무것도 그리지 않는다. */
export function MuseRequests() {
  const [requests, setRequests] = useState<MuseRequest[] | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);

  const load = useCallback(async () => {
    try {
      setRequests((await museApi.list()).requests);
    } catch {
      setRequests([]); // 뮤즈를 쓰지 않거나 서버가 아직 모르면 묶음을 숨긴다
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function act(id: number, work: () => Promise<unknown>, done: string) {
    setBusy(id);
    setMessage(null);
    try {
      await work();
      setMessage({ text: done });
    } catch (e) {
      setMessage({ text: (e as Error).message, error: true });
    } finally {
      await load();
      setBusy(null);
    }
  }

  if (!requests || requests.length === 0) {
    return message ? <p className={message.error ? "notice error" : "hint"}>{message.text}</p> : null;
  }
  return (
    <section className="card" aria-labelledby="muse-requests-heading">
      <h2 id="muse-requests-heading">뮤즈 요청</h2>
      <p className="card-sub">
        뮤즈가 피드로 글을 가져가 영상을 만들어 돌려줘요. 열쇠는 <Link href="/account">계정 관리</Link>의 &quot;뮤즈 연결&quot;에서
        만들어요.
      </p>
      {requests.map((item) => (
        <div key={item.id} className={css.museItem}>
          <div>
            <strong>{item.post_title || `글 #${item.post_id}`}</strong>
          </div>
          <div className="muted small">
            <MuseStatusBadge request={item} /> {statusLine(item)}
          </div>
          {item.note && <div className="small">메모: {item.note}</div>}
          {item.notes && <MuseNotes notes={item.notes} />}
          {item.clip_id && (
            <div className="small">
              <Link href={`/clips/${item.clip_id}#video`}>맡긴 클립 보기</Link>
            </div>
          )}
          <MuseResultVideos results={item.results} />
          <div className="actions">
            {(item.status === "taken" || item.status === "done") && (
              <button
                type="button"
                className="btn small grow"
                disabled={busy !== null}
                onClick={() =>
                  act(item.id, () => museApi.resend(item.id), "다시 보냈어요. 뮤즈가 다음에 읽을 때 또 가져가요.")
                }
              >
                다시 보내기
              </button>
            )}
            {(item.status === "waiting" || item.status === "taken") && (
              <button
                type="button"
                className="btn small grow"
                disabled={busy !== null}
                onClick={() => act(item.id, () => museApi.cancel(item.id), "취소했어요. 사진·영상 주소도 막혔어요.")}
              >
                취소
              </button>
            )}
          </div>
        </div>
      ))}
      {message && (
        <p className={message.error ? "notice error" : "hint"} role={message.error ? "alert" : "status"}>
          {message.text}
        </p>
      )}
    </section>
  );
}

/** 클립 화면: 이 글에 뮤즈 결과가 있으면 그린다(없으면 아무것도 그리지 않음). 자기 클립에서만 부른다. */
export function MuseClipResults({ postId }: { postId: number }) {
  const [request, setRequest] = useState<MuseRequest | null>(null);

  useEffect(() => {
    let cancelled = false;
    museApi
      .list()
      .then((data) => {
        // 이 글의 요청 중 결과가 있는 가장 최근 것(뒤에 새로 보낸 요청이 아직 결과가 없어도 받은 영상은 보인다)
        if (!cancelled) setRequest(data.requests.find((item) => item.post_id === postId && item.results.length) ?? null);
      })
      .catch(() => {
        // 결과를 못 읽어도 클립 화면은 그대로 쓴다
      });
    return () => {
      cancelled = true;
    };
  }, [postId]);

  if (!request || !request.results.length) return null;
  return (
    <section className="card" aria-labelledby="muse-results-heading">
      <h2 id="muse-results-heading">뮤즈가 만든 영상</h2>
      <p className="card-sub">
        <MuseStatusBadge request={request} /> {statusLine(request)}
      </p>
      <MuseResultVideos results={request.results} />
    </section>
  );
}
