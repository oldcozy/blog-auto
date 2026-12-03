"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { clipApi, isNotFound, STATUS_LABEL, type ClipCandidate, type ClipStyle } from "@/lib/api";

import css from "../clips.module.css";
import { StylePicker } from "../StylePicker";

/** 새 클립: 사진이 있는 내 글 하나와 영상 스타일을 고르고 대본 만들기를 누른다. */
export default function NewClipPage() {
  const router = useRouter();
  const [posts, setPosts] = useState<ClipCandidate[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [picked, setPicked] = useState<number | null>(null);
  const [style, setStyle] = useState<ClipStyle>("shorts");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    clipApi
      .candidates()
      .then((data) => {
        if (!cancelled) setPosts(data);
      })
      .catch((e: Error) => {
        if (!cancelled) setLoadError(isNotFound(e) ? "서버가 아직 클립 기능을 지원하지 않아요." : e.message);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function create(makeScript: boolean) {
    if (picked === null) return;
    setCreating(true);
    setError("");
    try {
      const clip = await clipApi.create(picked, makeScript, style);
      router.push(`/clips/${clip.id}`);
    } catch (e) {
      setError((e as Error).message);
      setCreating(false);
    }
  }

  return (
    <main>
      <Link href="/clips" className="back">
        클립
      </Link>
      <div className="page-head" style={{ paddingTop: 4 }}>
        <h1>새 클립</h1>
        <p className="page-lead">
          영상으로 만들 내 글을 하나 골라요. 글에 있는 사진만 쓰고, AI(Claude)가 장면별 자막과 올릴 때 쓸 설명글을 써 줘요.
        </p>
      </div>

      {loadError && <p className="notice error">{loadError}</p>}
      {posts === null && !loadError && <p className="muted">불러오는 중…</p>}
      {posts?.length === 0 && (
        <p className="notice warn">
          고를 수 있는 글이 없어요. 사진이 있는 내 글(초안·승인·올림 완료)만 클립으로 만들 수 있어요. <Link href="/new">새 글 쓰기</Link>
        </p>
      )}

      {posts && posts.length > 0 && (
        <ul className="post-list" aria-label="클립으로 만들 글">
          {posts.map((post) => (
            <li key={post.id}>
              <button
                type="button"
                className={`post-row ${css.pickRow}`}
                aria-pressed={picked === post.id}
                disabled={creating}
                onClick={() => setPicked(post.id)}
              >
                <span className="info">
                  <span className="title">{post.name || post.title || `글 #${post.id}`}</span>
                  <span className="excerpt">{post.title && post.title !== post.name ? post.title : post.area}</span>
                  <span className="meta">
                    <span className={`badge ${post.status}`}>{STATUS_LABEL[post.status]}</span>
                    <span>사진 {post.photo_count}장</span>
                    {post.clip_count > 0 && <span>클립 {post.clip_count}개 있음</span>}
                  </span>
                </span>
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img className={css.thumb} src={post.thumb_url} alt="" loading="lazy" />
              </button>
            </li>
          ))}
        </ul>
      )}

      {posts && posts.length > 0 && (
        <section aria-labelledby="style-heading" style={{ marginTop: 20 }}>
          <h2 id="style-heading">영상 스타일</h2>
          <p className="card-sub">AI가 고른 스타일에 맞춰 자막 길이·장면 수·말투를 바꿔 대본을 써요. 나중에 클립 화면에서 바꿀 수 있어요.</p>
          <StylePicker value={style} onChange={setStyle} disabled={creating} />
        </section>
      )}

      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      <div className="dock">
        <button type="button" className="btn" disabled={creating || picked === null} onClick={() => create(false)}>
          대본 없이 만들기
        </button>
        <button type="button" className="btn primary" disabled={creating || picked === null} onClick={() => create(true)}>
          {creating ? "만드는 중…" : picked === null ? "글을 골라 주세요" : "대본 만들기"}
        </button>
      </div>
    </main>
  );
}
