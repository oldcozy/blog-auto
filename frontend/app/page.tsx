"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { bodyForPaste } from "@/components/BodyPreview";
import { ScopeSwitch, useScope } from "@/components/ScopeSwitch";
import { WorkerNotice } from "@/components/WorkerNotice";
import {
  api,
  isWorking,
  STATUS_LABEL,
  type Post,
  type PostStatus,
  type WorkerStatus,
} from "@/lib/api";
import { startPolling } from "@/lib/poll";
import { readJson, writeJson } from "@/lib/storage";

const REFRESH_MS = 4000;
const TAB_KEY = "blog-auto:list-tab";
const SCOPE_KEY = "blog-auto:list-scope";

type TabId = "all" | "todo" | "working" | "failed" | "published";

const TABS: { id: TabId; label: string; statuses: PostStatus[] | null; empty: string }[] = [
  { id: "all", label: "전체", statuses: null, empty: "" },
  { id: "todo", label: "할 일", statuses: ["draft", "approved"], empty: "확인하거나 올릴 글이 없어요." },
  { id: "working", label: "쓰는 중", statuses: ["queued", "generating"], empty: "AI가 쓰고 있는 글이 없어요." },
  { id: "published", label: "올림 완료", statuses: ["published"], empty: "아직 네이버에 올린 글이 없어요." },
  { id: "failed", label: "실패", statuses: ["failed"], empty: "실패한 글이 없어요." },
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

export default function Home() {
  const router = useRouter();
  const [posts, setPosts] = useState<Post[] | null>(null);
  const [error, setError] = useState("");
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [tab, setTab] = useState<TabId>("all");
  const [scope, chooseScope] = useScope(SCOPE_KEY);

  useEffect(() => {
    // 예전 주소(/?pick=1, 글 고르기 모드)는 새 카드뉴스 화면으로 보낸다
    if (new URLSearchParams(window.location.search).get("pick") === "1") {
      router.replace("/collections/new");
      return;
    }
    const saved = readJson<TabId>(TAB_KEY);
    if (saved && TABS.some((t) => t.id === saved)) setTab(saved);
  }, [router]);

  useEffect(() => {
    if (!scope) return;
    let cancelled = false;
    setPosts(null);
    setError("");
    // 작성 중인 글이 있으면 끝날 때까지 주기적으로 새로 읽는다. 못 읽어도 간격을 늘려 계속 시도한다
    const stop = startPolling(async () => {
      const [data, workerStatus] = await Promise.all([
        api.listPosts(scope).catch((e: Error) => {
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
  }, [scope]);

  function choose(id: TabId) {
    setTab(id);
    writeJson(TAB_KEY, id);
  }

  const current = TABS.find((t) => t.id === tab) ?? TABS[0];
  const count = (statuses: PostStatus[] | null) =>
    statuses ? (posts ?? []).filter((post) => statuses.includes(post.status)).length : (posts ?? []).length;
  const shown = (posts ?? []).filter((post) => !current.statuses || current.statuses.includes(post.status));

  return (
    <main>
      <div className="page-head">
        <div className="page-head-row">
          <h1>블로그</h1>
          <Link href="/style" className="btn small">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="3" />
              <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
            </svg>
            블로그 설정
          </Link>
        </div>
        <p className="page-lead">
          {scope === "all"
            ? "모든 사람의 글이에요. 다른 사람 글은 이름이 붙고, 열어서 보거나 복사만 할 수 있어요."
            : "사진과 메모로 AI가 쓴 블로그 초안을 다듬고 네이버에 올려요."}
        </p>
      </div>
      <ScopeSwitch scope={scope} onChange={chooseScope} labels={["전체", "내 글"]} />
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
                        {post.can_edit === false && post.owner && <span className="owner-tag">{post.owner.display_name}</span>}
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
