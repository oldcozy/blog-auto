"use client";

import Link from "next/link";
import { useState } from "react";

import { ClipVideoCompare, MuseRequests } from "@/components/MusePanel";
import { NewLink } from "@/components/NewLink";
import { ScopeSwitch, useScope } from "@/components/ScopeSwitch";
import { SettingsLink } from "@/components/SettingsLink";
import { WorkerNotice } from "@/components/WorkerNotice";
import { api, clipApi, isClipWorking, isNotFound, type Clip, type WorkerStatus } from "@/lib/api";
import { usePolling } from "@/lib/poll";

import { clipBadge, clipName, plainSceneText, secondsLabel, splitClipError } from "./clipText";
import { museProgress } from "./progress";

import css from "./clips.module.css";

const REFRESH_MS = 4000;
const SCOPE_KEY = "blog-auto:clips-scope";

const dateLabel = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

function excerpt(clip: Clip): string {
  const muse = clip.maker === "muse" ? museProgress(clip) : null;
  if (muse) return muse.detail;
  if (clip.error) return splitClipError(clip.error).head;
  if (clip.status === "scripting" || clip.status === "script_queued") return "AI가 대본을 쓰고 있어요.";
  if (clip.status === "rendering" || clip.status === "render_queued") return "영상을 만들고 있어요.";
  if (!clip.post) return "글이 지워졌어요. 영상은 내려받을 수 있어요.";
  return clip.scenes.map((scene) => plainSceneText(scene.text).replace(/\n/g, " ")).slice(0, 2).join(" · ") || "아직 대본이 없어요.";
}

function Thumb({ clip }: { clip: Clip }) {
  const photos = clip.post?.photos ?? [];
  const first = photos.find((p) => p.position === clip.scenes[0]?.photo) ?? photos[0];
  if (!first) return <span className={css.thumb} aria-hidden="true" />;
  // eslint-disable-next-line @next/next/no-img-element
  return <img className={css.thumb} src={first.url} alt="" loading="lazy" />;
}

/** 목록 배지: 써봄은 클립 상태, 뮤즈는 맡긴 요청 상태(같은 말투: 대기·만드는 중·완료·취소). 맡기기 전이면 클립 상태. */
function MakerBadge({ clip }: { clip: Clip }) {
  const muse = clip.maker === "muse" ? museProgress(clip) : null;
  return (
    <>
      <span className={`badge ${muse ? muse.badge : clipBadge(clip)}`}>
        {clip.maker === "muse" ? "뮤즈" : "써봄"} {muse ? muse.label : clip.status_label}
      </span>
    </>
  );
}

/** 카드 점 세 개 메뉴 > 지우기(두 단계 확인, 클립 화면과 같은 방식). 열린 뮤즈 요청은 서버가 취소한다. */
function ClipMenu({ clip, onDeleted, onError }: { clip: Clip; onDeleted: (id: number) => void; onError: (message: string) => void }) {
  const [confirming, setConfirming] = useState(false);
  const [working, setWorking] = useState(false);
  const label = clipName(clip);
  async function remove() {
    setWorking(true);
    try {
      await clipApi.remove(clip.id);
      onDeleted(clip.id);
    } catch (e) {
      onError((e as Error).message);
      setConfirming(false);
    } finally {
      setWorking(false);
    }
  }
  return (
    <div className={css.cardFoot}>
      <details className={css.cardMenu}>
        <summary aria-label={`${label} 메뉴`}>⋯</summary>
        <div className={css.cardMenuBody}>
          {confirming ? (
            <>
              <button type="button" className="btn small danger" disabled={working} onClick={remove}>
                {working ? "지우는 중…" : "정말 지우기"}
              </button>
              <button type="button" className="btn small" disabled={working} onClick={() => setConfirming(false)}>
                그만두기
              </button>
            </>
          ) : (
            <button type="button" className="btn small danger" onClick={() => setConfirming(true)}>
              지우기
            </button>
          )}
        </div>
      </details>
    </div>
  );
}

export default function ClipsPage() {
  const [clips, setClips] = useState<Clip[] | null>(null);
  const [error, setError] = useState("");
  const [menuError, setMenuError] = useState("");
  const [unsupported, setUnsupported] = useState(false);
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [scope, chooseScope] = useScope(SCOPE_KEY);

  usePolling(
    async (live) => {
      let data: Clip[];
      try {
        data = await clipApi.list(scope ?? undefined);
      } catch (e) {
        if (!live()) return false;
        if (isNotFound(e)) {
          setUnsupported(true);
          setClips([]);
          return false;
        }
        setError((e as Error).message);
        throw e;
      }
      const working = data.some((c) => isClipWorking(c.status));
      const workerStatus = working ? await api.workerStatus() : null;
      if (!live()) return false;
      setClips(data);
      setWorker(workerStatus);
      setError("");
      return working;
    },
    REFRESH_MS,
    { enabled: scope !== null, key: scope },
  );

  return (
    <main>
      <div className="page-head">
        <div className="page-head-row">
          <h1>클립</h1>
          <div className="page-head-actions">
            <SettingsLink href="/clips/music" label="음악" />
            <NewLink href="/clips/new" label="새 클립" short="새 클립" />
          </div>
        </div>
        <p className="page-lead">
          {scope === "all"
            ? "모든 사람의 클립이에요. 다른 사람 것은 이름이 붙고, 열어서 보거나 내려받기만 할 수 있어요."
            : "내 블로그 글의 사진으로 네이버 클립·유튜브 쇼츠·인스타 릴스에 올릴 세로 영상을 만들어요."}
        </p>
      </div>
      {!unsupported && <ScopeSwitch scope={scope} onChange={chooseScope} labels={["전체", "내 클립"]} />}
      <WorkerNotice worker={worker} />
      {error && <p className="notice error">{error} 다시 연결하는 중…</p>}
      {!error && clips === null && <p className="muted">불러오는 중…</p>}
      {unsupported && <p className="notice warn">서버가 아직 클립 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>}
      {menuError && <p className="notice error" role="alert">{menuError}</p>}
      <MuseRequests />

      {!unsupported && clips?.length === 0 && (
        <div className="card empty">
          <p>
            아직 클립이 없어요.
            <br />
            사진이 있는 내 글을 고르면 AI가 장면별 자막을 써 주고,
            <br />
            사진에 자막과 음악을 얹어 30초 안팎 영상을 만들어요.
          </p>
          <Link href="/clips/new" className="btn primary">
            글 골라서 클립 만들기
          </Link>
        </div>
      )}

      {clips && clips.length > 0 && (
        <ul className="post-list">
          {clips.map((clip) => (
            <li key={clip.id}>
              <Link href={`/clips/${clip.id}`} className="post-row">
                <div className="info">
                  <div className="title">{clipName(clip)}</div>
                  <div className="excerpt">{excerpt(clip)}</div>
                  <div className="meta">
                    <MakerBadge clip={clip} />
                    <span>{clip.style_label || "기본"}</span>
                    {!clip.can_edit && clip.owner && <span className="owner-tag">{clip.owner.display_name}</span>}
                    {clip.scenes.length > 0 && (
                      <span>
                        장면 {clip.scenes.length}개 · {secondsLabel(clip.total_seconds)}
                      </span>
                    )}
                    {clip.video_url && clip.video_stale && <span>예전 영상</span>}
                    <span>{dateLabel(clip.created_at)}</span>
                  </div>
                </div>
                <Thumb clip={clip} />
              </Link>
              <ClipVideoCompare
                sseobomUrl={clip.video_url}
                request={clip.muse_result}
                onDeleted={() => setClips((list) => list && list.map((c) => (c.id === clip.id ? { ...c, muse_result: null, muse: null } : c)))}
              />
              {clip.can_edit && (
                <ClipMenu clip={clip} onDeleted={(id) => { setMenuError(""); setClips((list) => list && list.filter((c) => c.id !== id)); }} onError={setMenuError} />
              )}
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
