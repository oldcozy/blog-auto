"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { NewLink } from "@/components/NewLink";
import { SettingsLink } from "@/components/SettingsLink";
import { WorkerNotice } from "@/components/WorkerNotice";
import {
  api,
  isNotFound,
  isReviewVanished,
  isReviewWorking,
  isSyncActive,
  REVIEW_BADGE,
  REVIEW_MISSING_NOTE,
  REVIEW_PLATFORM_LABEL,
  REVIEW_STATUS_LABEL,
  reviewApi,
  reviewDeadline,
  type Review,
  type ReviewStatus,
  type ReviewSyncState,
  type WorkerStatus,
} from "@/lib/api";
import { startPolling } from "@/lib/poll";
import { readJson, writeJson } from "@/lib/storage";

import styles from "./Reviews.module.css";

const REFRESH_MS = 4000;
const TAB_KEY = "blog-auto:reviews-tab";

type TabId = "todo" | "writing" | "check" | "posting" | "posted" | "failed" | "expired";

/** 상태로 고르되 쿠팡 목록에서 사라진 후기는 빼고 '기간 지남'에만 보인다. */
const inStatus = (...statuses: ReviewStatus[]) => (r: Review) => statuses.includes(r.status) && !isReviewVanished(r);

/** 탭. 쿠팡 목록에서 사라진 등록 전 후기는 기본 탭에서 숨기고 '기간 지남'에 모은다. */
const TABS: { id: TabId; label: string; match: (r: Review) => boolean; empty: string }[] = [
  { id: "todo", label: "작성할 상품", match: inStatus("todo"), empty: "작성할 상품이 없어요. [쿠팡에서 가져오기]로 리뷰 쓸 수 있는 상품을 불러와요." },
  { id: "writing", label: "작성 중", match: inStatus("draft", "polishing"), empty: "작성 중인 후기가 없어요." },
  { id: "check", label: "확인 대기", match: inStatus("polished"), empty: "첨삭이 끝나 확인을 기다리는 후기가 없어요." },
  { id: "posting", label: "등록 대기·중", match: inStatus("approved", "posting"), empty: "등록을 기다리는 후기가 없어요." },
  { id: "posted", label: "등록 완료", match: inStatus("posted"), empty: "아직 등록한 후기가 없어요." },
  {
    id: "failed",
    label: "실패",
    match: (r) => (r.status === "failed" && !isReviewVanished(r)) || r.status === "needs_review",
    empty: "실패하거나 확인이 필요한 후기가 없어요.",
  },
  {
    id: "expired",
    label: "기간 지남",
    match: isReviewVanished,
    empty: "기간이 지난 상품이 없어요. 쿠팡 목록에서 사라진 상품이 여기에 모여요(다시 나타나면 원래 자리로 돌아가요).",
  },
];

const dateLabel = (iso: string) => new Date(iso).toLocaleDateString("ko-KR", { month: "long", day: "numeric" });

function excerpt(review: Review): string {
  if (isReviewVanished(review)) return `${REVIEW_MISSING_NOTE} 필요 없으면 지워요.`;
  switch (review.status) {
    case "todo":
      return review.option_text || "초안과 사진을 넣고 첨삭을 받아요.";
    case "polishing":
      return review.error ? `잠시 멈춤: ${review.error}` : "AI가 문장을 다듬고 있어요.";
    case "failed":
      return review.error || review.post_detail || "확인이 필요해요.";
    case "needs_review":
      return review.error || review.post_detail || "확인이 필요해요.";
    case "approved":
      return "PC의 Aside가 차례대로 쇼핑몰에 등록해요.";
    default:
      return review.title || review.final_text || review.draft || "아직 초안이 없어요.";
  }
}

function syncText(state: ReviewSyncState): { text: string; tone: "" | "warn" | "error" | "ok" } {
  const sync = state.sync;
  if (sync?.trigger === "login_check") {
    if (sync.status === "queued" || sync.status === "running")
      return { text: "쿠팡 로그인을 확인하는 중이에요(리뷰관리 화면을 읽기만 해요).", tone: "" };
    return { text: sync.message || "", tone: sync.status === "done" ? "ok" : "error" };
  }
  if (sync?.status === "queued")
    return sync.trigger === "daily"
      ? { text: "하루 한 번 자동 가져오기를 기다리는 중이에요. PC 연결기가 곧 시작해요.", tone: "" }
      : { text: "가져오기를 기다리는 중이에요. PC 연결기가 곧 시작해요.", tone: "" };
  if (sync?.status === "running")
    return sync.message.includes("다른 구매자 리뷰 읽는 중")
      ? { text: `${sync.message}(상품 페이지 리뷰를 읽기만 해요)`, tone: "" }
      : { text: "쿠팡 리뷰관리에서 리뷰 쓸 수 있는 상품을 읽는 중이에요.", tone: "" };
  // 끝난 작업은 서버가 만든 요약(가져온 수·이미 있음·사라진 상품·실패 이유)을 그대로 보여 준다
  const auto = sync?.trigger === "daily" ? "자동 가져오기: " : "";
  if (sync?.status === "failed") return { text: auto + (sync.message || "가져오지 못했어요."), tone: "error" };
  if (sync?.status === "cancelled") return { text: auto + (sync.message || "가져오기를 취소했어요."), tone: "" };
  if (sync?.status === "done") return { text: auto + (sync.message || `새 상품 ${sync.added}개 가져옴`), tone: "ok" };
  return { text: "", tone: "" };
}

/** 마지막 가져오기 때와 다음 자동 가져오기 예정. 자동이 꺼졌거나 지원하지 않는 서버면 마지막 때만. */
function syncSchedule(state: ReviewSyncState): string {
  const parts: string[] = [];
  const last = state.sync?.finished_at;
  if (last && !isSyncActive(state.sync)) parts.push(`마지막 ${timeLabel(last)}${state.sync?.trigger === "daily" ? "(자동)" : ""}`);
  if (state.next_daily_at) {
    const due = new Date(state.next_daily_at);
    parts.push(due.getTime() <= Date.now() ? "자동 가져오기: PC 연결기가 켜지면 바로" : `다음 자동 ${timeLabel(state.next_daily_at)}`);
  } else if (state.auto_sync === false) {
    parts.push("자동 가져오기 꺼짐(후기 설정)");
  }
  return parts.join(" · ");
}

const timeLabel = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

export default function ReviewsPage() {
  const [reviews, setReviews] = useState<Review[] | null>(null);
  const [error, setError] = useState("");
  const [unsupported, setUnsupported] = useState(false);
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [tab, setTab] = useState<TabId>("writing");
  const [sync, setSync] = useState<ReviewSyncState | null>(null);
  const [syncSupported, setSyncSupported] = useState(true);
  const [syncBusy, setSyncBusy] = useState(false);
  const [syncError, setSyncError] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    const fromUrl = new URLSearchParams(window.location.search).get("tab");
    const saved = TABS.some((t) => t.id === fromUrl) ? (fromUrl as TabId) : readJson<TabId>(TAB_KEY);
    if (saved && TABS.some((t) => t.id === saved)) setTab(saved);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const stop = startPolling(async () => {
      let data: Review[];
      let syncState: ReviewSyncState | null = null;
      try {
        [data, syncState] = await Promise.all([reviewApi.list(), reviewApi.currentSync().catch(() => null)]);
      } catch (e) {
        if (cancelled) return false;
        if (isNotFound(e)) {
          setUnsupported(true);
          setReviews([]);
          return false;
        }
        setError((e as Error).message);
        throw e;
      }
      const polishing = data.some((r) => r.status === "polishing");
      const workerStatus = polishing ? await api.workerStatus() : null;
      if (cancelled) return false;
      setReviews(data);
      setWorker(workerStatus);
      setSync(syncState);
      setSyncSupported(syncState !== null);
      setError("");
      return data.some((r) => isReviewWorking(r.status) || r.status === "approved") || isSyncActive(syncState?.sync);
    }, REFRESH_MS);
    return () => {
      cancelled = true;
      stop();
    };
  }, [refreshKey]);

  const refresh = useCallback(() => setRefreshKey((k) => k + 1), []);

  function choose(id: TabId) {
    setTab(id);
    writeJson(TAB_KEY, id);
  }

  async function startSync() {
    setSyncBusy(true);
    setSyncError("");
    try {
      await reviewApi.startSync("coupang");
      choose("todo");
      refresh();
    } catch (e) {
      setSyncError((e as Error).message);
    } finally {
      setSyncBusy(false);
    }
  }

  async function cancelSync() {
    if (!sync?.sync) return;
    setSyncBusy(true);
    setSyncError("");
    try {
      await reviewApi.cancelSync(sync.sync.id);
      refresh();
    } catch (e) {
      setSyncError((e as Error).message);
    } finally {
      setSyncBusy(false);
    }
  }

  const current = TABS.find((t) => t.id === tab) ?? TABS[0];
  const count = (match: (r: Review) => boolean) => (reviews ?? []).filter(match).length;
  const shown = (reviews ?? []).filter(current.match);
  const syncActive = isSyncActive(sync?.sync);
  const syncStatus = sync ? syncText(sync) : { text: "", tone: "" as const };
  const schedule = sync ? syncSchedule(sync) : "";
  const noProfile = sync?.has_aside_profile === false;
  const offline = sync?.connected === false;
  const loginLost = sync?.coupang_login === "lost";
  const checking = sync?.sync?.trigger === "login_check" && syncActive;

  async function loginCheck() {
    setSyncBusy(true);
    setSyncError("");
    try {
      await reviewApi.loginCheck();
      refresh();
    } catch (e) {
      setSyncError((e as Error).message);
    } finally {
      setSyncBusy(false);
    }
  }

  return (
    <main>
      <div className="page-head">
        <div className="page-head-row">
          <h1>후기</h1>
          <div className="page-head-actions">
            <SettingsLink href="/reviews/settings" label="후기 설정" />
            <NewLink href="/reviews/new" label="새 후기" />
          </div>
        </div>
        <p className="page-lead">
          쇼핑몰 상품 후기를 써요. 초안과 사진을 올리면 AI가 문장만 다듬고, 내가 확인한 뒤 [이대로 등록]을 누르면 PC의 Aside가 쿠팡에 올려요. 무신사 후기는 복사해 직접 올려요.
        </p>
      </div>

      {!unsupported && syncSupported && loginLost && (
        <div className="notice error" role="alert">
          <p>
            <strong>쿠팡 로그인이 풀렸어요.</strong> 멈춘 작업: 쿠팡 리뷰 자동 가져오기·후기 등록(등록 대기 후기는 그대로 기다려요).
            <br />
            연결기가 켜진 PC의 Aside에서 내 프로필로 쿠팡에 다시 로그인한 뒤(&apos;로그인 상태 유지&apos; 체크) 아래 버튼을 눌러 주세요.
            확인되면 멈춘 등록과 오늘 가져오기를 이어 가요.
          </p>
          <div className="actions">
            <button type="button" className="btn small primary" disabled={syncBusy || checking || noProfile} onClick={loginCheck}>
              {checking ? "확인하는 중…" : "다시 로그인했어요"}
            </button>
          </div>
        </div>
      )}

      {!unsupported && syncSupported && (
        <section className="card" aria-labelledby="sync-heading">
          <div className={styles.syncRow}>
            <p>
              <strong id="sync-heading">쿠팡에서 가져오기</strong>
              <br />
              <span className="muted small">
                마이쿠팡 리뷰관리에서 리뷰 쓸 수 있는 상품을 읽기만 해서, 새 상품만 &apos;작성할 상품&apos;에 넣어요.
              </span>
              {schedule && (
                <>
                  <br />
                  <span className="muted small">{schedule}</span>
                </>
              )}
            </p>
            {syncActive ? (
              <button type="button" className="btn small" disabled={syncBusy} onClick={cancelSync}>
                가져오기 취소
              </button>
            ) : (
              <button type="button" className="btn small primary" disabled={syncBusy || noProfile} onClick={startSync}>
                {syncBusy ? "요청하는 중…" : "쿠팡에서 가져오기"}
              </button>
            )}
          </div>
          {syncStatus.text && (
            <p className={`notice ${syncStatus.tone}`} role="status">
              {syncStatus.text}
            </p>
          )}
          {noProfile && (
            <p className="notice warn">
              내 계정에 연결된 Aside 프로필이 없어 가져올 수 없어요. 관리자에게 프로필 연결을 부탁해 주세요.
            </p>
          )}
          {!noProfile && offline && (
            <p className="notice warn">PC 연결기가 꺼져 있어요. 연결기가 켜지면 가져오기를 시작해요.</p>
          )}
          {syncError && <p className="notice error">{syncError}</p>}
        </section>
      )}

      <WorkerNotice worker={worker} />
      {error && <p className="notice error">{error} 다시 연결하는 중…</p>}
      {!error && reviews === null && <p className="muted">불러오는 중…</p>}
      {unsupported && <p className="notice warn">서버가 아직 후기 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>}

      {reviews && !unsupported && (
        <>
          <div className="tabs" role="tablist" aria-label="상태별 보기">
            {TABS.map((t) => (
              <button key={t.id} type="button" role="tab" className="tab" aria-selected={tab === t.id} onClick={() => choose(t.id)}>
                {t.label}
                <span className="count">{count(t.match)}</span>
              </button>
            ))}
          </div>
          {shown.length === 0 ? (
            <div className="post-list">
              <p className="empty" style={{ margin: 0 }}>
                {current.empty}
              </p>
            </div>
          ) : (
            <ul className="post-list" role="tabpanel">
              {shown.map((review) => {
                const thumb = review.photos[0]?.url || review.image_url;
                const vanished = isReviewVanished(review);
                const deadline = review.status === "posted" || vanished ? null : reviewDeadline(review.answers?.deadline);
                return (
                  <li key={review.id}>
                    <Link href={`/reviews/${review.id}`} className="post-row">
                      <div className="info">
                        <div className="title">{review.product_name || `후기 #${review.id}`}</div>
                        <div className="excerpt">{excerpt(review)}</div>
                        <div className="meta">
                          <span className={`badge ${REVIEW_BADGE[review.status]}`}>
                            {vanished ? "기간 지남" : REVIEW_STATUS_LABEL[review.status]}
                          </span>
                          {deadline && (
                            <span className={deadline.urgent ? "warn-text" : undefined} title={`작성 기한 ${review.answers.deadline}`}>
                              {deadline.urgent ? <strong>기한 {deadline.text}</strong> : `기한 ${deadline.text}`}
                            </span>
                          )}
                          <span>{REVIEW_PLATFORM_LABEL[review.platform]}</span>
                          {review.rating && <span>{"★".repeat(review.rating)}</span>}
                          {review.status === "todo" && review.delivered_at ? (
                            <span>배송 {dateLabel(review.delivered_at)}</span>
                          ) : (
                            <span>{dateLabel(review.created_at)}</span>
                          )}
                          {review.status === "todo" && <span>후기 쓰기 →</span>}
                        </div>
                      </div>
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      {thumb && <img src={thumb} alt="" loading="lazy" referrerPolicy="no-referrer" />}
                    </Link>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}
    </main>
  );
}
