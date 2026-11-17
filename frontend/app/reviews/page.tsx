"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { NewLink } from "@/components/NewLink";
import { SettingsLink } from "@/components/SettingsLink";
import { WorkerNotice } from "@/components/WorkerNotice";
import {
  api,
  isNotFound,
  isReviewWorking,
  isSyncActive,
  REVIEW_BADGE,
  REVIEW_PLATFORM_LABEL,
  REVIEW_STATUS_LABEL,
  reviewApi,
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

type TabId = "todo" | "writing" | "check" | "posting" | "posted" | "failed";

const TABS: { id: TabId; label: string; statuses: ReviewStatus[]; empty: string }[] = [
  { id: "todo", label: "작성할 상품", statuses: ["todo"], empty: "작성할 상품이 없어요. [쿠팡에서 가져오기]로 리뷰 쓸 수 있는 상품을 불러와요." },
  { id: "writing", label: "작성 중", statuses: ["draft", "polishing"], empty: "작성 중인 후기가 없어요." },
  { id: "check", label: "확인 대기", statuses: ["polished"], empty: "첨삭이 끝나 확인을 기다리는 후기가 없어요." },
  { id: "posting", label: "등록 대기·중", statuses: ["approved", "posting"], empty: "등록을 기다리는 후기가 없어요." },
  { id: "posted", label: "등록 완료", statuses: ["posted"], empty: "아직 등록한 후기가 없어요." },
  { id: "failed", label: "실패", statuses: ["failed", "needs_review"], empty: "실패하거나 확인이 필요한 후기가 없어요." },
];

const dateLabel = (iso: string) => new Date(iso).toLocaleDateString("ko-KR", { month: "long", day: "numeric" });

function excerpt(review: Review): string {
  switch (review.status) {
    case "todo":
      return review.option_text || "초안과 사진을 넣고 첨삭을 받아요.";
    case "polishing":
      return review.error ? `잠시 멈춤: ${review.error}` : "AI가 문장을 다듬고 있어요.";
    case "failed":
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
  if (sync?.status === "queued") return { text: "가져오기를 기다리는 중이에요. PC 연결기가 곧 시작해요.", tone: "" };
  if (sync?.status === "running") return { text: "쿠팡 리뷰관리에서 리뷰 쓸 수 있는 상품을 읽는 중이에요.", tone: "" };
  if (sync?.status === "failed") return { text: `가져오지 못했어요. ${sync.message}`.trim(), tone: "error" };
  if (sync?.status === "cancelled") return { text: "가져오기를 취소했어요.", tone: "" };
  if (sync?.status === "done") {
    const skipped = Math.max(0, sync.found - sync.added);
    return { text: `새 상품 ${sync.added}개 가져옴 · 이미 있음 ${skipped}개${sync.message ? ` · ${sync.message}` : ""}`, tone: "ok" };
  }
  return { text: "", tone: "" };
}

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
  const count = (statuses: ReviewStatus[]) => (reviews ?? []).filter((r) => statuses.includes(r.status)).length;
  const shown = (reviews ?? []).filter((r) => current.statuses.includes(r.status));
  const syncActive = isSyncActive(sync?.sync);
  const syncStatus = sync ? syncText(sync) : { text: "", tone: "" as const };
  const noProfile = sync?.has_aside_profile === false;
  const offline = sync?.connected === false;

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
          쇼핑몰 상품 후기를 써요. 초안과 사진을 올리면 AI가 문장만 다듬고, 내가 확인한 뒤 [이대로 등록]을 누르면 PC의 Aside가 쇼핑몰에 올려요.
        </p>
      </div>

      {!unsupported && syncSupported && (
        <section className="card" aria-labelledby="sync-heading">
          <div className={styles.syncRow}>
            <p>
              <strong id="sync-heading">쿠팡에서 가져오기</strong>
              <br />
              <span className="muted small">
                마이쿠팡 리뷰관리에서 리뷰 쓸 수 있는 상품을 읽기만 해서, 새 상품만 &apos;작성할 상품&apos;에 넣어요.
              </span>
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
                <span className="count">{count(t.statuses)}</span>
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
                return (
                  <li key={review.id}>
                    <Link href={`/reviews/${review.id}`} className="post-row">
                      <div className="info">
                        <div className="title">{review.product_name || `후기 #${review.id}`}</div>
                        <div className="excerpt">{excerpt(review)}</div>
                        <div className="meta">
                          <span className={`badge ${REVIEW_BADGE[review.status]}`}>{REVIEW_STATUS_LABEL[review.status]}</span>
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
