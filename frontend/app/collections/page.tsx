"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { WorkerNotice } from "@/components/WorkerNotice";
import {
  api,
  COLLECTION_STATUS_LABEL,
  collectionApi,
  isCollectionWorking,
  isNotFound,
  type Collection,
  type CollectionStatus,
  type WorkerStatus,
} from "@/lib/api";
import { startPolling } from "@/lib/poll";
import { readJson, writeJson } from "@/lib/storage";

const REFRESH_MS = 4000;
const TAB_KEY = "blog-auto:collections-tab";

type TabId = "all" | "working" | "done" | "failed";

/** 내 글 목록과 같은 모양의 상태 탭. */
const TABS: { id: TabId; label: string; statuses: CollectionStatus[] | null; empty: string }[] = [
  { id: "all", label: "전체", statuses: null, empty: "" },
  { id: "working", label: "쓰는 중", statuses: ["queued", "generating"], empty: "AI가 쓰고 있는 카드뉴스가 없어요." },
  { id: "done", label: "완성", statuses: ["draft"], empty: "완성된 카드뉴스가 없어요." },
  { id: "failed", label: "실패", statuses: ["failed"], empty: "실패한 카드뉴스가 없어요." },
];

const dateLabel = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

/** 목록 썸네일: 만든 첫 카드(표지). 아직 카드를 안 만들었으면 첫 가게 사진. */
function CollectionThumb({ collection }: { collection: Collection }) {
  const firstPhoto = collection.items[0]?.photos.find((p) => p.id === collection.items[0]?.photo_id) ?? collection.items[0]?.photos[0];
  const cardUrl = collection.card_style ? collectionApi.cardUrl(collection.id, 0, collection.updated_at) : "";
  const [failed, setFailed] = useState(false);
  const src = cardUrl && !failed ? cardUrl : firstPhoto?.url;
  if (!src) return <span className="collection-thumb" aria-hidden="true" />;
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img className="collection-thumb" src={src} alt="" loading="lazy" onError={() => setFailed(true)} />
  );
}

function excerpt(collection: Collection): string {
  if (collection.status === "failed") return collection.error || "카드 문구를 만들지 못했어요.";
  if (collection.status === "queued") return collection.error ? `잠시 멈춤: ${collection.error}` : "차례를 기다리고 있어요.";
  if (collection.status === "generating") return "AI가 카드 문구와 캡션을 쓰고 있어요.";
  return collection.items.map((item) => item.store_name || item.place).join(" · ");
}

export default function CollectionsPage() {
  const [collections, setCollections] = useState<Collection[] | null>(null);
  const [error, setError] = useState("");
  const [unsupported, setUnsupported] = useState(false);
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [tab, setTab] = useState<TabId>("all");

  useEffect(() => {
    const saved = readJson<TabId>(TAB_KEY);
    if (saved && TABS.some((t) => t.id === saved)) setTab(saved);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const stop = startPolling(async () => {
      let data: Collection[];
      try {
        data = await collectionApi.list();
      } catch (e) {
        if (cancelled) return false;
        if (isNotFound(e)) {
          // 서버에 카드뉴스 기능이 아직 없다: 계속 두드리지 않는다
          setUnsupported(true);
          setCollections([]);
          return false;
        }
        setError((e as Error).message);
        throw e;
      }
      const working = data.some((c) => isCollectionWorking(c.status));
      const workerStatus = working ? await api.workerStatus() : null;
      if (cancelled) return false;
      setCollections(data);
      setWorker(workerStatus);
      setError("");
      return working;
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

  const current = TABS.find((t) => t.id === tab) ?? TABS[0];
  const count = (statuses: CollectionStatus[] | null) =>
    statuses ? (collections ?? []).filter((c) => statuses.includes(c.status)).length : (collections ?? []).length;
  const shown = (collections ?? []).filter((c) => !current.statuses || current.statuses.includes(c.status));

  return (
    <main>
      <div className="page-head page-head-row">
        <div>
          <h1>카드뉴스</h1>
          <p className="page-lead">가게 글 여러 개를 묶어 인스타에 올릴 카드뉴스와 캡션을 만들어요.</p>
        </div>
        {!unsupported && (
          <Link href="/?pick=1" className="btn soft small">
            카드뉴스 만들기
          </Link>
        )}
      </div>
      <WorkerNotice worker={worker} />
      {error && <p className="notice error">{error} 다시 연결하는 중…</p>}
      {!error && collections === null && <p className="muted">불러오는 중…</p>}
      {unsupported && <p className="notice warn">서버가 아직 카드뉴스 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>}

      {!unsupported && collections?.length === 0 && (
        <div className="card empty">
          <p>
            아직 카드뉴스가 없어요.
            <br />
            내 글에서 가게 글 2~8개를 골라 주제를 적으면
            <br />
            AI가 카드 문구와 캡션을 써 줘요.
          </p>
          <Link href="/?pick=1" className="btn primary">
            글 골라서 카드뉴스 만들기
          </Link>
        </div>
      )}

      {collections && collections.length > 0 && (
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
            <ul className="post-list collection-list" role="tabpanel">
              {shown.map((collection) => (
                <li key={collection.id}>
                  <Link href={`/collections/${collection.id}`} className="post-row">
                    <div className="info">
                      <div className="title">{collection.title || `카드뉴스 #${collection.id}`}</div>
                      <div className="excerpt">{excerpt(collection)}</div>
                      <div className="meta">
                        <span className={`badge ${collection.status === "draft" ? "approved" : collection.status}`}>
                          {COLLECTION_STATUS_LABEL[collection.status]}
                        </span>
                        <span>가게 {collection.items.length}곳</span>
                        <span>{dateLabel(collection.created_at)}</span>
                        {collection.card_style && <span>카드 있음</span>}
                      </div>
                    </div>
                    <CollectionThumb collection={collection} />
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
