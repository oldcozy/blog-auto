"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { CodexLoginNotice, useCodexLost } from "@/components/CodexLoginNotice";
import {
  api,
  canCollect,
  collectionApi,
  isNotFound,
  MAX_COLLECTION_ITEMS,
  STATUS_LABEL,
  type PostListItem,
} from "@/lib/api";

import css from "./new.module.css";

/** 카드뉴스로 고를 수 없는 이유. 고를 수 있으면 "". */
function pickBlocker(post: PostListItem): string {
  if (post.photos.length === 0) return "사진이 없어요";
  if (!post.store_name.trim() && !post.place.trim()) return "가게 이름이 없어요";
  return "";
}

/** 새 카드뉴스: 가게 글을 고르고(누른 순서 = 카드 순서) 주제를 적어 만든다. */
export default function NewCollectionPage() {
  const router = useRouter();
  const [posts, setPosts] = useState<PostListItem[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [picked, setPicked] = useState<number[]>([]);
  const [topic, setTopic] = useState("");
  const codexLost = useCodexLost();
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    api
      .listPosts()
      .then((data) => {
        if (!cancelled) setPosts(data);
      })
      .catch((e: Error) => {
        if (!cancelled) setLoadError(e.message);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  function togglePick(id: number) {
    setError("");
    setPicked((current) =>
      current.includes(id)
        ? current.filter((value) => value !== id)
        : current.length < MAX_COLLECTION_ITEMS
          ? [...current, id]
          : current,
    );
  }

  async function create() {
    if (!topic.trim()) {
      setError("주제를 적어 주세요. 표지와 캡션에 쓰여요.");
      document.getElementById("collection-topic")?.focus();
      return;
    }
    setCreating(true);
    setError("");
    try {
      const created = await collectionApi.create(topic.trim(), picked);
      router.push(`/collections/${created.id}`);
    } catch (e) {
      setError(isNotFound(e) ? "서버가 아직 카드뉴스 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 해 주세요." : (e as Error).message);
      setCreating(false);
    }
  }

  const collectable = (posts ?? []).filter(canCollect);
  // 고를 수 있는 글을 먼저, 못 고르는 글은 아래에 흐리게
  const pickList = [...collectable, ...(posts ?? []).filter((post) => !canCollect(post))];
  const full = picked.length >= MAX_COLLECTION_ITEMS;

  return (
    <main>
      <Link href="/collections" className="back">
        카드뉴스
      </Link>
      <div className="page-head" style={{ paddingTop: 4 }}>
        <h1>새 카드뉴스</h1>
        <p className="page-lead">
          인스타 카드뉴스로 묶을 가게 글을 골라요. 누른 순서가 카드 순서가 되고, 순서는 나중에 바꿀 수 있어요.
        </p>
      </div>

      <CodexLoginNotice login={codexLost} />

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

      {loadError && <p className="notice error">{loadError} 화면을 새로 열어 주세요.</p>}
      {posts === null && !loadError && <p className="muted">불러오는 중…</p>}
      {posts && collectable.length === 0 && (
        <p className="notice warn">
          고를 수 있는 글이 없어요. 사진이 있고 가게 이름(또는 장소)을 적은 글만 카드뉴스에 넣을 수 있어요.{" "}
          <Link href="/new">새 글 쓰기</Link>
        </p>
      )}

      {posts && pickList.length > 0 && (
        <ul className={`post-list ${css.pickList}`} aria-label="카드뉴스에 넣을 글">
          {pickList.map((post) => {
            const blocker = pickBlocker(post);
            const order = picked.indexOf(post.id);
            const disabled = Boolean(blocker) || creating || (full && order < 0);
            return (
              <li key={post.id}>
                <button
                  type="button"
                  className={`post-row ${css.pickRow}`}
                  aria-pressed={order >= 0}
                  disabled={disabled}
                  onClick={() => togglePick(post.id)}
                >
                  <span className={css.order} aria-hidden="true">
                    {order >= 0 ? order + 1 : ""}
                  </span>
                  <span className="info">
                    <span className="title">{post.store_name || post.place || post.title || `글 #${post.id}`}</span>
                    <span className="excerpt">{post.title && post.title !== post.store_name ? post.title : post.store_address}</span>
                    <span className="meta">
                      {blocker ? (
                        <span className={css.blocker}>{blocker}</span>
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

      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      <div className="dock">
        <Link href="/collections" className="btn" aria-disabled={creating || undefined}>
          그만두기
        </Link>
        <button type="button" className="btn primary" disabled={creating || picked.length === 0} onClick={create}>
          {creating ? "만드는 중…" : picked.length ? `${picked.length}곳으로 카드뉴스 만들기` : "글을 골라 주세요"}
        </button>
      </div>
    </main>
  );
}
