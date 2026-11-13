"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { WorkerNotice } from "@/components/WorkerNotice";
import { api, isWorking, STATUS_LABEL, type Post, type WorkerStatus } from "@/lib/api";
import { startPolling } from "@/lib/poll";

const REFRESH_MS = 4000;

export default function Home() {
  const [posts, setPosts] = useState<Post[] | null>(null);
  const [error, setError] = useState("");
  const [worker, setWorker] = useState<WorkerStatus | null>(null);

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

  return (
    <main>
      <h1>내 글</h1>
      <WorkerNotice worker={worker} />
      {error && (
        <p className="notice error">
          {error} 다시 연결하는 중…
        </p>
      )}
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
