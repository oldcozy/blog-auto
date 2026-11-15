"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { bodyForPaste } from "@/components/BodyPreview";
import { WorkerNotice } from "@/components/WorkerNotice";
import {
  api,
  canCollect,
  collectionApi,
  isNotFound,
  isWorking,
  MAX_COLLECTION_ITEMS,
  STATUS_LABEL,
  type Post,
  type PostStatus,
  type WorkerStatus,
} from "@/lib/api";
import { startPolling } from "@/lib/poll";
import { readJson, writeJson } from "@/lib/storage";

const REFRESH_MS = 4000;
const TAB_KEY = "blog-auto:list-tab";

type TabId = "all" | "todo" | "working" | "failed" | "published";

const TABS: { id: TabId; label: string; statuses: PostStatus[] | null; empty: string }[] = [
  { id: "all", label: "전체", statuses: null, empty: "" },
  { id: "todo", label: "할 일", statuses: ["draft", "approved"], empty: "확인하거나 올릴 글이 없어요." },
  { id: "working", label: "쓰는 중", statuses: ["queued", "generating"], empty: "AI가 쓰고 있는 글이 없어요." },
  { id: "failed", label: "실패", statuses: ["failed"], empty: "실패한 글이 없어요." },
  { id: "published", label: "올림 완료", statuses: ["published"], empty: "아직 네이버에 올린 글이 없어요." },
];

/** 목록에서 제목 아래 두 줄에 보일 글. 상태에 따라 본문 앞부분, 진행 상황, 오류를 보여준다. */
function excerpt(post: Post): string {
  if (post.status === "failed") return post.error || "초안을 만들지 못했어요.";
  if (post.status === "queued") return post.error ? `잠시 멈춤: ${post.error}` : "차례를 기다리고 있어요.";
  if (post.status === "generating") {
    return post.revision_instruction ? `수정 요청 반영 중: ${post.revision_instruction}` : "AI가 초안을 쓰고 있어요.";
  }
  return bodyForPaste(post.body, post)
    .replace(/\(사진 \d+\)|\(지도:[^)]*\)|―+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 140);
}

const dateLabel = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

/** 모음으로 고를 수 없는 이유. 고를 수 있으면 "". */
function pickBlocker(post: Post): string {
  if (post.photos.length === 0) return "사진이 없어요";
  if (!post.store_name.trim() && !post.place.trim()) return "가게 이름이 없어요";
  return "";
}

export default function Home() {
  const router = useRouter();
  const [posts, setPosts] = useState<Post[] | null>(null);
  const [error, setError] = useState("");
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [tab, setTab] = useState<TabId>("all");

  // 모음 만들기(글 여러 개 고르기)
  const [picking, setPicking] = useState(false);
  const [picked, setPicked] = useState<number[]>([]);
  const [topic, setTopic] = useState("");
  const [creating, setCreating] = useState(false);
  const [pickError, setPickError] = useState("");

  useEffect(() => {
    const saved = readJson<TabId>(TAB_KEY);
    if (saved && TABS.some((t) => t.id === saved)) setTab(saved);
    // 카드뉴스 화면에서 "카드뉴스 만들기"로 넘어오면 바로 고르기 모드로 연다
    if (new URLSearchParams(window.location.search).get("pick") === "1") setPicking(true);
  }, []);

  useEffect(() => {
    let cancelled = false;
    // 작성 중인 글이 있으면 끝날 때까지 주기적으로 새로 읽는다. 못 읽어도 간격을 늘려 계속 시도한다
    const stop = startPolling(async () => {
      const [data, workerStatus] = await Promise.all([
        api.listPosts().catch((e: Error) => {
          if (!cancelled) setError(e.message);
          throw e;
        }),
        api.workerStatus(),
      ]);
      if (cancelled) return false;
      setPosts(data);
      setWorker(workerStatus);
      setError("");
      return data.some((post) => isWorking(post.status));
    }, REFRESH_MS);

    return () => {
      cancelled = true;
      stop();
    };
  }, []);

  function choose(id: TabId) {
    setTab(id);
    writeJson(TAB_KEY, id);
  }

  function startPicking() {
    setPicking(true);
    setPickError("");
    window.scrollTo({ top: 0 });
  }

  function stopPicking() {
    setPicking(false);
    setPicked([]);
    setTopic("");
    setPickError("");
    if (window.location.search) window.history.replaceState(null, "", "/");
  }

  function togglePick(id: number) {
    setPickError("");
    setPicked((current) =>
      current.includes(id)
        ? current.filter((value) => value !== id)
        : current.length < MAX_COLLECTION_ITEMS
          ? [...current, id]
          : current,
    );
  }

  async function createCollection() {
    if (!topic.trim()) {
      setPickError("주제를 적어 주세요. 표지와 캡션에 쓰여요.");
      document.getElementById("collection-topic")?.focus();
      return;
    }
    setCreating(true);
    setPickError("");
    try {
      const created = await collectionApi.create(topic.trim(), picked);
      router.push(`/collections/${created.id}`);
    } catch (e) {
      setPickError(isNotFound(e) ? "서버가 아직 카드뉴스 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 해 주세요." : (e as Error).message);
      setCreating(false);
    }
  }

  const current = TABS.find((t) => t.id === tab) ?? TABS[0];
  const count = (statuses: PostStatus[] | null) =>
    statuses ? (posts ?? []).filter((post) => statuses.includes(post.status)).length : (posts ?? []).length;
  const shown = (posts ?? []).filter((post) => !current.statuses || current.statuses.includes(post.status));
  const collectable = (posts ?? []).filter(canCollect);
  // 고르기 모드: 고를 수 있는 글을 먼저, 못 고르는 글은 아래에 흐리게
  const pickList = [...collectable, ...(posts ?? []).filter((post) => !canCollect(post))];
  const full = picked.length >= MAX_COLLECTION_ITEMS;

  if (picking) {
    return (
      <main>
        <div className="page-head">
          <h1>카드뉴스 만들기</h1>
          <p className="page-lead">
            인스타에 올릴 카드뉴스로 묶을 가게 글을 골라요. 누른 순서가 카드 순서가 되고, 순서는 나중에 바꿀 수 있어요.
          </p>
        </div>

        <section className="card" aria-labelledby="topic-label">
          <label id="topic-label" htmlFor="collection-topic" style={{ marginTop: 0 }}>
            주제
            <span className="hint">표지 큰 글씨와 캡션의 바탕이 돼요. 동네와 종류를 넣으면 좋아요.</span>
          </label>
          <input
            id="collection-topic"
            type="text"
            maxLength={100}
            value={topic}
            disabled={creating}
            placeholder="예: 구미 송정동 디저트 3곳"
            onChange={(e) => setTopic(e.target.value)}
          />
          <p className="muted small" aria-live="polite" style={{ margin: "10px 0 0" }}>
            {picked.length}/{MAX_COLLECTION_ITEMS}곳 골랐어요
            {full ? " · 최대로 골랐어요" : ""}
          </p>
        </section>

        {error && <p className="notice error">{error} 다시 연결하는 중…</p>}
        {posts === null && !error && <p className="muted">불러오는 중…</p>}
        {posts && collectable.length === 0 && (
          <p className="notice warn">
            고를 수 있는 글이 없어요. 사진이 있고 가게 이름(또는 장소)을 적은 글만 카드뉴스에 넣을 수 있어요.
          </p>
        )}

        {posts && pickList.length > 0 && (
          <ul className="post-list pick-list" aria-label="카드뉴스에 넣을 글">
            {pickList.map((post) => {
              const blocker = pickBlocker(post);
              const order = picked.indexOf(post.id);
              const disabled = Boolean(blocker) || creating || (full && order < 0);
              return (
                <li key={post.id}>
                  <button
                    type="button"
                    className="post-row pick-row"
                    aria-pressed={order >= 0}
                    disabled={disabled}
                    onClick={() => togglePick(post.id)}
                  >
                    <span className="pick-order" aria-hidden="true">
                      {order >= 0 ? order + 1 : ""}
                    </span>
                    <span className="info">
                      <span className="title">{post.store_name || post.place || post.title || `글 #${post.id}`}</span>
                      <span className="excerpt">{post.title && post.title !== post.store_name ? post.title : post.store_address}</span>
                      <span className="meta">
                        {blocker ? (
                          <span className="pick-blocker">{blocker}</span>
                        ) : (
                          <>
                            <span className={`badge ${post.status}`}>{STATUS_LABEL[post.status]}</span>
                            <span>사진 {post.photos.length}장</span>
                          </>
                        )}
                        {order >= 0 && <span className="sr-only">{order + 1}번째로 고름</span>}
                      </span>
                    </span>
                    {post.photos[0] && (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={post.photos[0].url} alt="" loading="lazy" />
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        )}

        {pickError && (
          <p className="notice error" role="alert">
            {pickError}
          </p>
        )}

        <div className="dock">
          <button type="button" className="btn" disabled={creating} onClick={stopPicking}>
            그만두기
          </button>
          <button type="button" className="btn primary" disabled={creating || picked.length === 0} onClick={createCollection}>
            {creating ? "만드는 중…" : picked.length ? `${picked.length}곳으로 카드뉴스 만들기` : "글을 골라 주세요"}
          </button>
        </div>
      </main>
    );
  }

  return (
    <main>
      <div className="page-head page-head-row">
        <h1>내 글</h1>
        {collectable.length > 0 && (
          <button type="button" className="btn soft small" onClick={startPicking}>
            카드뉴스 만들기
          </button>
        )}
      </div>
      <WorkerNotice worker={worker} />
      {error && <p className="notice error">{error} 다시 연결하는 중…</p>}
      {!error && posts === null && <p className="muted">불러오는 중…</p>}

      {posts?.length === 0 && (
        <div className="card empty">
          <p>
            아직 글이 없어요.
            <br />
            사진 몇 장과 짧은 메모를 올리면 AI가 초안을 써 줘요.
          </p>
          <Link href="/new" className="btn primary">
            첫 글 만들기
          </Link>
        </div>
      )}

      {posts && posts.length > 0 && (
        <>
          <div className="tabs" role="tablist" aria-label="상태별 보기">
            {TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                className="tab"
                aria-selected={tab === t.id}
                onClick={() => choose(t.id)}
              >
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
              {shown.map((post) => (
                <li key={post.id}>
                  <Link href={`/posts/${post.id}`} className="post-row">
                    <div className="info">
                      <div className="title">{post.title || post.place || `글 #${post.id}`}</div>
                      <div className="excerpt">{excerpt(post)}</div>
                      <div className="meta">
                        <span className={`badge ${post.status}`}>{STATUS_LABEL[post.status]}</span>
                        <span>{dateLabel(post.created_at)}</span>
                        <span>사진 {post.photos.length}장</span>
                      </div>
                    </div>
                    {post.photos[0] && (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={post.photos[0].url} alt="" loading="lazy" />
                    )}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </main>
  );
}
