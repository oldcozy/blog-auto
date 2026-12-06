"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { WorkerNotice } from "@/components/WorkerNotice";
import {
  api,
  CLIP_LIMITS,
  clipApi,
  clipHashtags,
  isClipWorking,
  isConflict,
  isNotFound,
  type Clip,
  CLIP_SOUNDS,
  type ClipConcept,
  type ClipMedia,
  type ClipMusic,
  type ClipScene,
  type ClipSound,
  type ClipStyle,
  type WorkerStatus,
} from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { usePolling } from "@/lib/poll";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import css from "../clips.module.css";
import { clipBadge, clipName, infoHeadline, joinTopTitle, splitTopTitle } from "../clipText";
import { StylePicker } from "../StylePicker";
import { MediaPanel } from "./MediaPanel";
import { PlanPanel } from "./PlanPanel";
import { SceneEditor } from "./SceneEditor";

type Draft = {
  scenes: ClipScene[];
  caption: string;
  hashtags: string;
  music_id: number | null;
  style: ClipStyle;
  headline: string;
  sound: ClipSound;
};

const draftOf = (clip: Clip): Draft => ({
  scenes: clip.scenes.map((s) => ({ ...s })),
  caption: clip.caption,
  hashtags: clip.hashtags.map((t) => `#${t}`).join(" "),
  music_id: clip.music_id,
  style: clip.style ?? "basic",
  headline: clip.headline ?? "",
  sound: clip.sound ?? "music",
});

const mediaWorking = (clip: Clip) => (clip.media ?? []).some((m) => m.status === "queued" || m.status === "converting");

/** 강조 표시(==)를 빼고 센 글자 수(서버와 같은 방식). */
const visibleLength = (text: string) => text.replaceAll("==", "").length;

const sameDraft = (a: Draft, b: Draft) =>
  JSON.stringify({ ...a, hashtags: clipHashtags(a.hashtags) }) === JSON.stringify({ ...b, hashtags: clipHashtags(b.hashtags) });

const sizeLabel = (bytes: number) => (bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)}MB` : `${Math.round(bytes / 1024)}KB`);

type Confirm = "script" | "restyle" | "delete" | null;

export default function ClipPage() {
  const id = Number(useParams<{ id: string }>().id);
  const router = useRouter();
  const [clip, setClip] = useState<Clip | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [missing, setMissing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState("");
  const [busy, setBusy] = useState(false);
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [music, setMusic] = useState<ClipMusic[] | null>(null);
  const [confirm, setConfirm] = useState<Confirm>(null);
  const [copied, setCopied] = useState("");

  const dirty = Boolean(clip && draft && !sameDraft(draft, draftOf(clip)));
  useLeaveGuard(dirty, "저장하지 않은 수정이 있어요. 나가면 고친 내용이 사라져요. 나갈까요?");

  function accept(next: Clip, keepDraft = false) {
    setClip(next);
    if (!keepDraft) setDraft(draftOf(next));
  }

  // 처음 불러오기와 만드는 중(영상 변환 중 포함) 다시 읽기
  const working = clip ? isClipWorking(clip.status) : true;
  const polling = clip ? working || mediaWorking(clip) : true;
  usePolling(
    async (live) => {
      let data: Clip;
      try {
        data = await clipApi.get(id);
      } catch (e) {
        if (!live()) return false;
        if (isNotFound(e)) {
          setMissing(true);
          return false;
        }
        setLoadError((e as Error).message);
        throw e;
      }
      const stillWorking = isClipWorking(data.status);
      const workerStatus = stillWorking ? await api.workerStatus() : null;
      if (!live()) return false;
      setLoadError("");
      setWorker(workerStatus);
      // 고치던 내용이 있으면 덮지 않는다(만드는 중에는 고칠 수 없어 늘 덮어도 된다)
      accept(data, Boolean(clip) && dirty && !stillWorking);
      return stillWorking || mediaWorking(data);
    },
    3000,
    { enabled: polling, key: id },
  );

  const canEdit = clip?.can_edit ?? false;
  useEffect(() => {
    if (!canEdit) return;
    clipApi.music
      .list()
      .then((data) => setMusic(data.items))
      .catch(() => setMusic([]));
  }, [canEdit]);

  async function run(action: () => Promise<Clip | void>) {
    setBusy(true);
    setError("");
    try {
      const next = await action();
      if (next) accept(next);
      return true;
    } catch (e) {
      if (isConflict(e)) setConflict((e as Error).message);
      else setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  const saveDraft = () =>
    clipApi.update(id, {
      base_updated_at: clip!.updated_at,
      scenes: draft!.scenes.map((s) => ({ ...s, seconds: Number(s.seconds) })),
      caption: draft!.caption,
      hashtags: clipHashtags(draft!.hashtags),
      music_id: draft!.music_id,
      style: draft!.style,
      headline: draft!.headline,
      sound: draft!.sound,
    });

  // 소재를 올리거나 지워도 고치던 장면 표는 그대로 둔다
  const setMedia = (media: ClipMedia[]) => setClip((current) => (current ? { ...current, media } : current));

  const save = () => run(saveDraft);

  const makeScript = () =>
    run(async () => {
      setConfirm(null);
      return clipApi.script(id, clip!.updated_at);
    });

  // 기획 칸: 고르지 않은 기획으로, 또는 지금까지 본 것과 다른 기획 3개로 대본 다시 만들기
  const scriptWith = (choice: { concept: ClipConcept } | { avoid: string[] }) =>
    run(async () => {
      setConfirm(null);
      return clipApi.script(id, clip!.updated_at, choice);
    });

  // 스타일을 바꾼 뒤 '이 스타일에 맞게 대본 다시 만들기': 고친 내용(스타일 포함)을 저장하고 대본을 맡긴다
  const restyleScript = () =>
    run(async () => {
      setConfirm(null);
      const saved = await saveDraft();
      accept(saved);
      return clipApi.script(id, saved.updated_at);
    });

  const makeVideo = () =>
    run(async () => {
      const base = dirty ? await saveDraft() : clip!;
      if (dirty) accept(base);
      return clipApi.render(id, base.updated_at);
    });

  const cancel = () => run(() => clipApi.cancel(id));

  const remove = () =>
    run(async () => {
      await clipApi.remove(id);
      router.replace("/clips");
    });

  async function reload() {
    setConflict("");
    try {
      accept(await clipApi.get(id));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function copy(label: string, text: string) {
    try {
      await copyText(text);
      setCopied(label);
      setTimeout(() => setCopied(""), 2000);
    } catch {
      setError("복사하지 못했어요. 글자를 길게 눌러 직접 복사해 주세요.");
    }
  }

  if (missing) {
    return (
      <main>
        <Link href="/clips" className="back">
          클립
        </Link>
        <p className="notice warn">이 클립을 찾을 수 없어요. 지워졌거나 서버가 아직 클립 기능을 지원하지 않아요.</p>
      </main>
    );
  }
  if (!clip || !draft) {
    return (
      <main>
        <Link href="/clips" className="back">
          클립
        </Link>
        {loadError ? <p className="notice error">{loadError} 다시 시도하는 중…</p> : <p className="muted">불러오는 중…</p>}
      </main>
    );
  }

  const readOnly = !clip.can_edit;
  const scripting = clip.status === "script_queued" || clip.status === "scripting";
  const rendering = clip.status === "render_queued" || clip.status === "rendering";
  const editable = !readOnly && !working && Boolean(clip.post);
  const locked = busy || working;
  const photos = clip.post?.photos ?? [];
  const hasScenes = draft.scenes.length > 0;
  const total = draft.scenes.reduce((sum, s) => sum + (Number(s.seconds) || 0), 0);
  const styleChanged = draft.style !== (clip.style ?? "basic");
  const top = splitTopTitle(draft.headline);
  const topBigLength = top.big.replaceAll("\n", "").length;
  const headlineOver =
    draft.style === "info"
      ? visibleLength(infoHeadline(draft.headline)) > CLIP_LIMITS.headlineMax
      : draft.style === "shorts"
        ? top.small.length > CLIP_LIMITS.topSmallMax || topBigLength > CLIP_LIMITS.topBigMax
        : false;
  const shareText = [clip.caption, clip.hashtags.map((t) => `#${t}`).join(" ")].filter(Boolean).join("\n\n");

  return (
    <main>
      <Link href="/clips" className="back">
        {readOnly ? "다른 사람 클립" : "클립"}
      </Link>
      <div className="status-strip">
        <span className={`badge ${clipBadge(clip)}`}>{clip.status_label}</span>
        <span>{clip.style_label || "기본"}</span>
        {hasScenes && (
          <span>
            장면 {draft.scenes.length}개 · {total.toFixed(1)}초
          </span>
        )}
        {clip.music_title && <span>음악: {clip.music_title}</span>}
        {dirty && <span>저장 안 됨</span>}
      </div>
      <h1 style={{ margin: "0 0 12px" }}>{clipName(clip)}</h1>

      {readOnly && (
        <p className="notice" role="note">
          {clip.owner?.display_name ? `${clip.owner.display_name}님이 만든 클립이에요.` : "다른 사람이 만든 클립이에요."} 보기와 내려받기, 설명글
          복사만 할 수 있어요.
        </p>
      )}
      {!clip.post && (
        <p className="notice warn">글이 지워져서 대본이나 영상을 새로 만들 수 없어요. 지금 영상은 내려받을 수 있어요.</p>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      {conflict && (
        <div className="notice warn" role="alert">
          <p>{conflict}</p>
          <div className="actions">
            <button type="button" className="btn primary grow" onClick={reload}>
              새로 불러오기
            </button>
          </div>
        </div>
      )}
      {clip.error && !working && (
        <p className={`notice ${clip.status === "failed" ? "error" : "warn"}`} role="status">
          {clip.error}
        </p>
      )}

      {working && (
        <section className="card" aria-live="polite">
          <h2>{scripting ? "AI가 대본을 쓰고 있어요" : "영상을 만들고 있어요"}</h2>
          <p className="card-sub">
            {clip.status === "script_queued" || clip.status === "render_queued"
              ? "차례를 기다리고 있어요. 앞의 글·카드뉴스 작업이 끝나면 바로 시작해요."
              : scripting
                ? "기획 3개를 먼저 생각하고 대본을 써서 보통 1~3분 걸려요. 이 화면을 닫아도 계속 만들어요."
                : "30초 영상이면 보통 1~3분 걸려요. 이 화면을 닫아도 계속 만들어요."}
          </p>
          {clip.error && <p className="notice warn">{clip.error}</p>}
          <WorkerNotice worker={worker} />
          {!readOnly && (
            <div className="actions">
              <button type="button" className="btn grow" disabled={busy} onClick={cancel}>
                멈추기
              </button>
            </div>
          )}
        </section>
      )}

      {clip.video_url && (
        <section className="card" aria-labelledby="video-heading">
          <h2 id="video-heading">영상</h2>
          {clip.video_stale && !rendering && (
            <p className="notice warn">영상을 만든 뒤 장면이나 음악을 고쳤어요. 고친 내용을 넣으려면 영상을 다시 만들어 주세요.</p>
          )}
          <video className={css.video} src={clip.video_url} controls playsInline preload="metadata" />
          <p className="muted small" style={{ margin: "0 0 8px" }}>
            1080×1920 · {clip.video_seconds.toFixed(1)}초 · {sizeLabel(clip.video_bytes)}
          </p>
          <div className="actions">
            <a className="btn primary grow" href={clipApi.downloadUrl(clip.id)} download>
              내려받기(MP4)
            </a>
          </div>
          <p className="hint" style={{ marginTop: 8 }}>
            내려받은 영상을 네이버 클립·유튜브 쇼츠·인스타 릴스 앱에서 직접 올려요. 휴대폰에서는 내려받은 뒤 사진 앱(갤러리)에 저장돼요.
          </p>
        </section>
      )}

      {editable && (
        <section className="card" aria-labelledby="style-heading">
          <h2 id="style-heading">영상 스타일</h2>
          <StylePicker value={draft.style} disabled={locked} onChange={(style) => setDraft({ ...draft, style })} />
          {styleChanged && clip.scenes.length > 0 && (
            <div className="confirm" style={{ marginTop: 12 }}>
              <p>
                대본도 이 스타일에 맞게 다시 만들까요? 자막 길이·장면 수·말투가 바뀌고 지금 장면·설명글은 새 대본으로 바뀌어요. 대본은 그대로 두고
                아래 [영상 만들기]를 눌러도 돼요.
              </p>
              <div className="actions">
                <button type="button" className="btn primary grow" disabled={busy} onClick={restyleScript}>
                  이 스타일로 대본 다시 만들기
                </button>
              </div>
            </div>
          )}
          {draft.style === "info" && (
            <>
              <label htmlFor="clip-headline">
                위 제목{" "}
                <span className={`char-count${headlineOver ? " over" : ""}`}>
                  {visibleLength(infoHeadline(draft.headline))}/{CLIP_LIMITS.headlineMax}
                </span>
                <span className="hint">영상 내내 위에 고정돼요. 비우면 가게 이름. ==낱말== 처럼 감싸면 그 낱말이 노란색이에요.</span>
              </label>
              <input
                id="clip-headline"
                type="text"
                maxLength={CLIP_LIMITS.headlineMax + 8}
                value={infoHeadline(draft.headline)}
                disabled={locked}
                placeholder="예: 구미 ==앙버터== 맛집"
                onChange={(e) => setDraft({ ...draft, headline: e.target.value })}
              />
            </>
          )}
          {draft.style === "shorts" && (
            <>
              <label htmlFor="clip-top-small">
                위 제목 · 작은 줄{" "}
                <span className={`char-count${top.small.length > CLIP_LIMITS.topSmallMax ? " over" : ""}`}>
                  {top.small.length}/{CLIP_LIMITS.topSmallMax}
                </span>
                <span className="hint">작은 줄과 큰 줄이 영상 내내 위에 고정돼요. 둘 다 비우면 위 제목 없이 만들어요.</span>
              </label>
              <input
                id="clip-top-small"
                type="text"
                maxLength={CLIP_LIMITS.topSmallMax + 8}
                value={top.small}
                disabled={locked}
                placeholder="예: 연말에 가기 좋은 곳"
                onChange={(e) => setDraft({ ...draft, headline: joinTopTitle(e.target.value.replaceAll("\n", " "), top.big) })}
              />
              <label htmlFor="clip-top-big">
                위 제목 · 큰 줄{" "}
                <span className={`char-count${topBigLength > CLIP_LIMITS.topBigMax ? " over" : ""}`}>
                  {topBigLength}/{CLIP_LIMITS.topBigMax}
                </span>
                <span className="hint">두 줄까지. 줄을 바꾸면 그 자리에서 나뉘어요.</span>
              </label>
              <textarea
                id="clip-top-big"
                rows={2}
                maxLength={CLIP_LIMITS.topBigMax + 8}
                value={top.big}
                disabled={locked}
                placeholder={"예: 트리가 네 군데 있는\n청주 대형 카페"}
                onChange={(e) => setDraft({ ...draft, headline: joinTopTitle(top.small, e.target.value) })}
              />
            </>
          )}
        </section>
      )}

      {(clip.plan?.concepts?.length ?? 0) > 0 && (
        <PlanPanel
          plan={clip.plan}
          canAct={!readOnly && Boolean(clip.post)}
          locked={locked}
          scripting={scripting}
          hasScript={clip.scenes.length > 0}
          dirty={dirty}
          onConcept={(concept) => scriptWith({ concept })}
          onMore={() => scriptWith({ avoid: clip.plan.seen ?? (clip.plan.concepts ?? []).map((c) => c.title) })}
        />
      )}

      {(clip.can_edit ? Boolean(clip.post) : (clip.media ?? []).length > 0) && (
        <MediaPanel clip={clip} canEdit={clip.can_edit && Boolean(clip.post)} onChange={setMedia} />
      )}

      {(hasScenes || editable) && !scripting && (
        <section className="card" aria-labelledby="scenes-heading">
          <h2 id="scenes-heading">장면</h2>
          {!hasScenes ? (
            <p className="card-sub">
              아직 장면이 없어요. 아래 [대본 만들기]를 누르면 AI가 써 주고, 직접 넣으려면 [장면 더하기]를 눌러요.
            </p>
          ) : (
            <p className="card-sub">
              {draft.style === "shorts"
                ? "자막은 짧게, 한 줄 위주(길어도 두 줄)예요. 한 문장을 여러 장면에 나눠 이어 말하듯 쓰면 실제 쇼츠처럼 보여요. 강조 색은 쓰지 않아요."
                : draft.style === "info"
                  ? "자막은 한 줄 16자 안팎, 최대 2줄이에요. 사진 아래쪽에 들어가고, ==낱말== 처럼 감싸면 노란색으로 강조돼요."
                  : "자막은 한 줄 16자 안팎, 최대 2줄이에요. 앱 버튼에 가리지 않게 화면 가운데 아래쪽에 들어가요."}
            </p>
          )}
          <SceneEditor
            style={draft.style}
            scenes={draft.scenes}
            photos={photos}
            media={clip.media ?? []}
            readOnly={!editable}
            locked={locked}
            onChange={(scenes) => setDraft({ ...draft, scenes })}
          />
        </section>
      )}

      {!readOnly && clip.post && (
        <section className="card" aria-labelledby="music-heading">
          <h2 id="music-heading">소리</h2>
          <div className={css.sound} role="radiogroup" aria-label="소리">
            {CLIP_SOUNDS.map((option) => (
              <label key={option.key}>
                <input
                  type="radio"
                  name="clip-sound"
                  value={option.key}
                  checked={draft.sound === option.key}
                  disabled={locked || !editable}
                  onChange={() => setDraft({ ...draft, sound: option.key })}
                />
                <span>
                  {option.label}
                  <span className="hint">{option.summary}</span>
                </span>
              </label>
            ))}
          </div>
          {draft.sound !== "music" && !draft.scenes.some((s) => (clip.media ?? []).some((m) => m.id === s.media && m.kind === "video")) && (
            <p className="hint">현장 소리는 직접 찍은 영상 장면에서만 나와요. 지금 장면에는 영상이 없어요.</p>
          )}
          <h3 style={{ margin: "16px 0 4px" }}>음악</h3>
          <p className="card-sub">
            기본은 &apos;음악 없음&apos;이에요. 인스타·유튜브·네이버 앱에서 올릴 때 앱 안의 음악을 넣는 쪽이 저작권 걱정이 없어요. 내가 가진
            음악을 넣으려면 <Link href="/clips/music">음악</Link>에 먼저 올려요.
          </p>
          <select
            value={draft.music_id ?? ""}
            disabled={locked || !editable}
            aria-label="넣을 음악"
            onChange={(e) => setDraft({ ...draft, music_id: e.target.value ? Number(e.target.value) : null })}
          >
            <option value="">음악 없음</option>
            {(music ?? []).map((track) => (
              <option key={track.id} value={track.id}>
                {track.title}
              </option>
            ))}
            {draft.music_id !== null && music && !music.some((t) => t.id === draft.music_id) && (
              <option value={draft.music_id}>{clip.music_title || "고른 음악"}</option>
            )}
          </select>
        </section>
      )}

      {(clip.caption || clip.hashtags.length > 0 || (editable && hasScenes)) && (
        <section className="card" aria-labelledby="caption-heading">
          <h2 id="caption-heading">올릴 때 쓸 설명글</h2>
          {editable ? (
            <>
              <label htmlFor="clip-caption" style={{ marginTop: 0 }}>
                설명글 <span className="char-count">{draft.caption.length}/{CLIP_LIMITS.captionMax}</span>
              </label>
              <textarea
                id="clip-caption"
                rows={5}
                maxLength={CLIP_LIMITS.captionMax}
                value={draft.caption}
                disabled={locked}
                onChange={(e) => setDraft({ ...draft, caption: e.target.value })}
              />
              <label htmlFor="clip-hashtags">
                해시태그{" "}
                <span className={`char-count${clipHashtags(draft.hashtags).length >= CLIP_LIMITS.hashtagsMax ? " over" : ""}`}>
                  {clipHashtags(draft.hashtags).length}/{CLIP_LIMITS.hashtagsMax}개
                </span>
                <span className="hint">띄어 쓰거나 쉼표로 나눠요.</span>
              </label>
              <textarea
                id="clip-hashtags"
                rows={2}
                value={draft.hashtags}
                disabled={locked}
                onChange={(e) => setDraft({ ...draft, hashtags: e.target.value })}
              />
            </>
          ) : (
            <p style={{ whiteSpace: "pre-line", marginTop: 0 }}>{shareText}</p>
          )}
          <div className="actions">
            <button type="button" className="btn grow" disabled={!shareText || (dirty && editable)} onClick={() => copy("all", shareText)}>
              {copied === "all" ? "복사했어요" : "설명글+해시태그 복사"}
            </button>
            <button
              type="button"
              className="btn grow"
              disabled={!clip.hashtags.length || (dirty && editable)}
              onClick={() => copy("tags", clip.hashtags.map((t) => `#${t}`).join(" "))}
            >
              {copied === "tags" ? "복사했어요" : "해시태그만 복사"}
            </button>
          </div>
          {dirty && editable && <p className="hint">고친 설명글은 저장한 뒤 복사할 수 있어요.</p>}
        </section>
      )}

      {editable && (
        <section className="card" aria-labelledby="make-heading">
          <h2 id="make-heading">만들기</h2>
          {confirm === "script" ? (
            <div className="confirm">
              <p>대본을 다시 만들면 지금 장면·설명글·해시태그가 새 대본으로 바뀌어요{dirty ? "(저장하지 않은 수정도 사라져요)" : ""}. 할까요?</p>
              <div className="actions">
                <button type="button" className="btn primary grow" disabled={busy} onClick={makeScript}>
                  다시 만들기
                </button>
                <button type="button" className="btn grow" onClick={() => setConfirm(null)}>
                  그만두기
                </button>
              </div>
            </div>
          ) : (
            <div className="actions">
              <button
                type="button"
                className="btn grow"
                disabled={locked}
                onClick={() => (hasScenes || clip.scenes.length ? setConfirm("script") : makeScript())}
              >
                {clip.scenes.length ? "대본 다시 만들기" : "대본 만들기"}
              </button>
              <button type="button" className="btn primary grow" disabled={locked || !hasScenes || total > CLIP_LIMITS.totalMax || headlineOver} onClick={makeVideo}>
                {clip.video_url ? (dirty ? "저장하고 영상 다시 만들기" : "영상 다시 만들기") : dirty ? "저장하고 영상 만들기" : "영상 만들기"}
              </button>
            </div>
          )}
          <p className="hint" style={{ marginTop: 8 }}>
            대본은 회사 Claude 계정 한도를 써요. 영상은 서버가 만들어요(1080×1920, 30초 영상이면 1~3분).
          </p>
        </section>
      )}

      {!readOnly && !(clip.status === "scripting" || clip.status === "rendering") && (
        <section className="card" aria-labelledby="delete-heading">
          <h2 id="delete-heading">지우기</h2>
          {confirm === "delete" ? (
            <div className="confirm">
              <p>클립과 만든 영상을 지울까요? 글은 그대로 남아요.</p>
              <div className="actions">
                <button type="button" className="btn danger grow" disabled={busy} onClick={remove}>
                  지우기
                </button>
                <button type="button" className="btn grow" onClick={() => setConfirm(null)}>
                  그만두기
                </button>
              </div>
            </div>
          ) : (
            <div className="actions">
              <button type="button" className="btn danger grow" disabled={busy} onClick={() => setConfirm("delete")}>
                클립 지우기
              </button>
            </div>
          )}
        </section>
      )}

      {editable && dirty && (
        <div className="dock">
          <button type="button" className="btn" disabled={busy} onClick={() => setDraft(draftOf(clip))}>
            되돌리기
          </button>
          <button type="button" className="btn primary" disabled={busy || total > CLIP_LIMITS.totalMax || headlineOver} onClick={save}>
            {busy ? "저장 중…" : "저장"}
          </button>
        </div>
      )}
    </main>
  );
}
