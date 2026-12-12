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

/** 목록 위 "뮤즈 요청" 묶음에 먼저 보이는 개수(나머지는 [더 보기]). */
const MUSE_GROUP_SHOWN = 3;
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

/** 두 단계 확인 지우기(클립 지우기와 같은 방식: [지우기] → [정말 지우기]/[그만두기]). */
export function MuseDeleteButton({ requestId, onDone, onError, label = "지우기", busy }: {
  requestId: number;
  onDone: () => void | Promise<void>;
  onError?: (message: string) => void;
  label?: string;
  busy?: boolean;
}) {
  const [confirming, setConfirming] = useState(false);
  const [working, setWorking] = useState(false);
  async function remove() {
    setWorking(true);
    try {
      await museApi.remove(requestId);
      setConfirming(false);
      await onDone();
    } catch (e) {
      onError?.((e as Error).message);
    } finally {
      setWorking(false);
    }
  }
  if (confirming) {
    return (
      <>
        <button type="button" className="btn small danger grow" disabled={working || busy} onClick={remove}>
          {working ? "지우는 중…" : "정말 지우기"}
        </button>
        <button type="button" className="btn small grow" disabled={working} onClick={() => setConfirming(false)}>
          그만두기
        </button>
      </>
    );
  }
  return (
    <button type="button" className="btn small danger grow" disabled={busy} onClick={() => setConfirming(true)}>
      {label}
    </button>
  );
}

/** 새 요청(subs_only)이면 자막 있는 판(with_subs)만, 예전 요청이면 자막 없는 판(no_subs)도 '예전 자막 없는 판'으로 접어 둔다. */
export function splitResults(request: Pick<MuseRequest, "results" | "subs_only">) {
  const main = request.results.filter((r) => r.variant === "with_subs");
  const legacy = request.subs_only ? [] : request.results.filter((r) => r.variant === "no_subs");
  return { main, legacy };
}

/** 결과 영상 작게: 첫 프레임 썸네일 + 재생 버튼. 누르면 큰 플레이어로 펼친다(목록을 밀어내지 않게). */
function CompactResult({ result }: { result: MuseResult }) {
  const [open, setOpen] = useState(false);
  if (open) return <ResultList results={[result]} />;
  return (
    <div style={{ margin: "8px 0 0" }}>
      <button type="button" className={css.museThumb} onClick={() => setOpen(true)} aria-label={`${MUSE_VARIANT_LABEL[result.variant]} 영상 펼치기`}>
        <video src={`${museResultUrl(result)}#t=0.1`} muted playsInline preload="metadata" aria-hidden="true" tabIndex={-1} />
        <span className="play" aria-hidden="true">▶</span>
        <span className="small">
          {MUSE_VARIANT_LABEL[result.variant]} · {secondsLabel(result.seconds)}
        </span>
      </button>
    </div>
  );
}

/** 뮤즈 영상 하나 재생과 내려받기(예전 자막 없는 판은 접어 둔다). compact면 썸네일 + 재생 버튼으로 작게 보인다. */
export function MuseResultVideos({ request, compact }: { request: Pick<MuseRequest, "results" | "subs_only">; compact?: boolean }) {
  const { main, legacy } = splitResults(request);
  if (!main.length && !legacy.length) return null;
  return (
    <div>
      <ResultList results={main} compact={compact} />
      {legacy.length > 0 && (
        <details style={{ marginTop: 8 }}>
          <summary className="muted small">예전 자막 없는 판 ({legacy.length}개)</summary>
          <ResultList results={legacy} compact={compact} />
        </details>
      )}
    </div>
  );
}

function ResultList({ results, compact }: { results: MuseResult[]; compact?: boolean }) {
  if (compact) {
    return (
      <div>
        {results.map((result) => (
          <CompactResult key={result.id} result={result} />
        ))}
      </div>
    );
  }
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
              {result.variant === "with_subs" ? "영상" : MUSE_VARIANT_LABEL[result.variant]} 내려받기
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
  const [all, setAll] = useState(false);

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

  // 클립에서 맡긴 요청은 그 클립 칸에 붙는다. 여기에는 클립이 없는(예전·지운 클립) 요청만 남긴다.
  const loose = requests?.filter((item) => item.clip_id === null) ?? [];
  const shown = all ? loose : loose.slice(0, MUSE_GROUP_SHOWN);
  if (loose.length === 0) {
    return message ? <p className={message.error ? "notice error" : "hint"}>{message.text}</p> : null;
  }
  return (
    <section className="card" aria-labelledby="muse-requests-heading">
      <h2 id="muse-requests-heading">뮤즈 요청</h2>
      <p className="card-sub">
        뮤즈가 피드로 글을 가져가 영상을 만들어 돌려줘요. 열쇠는 <Link href="/account">계정 관리</Link>의 &quot;뮤즈 연결&quot;에서
        만들어요.
      </p>
      {shown.map((item) => (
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
          <MuseResultVideos request={item} compact />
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
            <MuseDeleteButton
              requestId={item.id}
              busy={busy !== null}
              onDone={async () => {
                setMessage({ text: "지웠어요. 받은 영상도 같이 지워졌어요." });
                await load();
              }}
              onError={(text) => setMessage({ text, error: true })}
            />
          </div>
        </div>
      ))}
      {loose.length > MUSE_GROUP_SHOWN && (
        <div className="actions">
          <button type="button" className="btn small grow" aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? "접기" : `더 보기 (${loose.length - MUSE_GROUP_SHOWN}개)`}
          </button>
        </div>
      )}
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
  const [error, setError] = useState("");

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
      <MuseResultVideos request={request} />
      {error && <p className="notice error" role="alert">{error}</p>}
      <div className="actions">
        <MuseDeleteButton requestId={request.id} onDone={() => setRequest(null)} onError={setError} />
      </div>
    </section>
  );
}

/** 클립 목록의 한 클립 아래: 써봄 영상과 뮤즈 결과를 나란히 비교(펼칠 때만 영상을 불러온다). 뮤즈 결과가 없으면 아무것도 그리지 않는다. */
export function ClipVideoCompare({ sseobomUrl, request, onDeleted }: { sseobomUrl: string; request: MuseRequest | null; onDeleted?: () => void | Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  if (!request) return null;
  const { main, legacy } = splitResults(request);
  if (!main.length && !legacy.length) return null;
  return (
    <details className={css.compare} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="small">
        영상 비교 · 써봄 {sseobomUrl ? "있음" : "없음"} / 뮤즈 {main.length ? "있음" : "예전 자막 없는 판만"}
      </summary>
      {open && (
        <div className={css.compareGrid}>
          {sseobomUrl && (
            <figure style={{ margin: 0 }}>
              <figcaption className="muted small">써봄</figcaption>
              <video src={sseobomUrl} controls playsInline preload="metadata" className={css.museVideo} />
            </figure>
          )}
          {[...main, ...legacy].map((result) => (
            <figure key={result.id} style={{ margin: 0 }}>
              <figcaption className="muted small">{result.variant === "with_subs" ? "뮤즈" : `뮤즈 · ${MUSE_VARIANT_LABEL[result.variant]}`}</figcaption>
              <video src={museResultUrl(result)} controls playsInline preload="metadata" className={css.museVideo} />
            </figure>
          ))}
        </div>
      )}
      {error && <p className="notice error" role="alert">{error}</p>}
      <div className="actions">
        <MuseDeleteButton requestId={request.id} label="뮤즈 결과 지우기" onDone={() => onDeleted?.()} onError={setError} />
      </div>
    </details>
  );
}
