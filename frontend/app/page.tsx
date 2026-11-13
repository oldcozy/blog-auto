"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { api, isWorking, STATUS_LABEL, type Post } from "@/lib/api";

const REFRESH_MS = 4000;

export default function Home() {
  const [posts, setPosts] = useState<Post[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let cancelled = false;

    const load = async () => {
      try {
        const data = await api.listPosts();
        if (cancelled) return;
        setPosts(data);
        setError("");
        // 작성 중인 글이 있으면 끝날 때까지 주기적으로 새로 읽는다
        if (data.some((post) => isWorking(post.status))) timer = setTimeout(load, REFRESH_MS);
      } catch (e) {
        if (!cancelled) setError((e as Error).message);
      }
    };
    load();

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, []);

  return (
    <main>
      <h1>내 글</h1>
      {error && <p className="notice error">{error}</p>}
      {!error && posts === null && <p className="muted">불러오는 중…</p>}
      {posts?.length === 0 && (
        <div className="card">
          <p>아직 글이 없습니다. 사진을 올려 첫 글을 만들어 보세요.</p>
          <div className="actions">
            <Link href="/new" className="btn primary">
              사진 올리기
            </Link>
          </div>
        </div>
      )}
      {posts?.map((post) => (
        <Link key={post.id} href={`/posts/${post.id}`} className="card post-row">
          {post.photos[0] && (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={post.photos[0].url} alt="" />
          )}
          <div className="info">
            <div className="title">{post.title || post.place || `글 #${post.id}`}</div>
            <div className="muted">
              사진 {post.photos.length}장 · {new Date(post.created_at).toLocaleString("ko-KR", { dateStyle: "medium", timeStyle: "short" })}
            </div>
          </div>
          <span className={`badge ${post.status}`}>{STATUS_LABEL[post.status]}</span>
        </Link>
      ))}
    </main>
  );
}
