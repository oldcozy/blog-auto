"use client";

import Link from "next/link";
import { useState } from "react";

import { ConfirmButton } from "@/components/ui/ConfirmButton";

import { MuseRequests, statusLine, useNow } from "@/components/MusePanel";
import { NewLink } from "@/components/NewLink";
import { ScopeSwitch, useScope } from "@/components/ScopeSwitch";
import { SettingsLink } from "@/components/SettingsLink";
import { WorkerNotice } from "@/components/WorkerNotice";
import { api, clipApi, isClipWorking, isNotFound, type Clip, type WorkerStatus } from "@/lib/api";
import { MUSE_IDLE_POLL_MS, museOpen, museStale } from "@/lib/api/muse";
import { usePolling } from "@/lib/poll";

import { clipBadge, clipDeleteWhat, clipName, isClipBusy, plainSceneText, secondsLabel, splitClipError } from "./clipText";
import { museProgress } from "./progress";

import css from "./clips.module.css";

const REFRESH_MS = 4000;
const SCOPE_KEY = "blog-auto:clips-scope";

const dateLabel = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

function excerpt(clip: Clip, now: number): string {
  const muse = clip.maker === "muse" ? museProgress(clip) : null;
  // 뮤즈: 받은 시각은 결과 영상 행의 시각, 진행 중이면 지난 시간과 멈춤 안내(12-14 점검 1·3번)
  if (muse && clip.muse && clip.muse.status !== "cancelled") {
    const line = statusLine(clip.muse, now);
    return museStale(clip.muse, now) ? `${line} · 오래 걸려요. 열어서 확인해 주세요` : line;
  }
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

/** 카드 점 세 개 메뉴 > [클립 지우기](상세 맨 아래와 같은 부품·같은 문구). 그 클립의 뮤즈 요청·결과도 서버가 같이 지운다. */
function ClipMenu({ clip, onDeleted, onError }: { clip: Clip; onDeleted: (id: number) => void; onError: (message: string) => void }) {
  return (
    <div className={css.cardFoot}>
      <details className={css.cardMenu}>
        <summary className="iconSummary" aria-label={`${clipName(clip)} 메뉴`}>⋯</summary>
        <div className={css.cardMenuBody}>
          <ConfirmButton
            label="클립 지우기"
            what={clipDeleteWhat(clip)}
            disabled={isClipBusy(clip)}
            onConfirm={async () => {
              await clipApi.remove(clip.id);
              onDeleted(clip.id);
            }}
            onError={onError}
          />
          {isClipBusy(clip) && <p className="hint">만드는 중이에요. 멈춘 뒤 지울 수 있어요.</p>}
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
  const now = useNow();
  const anyWorking = clips?.some((c) => isClipWorking(c.status)) ?? false;
  // 뮤즈 영상이 있거나 맡긴 클립이 있으면, 만드는 중이 아니어도 천천히 다시 읽는다(뮤즈가 결과를 바꿔 보내면 보이게, 12-14 점검 2번)
  const anyMuse = clips?.some((c) => c.muse_result || museOpen(c.muse) || c.muse?.status === "done") ?? false;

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
      return working || data.some((c) => c.muse_result || museOpen(c.muse) || c.muse?.status === "done");
    },
    anyWorking ? REFRESH_MS : anyMuse ? MUSE_IDLE_POLL_MS : REFRESH_MS,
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
            <li key={clip.id} className={clip.can_edit ? css.cardItem : undefined}>
              <Link href={`/clips/${clip.id}`} className="post-row">
                <div className="info">
                  <div className="title">{clipName(clip)}</div>
                  <div className="excerpt">{excerpt(clip, now)}</div>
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
                    {clip.muse_result && <span>뮤즈 영상 있음</span>}
                    <span>{dateLabel(clip.created_at)}</span>
                  </div>
                </div>
                <Thumb clip={clip} />
              </Link>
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
