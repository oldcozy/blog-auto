"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import {
  MUSE_NOTE_MAX,
  MUSE_OPEN_POLL_MS,
  MUSE_STATUS_LABEL,
  MUSE_VOICES,
  MUSE_VOICE_DEFAULT,
  MUSE_VARIANT_LABEL,
  elapsedLabel,
  museApi,
  museOpen,
  museVoiceLabel,
  museReceivedAt,
  museResultUrl,
  museSince,
  museStale,
  museTime,
  type ClipWithVoice,
  type MuseRequest,
  type MuseResult,
} from "@/lib/api/muse";
import { clipApi } from "@/lib/api/clips";
import { usePolling } from "@/lib/poll";
import { ConfirmButton } from "@/components/ui/ConfirmButton";

import css from "@/app/clips/clips.module.css";

/**
 * 뮤즈로 영상 만들기(docs/tasks/muse-feed.md) 화면 조각. 2단계(12-12)부터 클립 화면에만 있다.
 * - 3단계(12-12)부터 보내기는 클립에서 한다: /clips/new에서 만들 곳을 뮤즈로 고르고, 클립 화면 [뮤즈에게 맡기기].
 * - MuseRequests: 클립 목록(/clips) 위 "뮤즈 요청" 묶음(clip_id가 빈 요청만: 취소·다시 보내기·지우기, 결과 영상 보기·내려받기).
 * - 클립 화면의 뮤즈 영상은 클립 화면의 "뮤즈 영상" 카드(VideoCard) 한 곳에서 보기·내려받기·지우기(12-13 infra 결정).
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

/** 상태 한 줄. 받은 시각은 결과 영상 행의 시각(교체하면 바뀐다), 진행 중이면 지난 시간도 붙인다(now를 주면). */
export function statusLine(request: MuseRequest, now?: number): string {
  const elapsed = now !== undefined && museOpen(request) ? elapsedLabel(museSince(request), now) : "";
  if (request.status === "waiting") return `보낸 시각 ${museTime(museSince(request))}${elapsed ? ` · ${elapsed} 지남` : ""}`;
  if (request.status === "taken") return `가져간 시각 ${museTime(request.taken_at)}${elapsed ? ` · ${elapsed}째 만드는 중` : ""}`;
  if (request.status === "done") return `받은 시각 ${museTime(museReceivedAt(request))}`;
  return "";
}

/** 지금 시각(지난 시간 표시용). intervalMs마다 화면을 다시 그린다. */
export function useNow(intervalMs = 30_000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}

/** 진행 중인 요청이 오래 걸리면(lib/api/muse.ts 기준 상수) 안내. 아니면 아무것도 그리지 않는다. */
export function MuseStaleNotice({ request, now, children }: { request: MuseRequest | null | undefined; now: number; children?: React.ReactNode }) {
  if (!request || !museStale(request, now)) return null;
  const elapsed = elapsedLabel(museSince(request), now);
  return (
    <div className="notice warn" role="note">
      <p style={{ margin: 0 }}>
        {request.status === "waiting"
          ? `맡긴 지 ${elapsed}이 지났는데 뮤즈가 아직 안 가져갔어요. 뮤즈가 멈췄거나 연결이 끊겼을 수 있어요. 계정 관리의 "뮤즈 연결"을 확인하거나, 취소하고 다시 맡겨 보세요.`
          : `뮤즈가 가져간 지 ${elapsed}이 지났는데 아직 영상이 안 왔어요. 뮤즈가 멈췄을 수 있어요. 요청을 취소하고 다시 맡겨 보세요.`}
      </p>
      {children}
    </div>
  );
}

/** 뮤즈가 결과를 올리며 알려 준 바꾼 점(3단계 notes). */
export function MuseNotes({ notes }: { notes: string }) {
  return (
    <p className="small" style={{ whiteSpace: "pre-line", margin: "8px 0 0" }}>
      <strong>뮤즈가 바꾼 점</strong> {notes}
    </p>
  );
}

/** 뮤즈 지우기·취소 확인 문구(상세·목록이 같은 말을 쓴다, docs/tasks/clips-ux-audit.md 5절). */
export const MUSE_DELETE_LABEL = "뮤즈 영상 지우기";
export const MUSE_DELETE_WHAT = "뮤즈 영상과 요청 메모가 지워져요.";

/** 뮤즈 영상 지우기 확인 문구: 어느 요청(받은·보낸 시각)의 무엇이 지워지는지, 진행 중이면 먼저 취소된다는 것, 따로 진행 중인 새 요청은 그대로라는 것. */
export function museDeleteWhat(request: MuseRequest, newer?: MuseRequest | null): string {
  const count = request.results.length;
  const which =
    request.status === "done"
      ? `${museTime(museReceivedAt(request))}에 받은`
      : `${museTime(museSince(request) ?? request.created_at)}에 보낸`;
  const parts = [`${which} 뮤즈 요청${count ? `과 영상 ${count}개` : ""}, 요청 메모가 지워져요.`];
  if (museOpen(request)) parts.push(`이 요청은 ${MUSE_STATUS_LABEL[request.status]} 상태라 먼저 취소돼요.`);
  if (newer && newer.id !== request.id && museOpen(newer))
    parts.push(`${museTime(museSince(newer))}에 새로 맡긴 요청(${MUSE_STATUS_LABEL[newer.status]})은 그대로예요.`);
  return parts.join(" ");
}

/**
 * 지우기 확인 창의 key: 지울 요청·받은 시각·영상 수·상태와 따로 진행 중인 새 요청이 바뀌면 key가 바뀌어 열린 확인 창이 닫힌다.
 * 창이 열린 동안 다시 읽기로 새 결과가 와도, 사용자가 본 문구와 다른 것을 지우지 않게 한다(PR #32 검토 1번).
 */
export function museDeleteKey(request: MuseRequest, newer?: MuseRequest | null): string {
  const other = newer && newer.id !== request.id ? `${newer.id}:${newer.status}` : "";
  return [request.id, request.status, museReceivedAt(request) ?? "", request.results.map((r) => r.id).join(","), other].join("|");
}

/** 만드는 중인 요청을 다시 보낼 때 확인 문구(뮤즈가 만들던 것은 받지 않는다). */
export const MUSE_RESEND_TAKEN_WHAT =
  "뮤즈가 만들고 있는 요청을 처음부터 다시 보내요. 지금 만들던 영상은 받지 않아요(이미 받은 영상은 그대로). 다시 보낼까요?";
export const MUSE_CANCEL_LABEL = "뮤즈 요청 취소";
export const MUSE_CANCEL_WHAT = "뮤즈 요청을 취소할까요? 뮤즈가 사진·영상을 더 받아 가지 못해요. 다시 맡기면 새 요청으로 가요.";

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

  const now = useNow();

  const load = useCallback(async () => {
    try {
      setRequests((await museApi.list()).requests);
    } catch {
      setRequests([]); // 뮤즈를 쓰지 않거나 서버가 아직 모르면 묶음을 숨긴다
    }
  }, []);

  // 클립 없는 요청 중 열린 것(대기·만드는 중)이 있는 동안만 30초마다 다시 읽는다. 다 끝나면 멈추고, 지우기·취소를 하면(busy) 다시 켜진다
  usePolling(
    async (live) => {
      let data: { requests: MuseRequest[] };
      try {
        data = await museApi.list();
      } catch (e) {
        if (live()) setRequests((current) => current ?? []); // 뮤즈를 쓰지 않거나 서버가 아직 모르면 묶음을 숨긴다
        throw e;
      }
      if (!live()) return false;
      setRequests(data.requests);
      // 클립 없는 요청이 없으면 멈춘다(검토 3번: 모든 사용자가 60초마다 끝없이 읽지 않게). 열린 요청이 있는 동안만 계속 읽는다.
      return data.requests.some((item) => item.clip_id === null && museOpen(item));
    },
    MUSE_OPEN_POLL_MS,
    { enabled: busy === null, key: "muse-requests" },
  );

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
            <MuseStatusBadge request={item} /> {statusLine(item, now)}
          </div>
          <MuseStaleNotice request={item} now={now} />
          {item.note && <div className="small">메모: {item.note}</div>}
          {item.notes && <MuseNotes notes={item.notes} />}
          {item.clip_id && (
            <div className="small">
              <Link href={`/clips/${item.clip_id}#video`}>맡긴 클립 보기</Link>
            </div>
          )}
          <MuseResultVideos request={item} compact />
          <div className="actions">
            {item.status === "done" && (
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
            {item.status === "taken" && (
              <ConfirmButton
                tone="cancel"
                label="다시 보내기"
                what={MUSE_RESEND_TAKEN_WHAT}
                disabled={busy !== null}
                onConfirm={() =>
                  act(item.id, () => museApi.resend(item.id), "다시 보냈어요. 뮤즈가 다음에 읽을 때 또 가져가요.")
                }
              />
            )}
            {(item.status === "waiting" || item.status === "taken") && (
              <ConfirmButton
                tone="cancel"
                label={MUSE_CANCEL_LABEL}
                what={MUSE_CANCEL_WHAT}
                disabled={busy !== null}
                onConfirm={() => act(item.id, () => museApi.cancel(item.id), "취소했어요. 사진·영상 주소도 막혔어요.")}
              />
            )}
            <ConfirmButton
              key={museDeleteKey(item)}
              label={MUSE_DELETE_LABEL}
              what={museDeleteWhat(item)}
              disabled={busy !== null}
              onConfirm={() => act(item.id, () => museApi.remove(item.id), "지웠어요. 받은 영상도 같이 지워졌어요.")}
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


/**
 * [뮤즈에게 목소리 입히기](12-15 #51): 완성된 써봄 영상에 뮤즈가 목소리만 입혀 같은 길이 MP4로 돌려준다.
 * 목소리는 8개 중 고르고 지난번 고른 목소리가 기본이다. 녹음한 목소리가 들어 있으면 막고 까닭을 보여 준다.
 * 결과는 "써봄 영상 / 목소리 입힌 영상"을 나란히 보여 주고, 뮤즈가 알려 준 notes(넘친 장면 등)도 보여 준다.
 */
export function MuseVoiceCard({
  clip,
  now,
  busy,
  blockedNote,
  onClip,
  onError,
}: {
  clip: ClipWithVoice;
  now: number;
  busy: boolean;
  /** 저장하지 않은 고침이 있으면 그 까닭(있으면 버튼을 막는다). */
  blockedNote?: string;
  onClip: (next: ClipWithVoice) => void;
  onError: (message: string) => void;
}) {
  const request = clip.muse_voice ?? null;
  const shown = clip.muse_voice_result ?? (request?.results.length ? request : null);
  const result = shown?.results.find((r) => r.variant === "with_voice") ?? null;
  const working = museOpen(request);
  const last = clip.muse_voice_last || MUSE_VOICE_DEFAULT;
  const [voice, setVoice] = useState<string>(last);
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  // 지난번 고른 목소리가 서버에서 바뀌어 오면(다른 기기에서 맡긴 경우) 아직 안 만졌을 때만 따라간다
  const [touched, setTouched] = useState(false);
  useEffect(() => {
    if (!touched) setVoice(last);
  }, [last, touched]);

  const hasVideo = Boolean(clip.video_url) && !clip.video_stale;
  const blocked = clip.muse_voice_blocked || "";
  if (!clip.can_edit) return null;
  if (!hasVideo && !shown && !request) return null;

  const send = async () => {
    setSending(true);
    try {
      onClip(await museApi.entrustVoice(clip.id, clip.updated_at, voice, note.trim()));
      setNote("");
      setTouched(false);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setSending(false);
    }
  };
  const cancel = async () => {
    if (!request) return;
    try {
      await museApi.cancel(request.id);
      onClip(await clipApi.get(clip.id));
    } catch (e) {
      onError((e as Error).message);
    }
  };
  const remove = async (id: number) => {
    try {
      await museApi.remove(id);
      onClip(await clipApi.get(clip.id));
    } catch (e) {
      onError((e as Error).message);
    }
  };

  const disabled = busy || sending || Boolean(blocked) || Boolean(blockedNote) || !hasVideo || request?.status === "taken";
  return (
    <section className="card" aria-labelledby="muse-voice-heading">
      <h2 id="muse-voice-heading">뮤즈 목소리</h2>
      <p className="card-sub">
        써봄 영상의 그림·자막·음악·길이는 그대로 두고 뮤즈가 목소리만 입혀 돌려줘요. 음악은 목소리가 나올 때 줄여요. {MUSE_VOICE_HINT}
      </p>
      {blocked && (
        <p className="notice warn" role="note">
          {blocked}
        </p>
      )}
      {!blocked && blockedNote && <p className="hint">{blockedNote}</p>}
      {request && (
        <p className="hint" style={{ margin: "0 0 8px" }}>
          <MuseStatusBadge request={request} /> {museVoiceLabel(request.voice)} · {statusLine(request, now)}
        </p>
      )}
      <MuseStaleNotice request={request} now={now} />
      {hasVideo && !blocked && (
        <>
          <label htmlFor="muse-voice-pick">목소리 고르기</label>
          <select
            id="muse-voice-pick"
            value={voice}
            disabled={disabled || working}
            onChange={(e) => {
              setVoice(e.target.value);
              setTouched(true);
            }}
          >
            {MUSE_VOICES.map((v) => (
              <option key={v.key} value={v.key}>
                {v.label}
                {v.key === last ? " (지난번)" : ""}
              </option>
            ))}
          </select>
          {!working && (
            <>
              <label htmlFor="muse-voice-note">
                뮤즈에게 남길 메모 <span className="hint">선택, {MUSE_NOTE_MAX}자까지</span>
              </label>
              <textarea id="muse-voice-note" rows={2} maxLength={MUSE_NOTE_MAX} value={note} disabled={disabled} onChange={(e) => setNote(e.target.value)} />
            </>
          )}
        </>
      )}
      <div className="actions">
        {hasVideo && !blocked && (
          working && request?.status === "waiting" ? (
            <ConfirmButton
              tone="cancel"
              label="목소리를 바꿔 다시 맡기기"
              what={`${museTime(museSince(request))}에 맡긴 대기 중 요청을 취소하고 ${museVoiceLabel(voice)} 목소리로 새로 맡겨요.`}
              disabled={disabled}
              onConfirm={send}
              onError={onError}
            />
          ) : (
            <button type="button" className="btn primary grow" disabled={disabled} onClick={send}>
              {result ? "목소리 다시 입히기" : "뮤즈에게 목소리 입히기"}
            </button>
          )
        )}
        {working && <ConfirmButton tone="cancel" label={MUSE_CANCEL_LABEL} what={MUSE_CANCEL_WHAT} disabled={busy || sending} onConfirm={cancel} onError={onError} />}
      </div>
      {result && shown && (
        <div>
          <p className="hint" style={{ margin: "12px 0 0" }}>
            <MuseStatusBadge request={shown} /> {museVoiceLabel(shown.voice)} · {statusLine(shown, now)}
          </p>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 12, marginTop: 8 }}>
            <figure style={{ margin: 0 }}>
              <figcaption className="muted small" style={{ marginBottom: 6 }}>
                써봄 영상 · {secondsLabel(clip.video_seconds)}
              </figcaption>
              {clip.video_url ? (
                <video src={clip.video_url} controls playsInline preload="metadata" className={css.museVideo} style={{ aspectRatio: "9 / 16" }} />
              ) : (
                <p className="hint">써봄 영상을 지웠어요.</p>
              )}
            </figure>
            <figure style={{ margin: 0 }}>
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
            </figure>
          </div>
          <div className="actions">
            <a className="btn small grow" href={museResultUrl(result, true)} download>
              목소리 입힌 영상 내려받기
            </a>
            <ConfirmButton
              label="목소리 영상 지우기"
              what={museDeleteWhat(shown, request)}
              key={museDeleteKey(shown, request)}
              disabled={busy || sending}
              onConfirm={() => remove(shown.id)}
              onError={onError}
            />
          </div>
          {shown.notes && <MuseNotes notes={shown.notes} />}
        </div>
      )}
    </section>
  );
}

const MUSE_VOICE_HINT = "뮤즈는 10분 안쪽에 가져가고, 다 만들면 여기 보여요.";
