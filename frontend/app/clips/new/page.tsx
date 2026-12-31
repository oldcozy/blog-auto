"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { ApiError, CLIP_MEDIA, clipApi, isNotFound, STATUS_LABEL, type ClipCandidate, type ClipMaker, type ClipStyle } from "@/lib/api";
import { museApi } from "@/lib/api/muse";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import css from "../clips.module.css";
import { MakerPicker, museBlockReason } from "../MakerPicker";
import { StylePicker } from "../StylePicker";

/** 서버(app/clips/media.py)와 같은 상한. 클립을 만들기 전이라 클립 응답의 값을 아직 모른다. */
const MAX_MB = 95;
const MAX_FILES = 15;

type Picked = { key: string; file: File; url: string; note: string };

const isVideo = (file: File) => file.type.startsWith("video/") || /\.(mp4|mov|m4v)$/i.test(file.name);
const sizeLabel = (bytes: number) => (bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)}MB` : `${Math.round(bytes / 1024)}KB`);

/** useSearchParams는 Suspense 안에서 읽어야 한다(Next). */
export default function NewClipPage() {
  return (
    <Suspense fallback={<main><p className="muted">불러오는 중…</p></main>}>
      <NewClip />
    </Suspense>
  );
}

/**
 * 새 클립(7단계 '추가 1'): 1단계 글 고르기 → 2단계 찍은 영상·사진과 스타일·만들 곳(써봄/뮤즈, 뮤즈 3단계) → [대본 만들기].
 * 뮤즈를 골라도 클립은 써봄과 똑같이 만들고(대본·장면표·디자인), 클립 화면 마지막에 [뮤즈에게 맡기기]로 굳혀 보낸다.
 * 고른 글은 주소(?post=번호)에 남겨 뒤로 가기는 1단계, 새로고침은 2단계 그대로다. 단계를 오가도 고른 파일·메모·스타일은 남는다.
 * 클립을 만들고 소재를 하나씩 올린 뒤 대본을 맡긴다. 워커는 소재 변환을 먼저 끝내고 대본만 쓴다(영상은 사용자가 마지막에 만든다).
 */
function NewClip() {
  const router = useRouter();
  const params = useSearchParams();
  const [posts, setPosts] = useState<ClipCandidate[] | null>(null);
  /** 켜진 뮤즈 열쇠가 있는가(모르면 null: 막지 않고 클립 화면에서 다시 본다). */
  const [museConnected, setMuseConnected] = useState<boolean | null>(null);
  const [loadError, setLoadError] = useState("");
  const wanted = Number(params.get("post")) || null;
  const post = posts?.find((p) => p.id === wanted) ?? null;
  const picked = post?.id ?? null;
  /** 1단계에서 눌러 왔으면 [글 바꾸기]는 뒤로 가기(기록이 쌓이지 않게). */
  const pushed = useRef(false);
  const [style, setStyle] = useState<ClipStyle>("story");
  const [maker, setMaker] = useState<ClipMaker>("sseobom");
  const [files, setFiles] = useState<Picked[]>([]);
  const [progress, setProgress] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState("");
  const [madeId, setMadeId] = useState<number | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const filesRef = useRef(files);
  filesRef.current = files;
  // 고른 파일·메모는 올리기 전에는 이 화면에만 있다. 다 올려 클립 화면으로 넘어갈 때(router.push)는 묻지 않는다
  useLeaveGuard(files.length > 0, "고른 파일과 메모가 아직 올라가지 않았어요. 나갈까요?");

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
    museApi
      .token()
      .then((token) => {
        if (!cancelled) setMuseConnected(token.enabled);
      })
      .catch(() => {
        // 열쇠 상태를 못 읽어도 클립은 만들 수 있다(맡길 때 서버가 다시 본다)
      });
    return () => {
      cancelled = true;
      filesRef.current.forEach((f) => URL.revokeObjectURL(f.url));
    };
  }, []);

  function add(list: FileList | null) {
    const chosen = Array.from(list ?? []); // 먼저 복사한다: 입력칸을 비우면 FileList도 비워진다
    if (input.current) input.current.value = "";
    const next = [...files];
    const skipped: string[] = [];
    for (const file of chosen) {
      if (next.length >= MAX_FILES) {
        skipped.push(`${file.name}(${MAX_FILES}개까지)`);
      } else if (file.size > MAX_MB * 1024 * 1024) {
        skipped.push(`${file.name}(${MAX_MB}MB 넘음)`);
      } else {
        next.push({ key: `${file.name}-${file.size}-${file.lastModified}`, file, url: URL.createObjectURL(file), note: "" });
      }
    }
    setFiles(next);
    setError(skipped.length ? `빼고 골랐어요: ${skipped.join(", ")}. 휴대폰 사진 앱에서 짧게 잘라 올려 주세요.` : "");
  }

  function drop(key: string) {
    const target = files.find((f) => f.key === key);
    if (target) URL.revokeObjectURL(target.url);
    setFiles(files.filter((f) => f.key !== key));
  }

  async function create(makeScript: boolean) {
    if (picked === null) return;
    setCreating(true);
    setError("");
    let clipId = madeId;
    try {
      if (clipId === null) {
        const clip = await clipApi.create(picked, false, style, maker);
        clipId = clip.id;
        setMadeId(clip.id);
      }
      for (const [index, item] of files.entries()) {
        const label = `${isVideo(item.file) ? "영상" : "사진"} ${index + 1}/${files.length}`;
        setProgress(`${label} 올리는 중`);
        try {
          await clipApi.media.upload(clipId, item.file, item.note.trim(), (ratio) =>
            setProgress(`${label} 올리는 중 ${Math.round(ratio * 100)}%`),
          );
        } catch (e) {
          if (e instanceof ApiError) throw new ApiError(`${item.file.name}: ${e.message}`, e.status); // 어느 파일인지
          throw e;
        }
        setFiles((current) => current.filter((f) => f.key !== item.key)); // 다시 누르면 남은 것만 올린다
      }
      setProgress("");
      if (makeScript) await clipApi.script(clipId);
      router.push(`/clips/${clipId}`);
    } catch (e) {
      setError(
        clipId === null
          ? (e as Error).message
          : `${(e as Error).message} 클립은 만들어졌어요. 다시 누르면 남은 파일만 올려요.`,
      );
      setProgress("");
      setCreating(false);
    }
  }

  function choose(id: number) {
    pushed.current = true;
    router.push(`/clips/new?post=${id}`);
    window.scrollTo({ top: 0 });
  }

  function change() {
    if (pushed.current) router.back();
    else router.replace("/clips/new");
  }

  const videos = files.filter((f) => isVideo(f.file)).length;
  const step = post ? 2 : 1;
  const museBlocked = post ? museBlockReason({ postStatus: post.status, style, connected: museConnected }) : "";
  /** 뮤즈를 고른 뒤 스타일을 바꿔 막히면 만들지 않는다(고른 값은 그대로 두고 까닭을 보인다). */
  const makerBlocked = maker === "muse" && Boolean(museBlocked);

  return (
    <main>
      <Link href="/clips" className="back">
        클립
      </Link>
      <div className="page-head" style={{ paddingTop: 4 }}>
        <h1>새 클립</h1>
        <p className="muted small" style={{ margin: "0 0 4px" }} aria-label={`${step}단계`}>
          {step === 1 ? <strong>1 글 고르기</strong> : "1 글 고르기"} ·{" "}
          {step === 2 ? <strong>2 영상·사진·만들 곳·스타일</strong> : "2 영상·사진·만들 곳·스타일"}{maker === "muse" && " → 뮤즈에게 맡기기"}
        </p>
        <p className="page-lead">
          {step === 1
            ? "클립으로 만들 글을 골라 주세요."
            : "현장에서 찍은 영상이 있으면 같이 올리고 스타일과 만들 곳을 골라요. AI가 대본을 써요."}
        </p>
      </div>

      {loadError && <p className="notice error">{loadError}</p>}
      {posts === null && !loadError && <p className="muted">불러오는 중…</p>}
      {posts?.length === 0 && (
        <p className="notice warn">
          고를 수 있는 글이 없어요. 사진이 있는 내 글(초안·승인·올림 완료)만 클립으로 만들 수 있어요. <Link href="/new">새 글 쓰기</Link>
        </p>
      )}

      {step === 1 && posts && posts.length > 0 && (
        <section aria-label="글">
          <ul className="post-list" aria-label="클립으로 만들 글">
            {posts.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  className={`post-row ${css.pickRow}`}
                  aria-pressed={wanted === item.id}
                  disabled={creating || madeId !== null}
                  onClick={() => choose(item.id)}
                >
                  <span className="info">
                    <span className="title">{item.name || item.title || `글 #${item.id}`}</span>
                    <span className="excerpt">{item.title && item.title !== item.name ? item.title : item.area}</span>
                    <span className="meta">
                      <span className={`badge ${item.status}`}>{STATUS_LABEL[item.status]}</span>
                      <span>사진 {item.photo_count}장</span>
                      {item.clip_count > 0 && <span>클립 {item.clip_count}개 있음</span>}
                    </span>
                  </span>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img className={css.thumb} src={item.thumb_url} alt="" loading="lazy" />
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {post && (
        <section className="card" aria-label="고른 글">
          <div className={css.mediaRow} style={{ gridTemplateColumns: "auto 1fr auto", alignItems: "center", padding: 0 }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img className={css.thumb} src={post.thumb_url} alt="" />
            <div className={css.sceneFields}>
              <strong>{post.name || post.title || `글 #${post.id}`}</strong>
              <span className="muted small">
                <span className={`badge ${post.status}`}>{STATUS_LABEL[post.status]}</span> 사진 {post.photo_count}장
              </span>
            </div>
            <button type="button" className="btn small" disabled={creating || madeId !== null} onClick={change}>
              글 바꾸기
            </button>
          </div>
        </section>
      )}

      {post && (
        <section className="card" aria-labelledby="media-heading">
          <h2 id="media-heading">찍은 영상·사진</h2>
          <p className="card-sub">있으면 같이 올려요. 올린 건 모두 장면에 들어가고, 메모를 적으면 AI가 알맞은 자리에 넣어요.</p>
          {files.map((item, index) => (
            <div key={item.key} className={css.mediaRow}>
              {isVideo(item.file) ? (
                <video className={css.scenePhoto} src={`${item.url}#t=0.1`} muted playsInline preload="metadata" aria-label={item.file.name} />
              ) : (
                // eslint-disable-next-line @next/next/no-img-element
                <img className={css.scenePhoto} src={item.url} alt={item.file.name} />
              )}
              <div className={css.sceneFields}>
                <span className="muted small">
                  {isVideo(item.file) ? "영상" : "사진"} {index + 1} · {sizeLabel(item.file.size)}
                </span>
                <input
                  type="text"
                  maxLength={CLIP_MEDIA.noteMax}
                  value={item.note}
                  disabled={creating}
                  aria-label={`${index + 1}번째 파일 메모`}
                  placeholder="메모(선택): 무엇이 나오는지"
                  onChange={(e) => setFiles(files.map((f) => (f.key === item.key ? { ...f, note: e.target.value } : f)))}
                />
                <div className="actions">
                  <button type="button" className="btn small" disabled={creating} onClick={() => drop(item.key)}>
                    빼기
                  </button>
                </div>
              </div>
            </div>
          ))}
          <input
            ref={input}
            type="file"
            multiple
            hidden
            aria-hidden="true"
            tabIndex={-1}
            accept={`${CLIP_MEDIA.videoAccept},${CLIP_MEDIA.photoAccept}`}
            onChange={(e) => add(e.target.files)}
          />
          <div className="actions" style={{ marginTop: files.length ? 12 : 0 }}>
            <button type="button" className="btn grow" disabled={creating || files.length >= MAX_FILES} onClick={() => input.current?.click()}>
              {files.length ? "더 고르기" : "영상·사진 고르기"}
            </button>
          </div>
          <p className="hint" style={{ marginTop: 8 }}>
            파일 하나 {MAX_MB}MB, {MAX_FILES}개까지 · 영상은 앞 {CLIP_MEDIA.maxSeconds}초 · 영상 속 얼굴은 가려지지 않아요
          </p>
        </section>
      )}

      {post && (
        <section className="card" aria-labelledby="maker-heading">
          <h2 id="maker-heading">만들 곳</h2>
          <p className="card-sub">
            어느 쪽이든 대본·장면표·자막 모양은 여기서 똑같이 만들어요. 뮤즈를 고르면 마지막에 [뮤즈에게 맡기기]로 그대로 보내요(손글씨
            자막으로 시작).
          </p>
          <MakerPicker value={maker} onChange={setMaker} disabled={creating || madeId !== null} museBlocked={museBlocked} />
          {makerBlocked && (
            <p className="notice warn" role="note">
              {museBlocked}. 써봄을 고르거나 스타일을 바꿔 주세요.
            </p>
          )}
        </section>
      )}

      {post && (
        <section className="card" aria-labelledby="style-heading">
          <h2 id="style-heading">스타일</h2>
          <StylePicker value={style} onChange={setStyle} disabled={creating || madeId !== null} />
        </section>
      )}

      {error && (
        <div className="notice error" role="alert">
          <p style={{ margin: 0 }}>{error}</p>
          {madeId !== null && (
            <div className="actions">
              <Link className="btn small grow" href={`/clips/${madeId}`}>
                클립 화면으로
              </Link>
            </div>
          )}
        </div>
      )}

      {post && maker === "muse" && !makerBlocked && (
        <p className="hint" style={{ textAlign: "center", margin: "4px 0 8px" }}>
          뮤즈에게는 마지막 단계에서 맡겨요
        </p>
      )}
      {post && (
        <div className="dock">
          <button type="button" className="btn" disabled={creating || makerBlocked} onClick={() => create(false)}>
            대본 없이
          </button>
          <button type="button" className="btn primary" disabled={creating || makerBlocked} onClick={() => create(true)}>
            {creating ? progress || "만드는 중…" : videos ? `영상 ${videos}개 넣어 대본 만들기` : "대본 만들기"}
          </button>
        </div>
      )}
    </main>
  );
}
