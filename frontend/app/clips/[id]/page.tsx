"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import {
  MUSE_CANCEL_LABEL,
  MUSE_CANCEL_WHAT,
  MUSE_DELETE_LABEL,
  MuseNotes,
  MuseResultVideos,
  MuseVoiceCard,
  MuseStaleNotice,
  MuseStatusBadge,
  museDeleteKey,
  museDeleteWhat,
  splitResults,
  statusLine,
  useNow,
} from "@/components/MusePanel";
import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ConflictNote, DockBar } from "@/components/ui/DockBar";
import { StepNext } from "@/components/ui/StepNext";
import { VideoCard } from "@/components/ui/VideoCard";
import { WorkerNotice } from "@/components/WorkerNotice";
import {
  api,
  CLIP_CAPTIONS,
  CLIP_LIMITS,
  clipApi,
  clipHashtags,
  isClipWorking,
  isConflict,
  isNotFound,
  isVoiceWorking,
  type Clip,
  CLIP_SOUNDS,
  CLIP_STYLES,
  type ClipConcept,
  type ClipCaption,
  type ClipMaker,
  MUSE_CAPTION,
  type ClipMedia,
  type ClipMusic,
  type ClipScene,
  type ClipSound,
  type ClipStyle,
  type WorkerStatus,
} from "@/lib/api";
import {
  MUSE_APPROX,
  MUSE_ESTIMATE,
  MUSE_IDLE_POLL_MS,
  MUSE_NOTE_MAX,
  MUSE_NOT_CONNECTED,
  MUSE_OPEN_POLL_MS,
  MUSE_STATUS_LABEL,
  MUSE_VARIANT_LABEL,
  museApi,
  museOpen,
  type ClipWithVoice,
  museReceivedAt,
  museResultUrl,
  museSince,
  museStale,
  museTime,
} from "@/lib/api/muse";
import { applyLeft, LeftEdits, useLeftEdits } from "@/lib/draft";
import { usePolling } from "@/lib/poll";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import css from "../clips.module.css";
import { clipBadge, clipDeleteWhat, clipName, infoHeadline, isClipBusy, joinTopTitle, splitTopTitle, secondsLabel } from "../clipText";
import { MakerPicker, museBlockReason } from "../MakerPicker";
import { museProgress, sseobomProgress, type Progress } from "../progress";
import { StylePicker } from "../StylePicker";
import { CAPTION_DEFAULT, CaptionPicker } from "./CaptionPicker";
import { ClipError } from "./ClipError";
import { MediaPanel } from "./MediaPanel";
import { SceneEditor } from "./SceneEditor";
import { SharePanel } from "./SharePanel";
import { VoicePanel } from "./VoicePanel";

type Draft = {
  scenes: ClipScene[];
  caption: string;
  hashtags: string;
  music_id: number | null;
  style: ClipStyle;
  headline: string;
  sound: ClipSound;
  /** 자막 스타일(7단계). 효과 묶음은 화면에서 고르지 않는다('추가 4'). */
  captionLook: ClipCaption | "";
  /** 해설형 끝의 큰 '자세한 후기는 블로그에서' 카드(8단계 작은 안내를 12-12에 바꿈). */
  blogTag: boolean;
  /** 만들 곳(뮤즈 3단계). */
  maker: ClipMaker;
};

/** 자막 모양을 고르지 않았을 때의 값: 뮤즈는 손글씨, 써봄은 스타일 기본(서버와 같다). 고르기가 없는 스타일은 빈 값. */
const captionDefault = (style: ClipStyle, maker: ClipMaker): ClipCaption | "" =>
  CAPTION_DEFAULT[style] ? (maker === "muse" ? MUSE_CAPTION : CAPTION_DEFAULT[style]!) : "";

const draftOf = (clip: Clip): Draft => ({
  scenes: clip.scenes.map((s) => ({ ...s })),
  caption: clip.caption,
  hashtags: clip.hashtags.map((t) => `#${t}`).join(" "),
  music_id: clip.music_id,
  style: clip.style ?? "basic",
  headline: clip.headline ?? "",
  sound: clip.sound ?? "music",
  captionLook: clip.effects?.caption ?? "",
  blogTag: clip.effects?.blog_tag ?? true,
  maker: clip.maker ?? "sseobom",
});

const mediaWorking = (clip: Clip) =>
  (clip.media ?? []).some((m) => m.status === "queued" || m.status === "converting") || isVoiceWorking(clip.voice_status ?? "");

/**
 * 올린 소재를 넣을 장면(추가 5): 첫·마지막 장면은 두고, 글 사진을 쓰는 가운데 장면 중
 * 같은 사진을 두 번 쓰는 장면 → 첫 사진 장면 순. 넣을 곳이 없으면 -1(대본 다시 쓰기를 권한다).
 */
function slotFor(scenes: ClipScene[]): number {
  const middle = scenes.map((s, i) => ({ s, i })).filter(({ s, i }) => i > 0 && i < scenes.length - 1 && s.media == null);
  const repeated = middle.find(({ s }) => scenes.filter((o) => o.media == null && o.photo === s.photo).length > 1);
  return (repeated ?? middle[0])?.i ?? -1;
}

/**
 * 단계(docs/tasks/clips.md '화면 흐름'): 순서대로 가도 되고 건너뛰거나 돌아가도 된다. 주소 #edit 처럼 남긴다.
 * 7단계 '추가 3': 영상은 편집·목소리 뒤 마지막에 만든다(자동으로 만들지 않는다).
 */
const STEPS = [
  { id: "edit", label: "편집" },
  { id: "voice", label: "목소리" },
  { id: "video", label: "영상" },
  { id: "share", label: "올리기" },
] as const;
type Step = (typeof STEPS)[number]["id"];
const isStep = (value: string): value is Step => STEPS.some((s) => s.id === value);

/** 강조 표시(==)를 빼고 센 글자 수(서버와 같은 방식). */
const visibleLength = (text: string) => text.replaceAll("==", "").length;

const sameDraft = (a: Draft, b: Draft) =>
  JSON.stringify({ ...a, hashtags: clipHashtags(a.hashtags) }) === JSON.stringify({ ...b, hashtags: clipHashtags(b.hashtags) });

/** 남겨 둔 것에서 내가 고친 칸의 글(복사해 쓸 수 있게). */
function leftFields(value: Draft, orig: Draft): [string, string][] {
  const rows: [keyof Draft, string, () => string][] = [
    ["headline", "위 제목", () => value.headline],
    ["scenes", "장면 자막", () => value.scenes.map((s, i) => `${i + 1}. ${s.text} (${s.seconds}초)`).join("\n")],
    ["caption", "설명글", () => value.caption],
    ["hashtags", "해시태그", () => value.hashtags],
    ["style", "스타일", () => CLIP_STYLES.find((s) => s.key === value.style)?.label ?? value.style],
    ["captionLook", "자막 모양", () => CLIP_CAPTIONS.find((c) => c.key === value.captionLook)?.label ?? "기본"],
    ["blogTag", "끝의 블로그 안내", () => (value.blogTag ? "켬" : "끔")],
    ["sound", "소리", () => CLIP_SOUNDS.find((s) => s.key === value.sound)?.label ?? value.sound],
    ["music_id", "음악", () => (value.music_id === null ? "음악 없음" : "다른 음악을 골랐어요")],
    ["maker", "만들 곳", () => (value.maker === "muse" ? "뮤즈" : "써봄")],
  ];
  return rows
    .filter(([key]) => JSON.stringify(value[key]) !== JSON.stringify(orig[key]))
    .map(([, label, text]) => [label, text()]);
}

type Confirm = "script" | "feel" | "restyle" | null;

const sizeLabel = (bytes: number) => (bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)}MB` : `${Math.round(bytes / 1024)}KB`);
const SSEOBOM_DELETE_WHAT = "써봄 영상 파일이 지워져요. 장면표·목소리는 남아서 다시 만들 수 있어요.";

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
  const [reloadAsk, setReloadAsk] = useState(false);
  const [step, setStep] = useState<Step>("edit");
  /** 방금 올린 소재를 넣은 장면 번호(-1이면 넣을 곳이 없었음). */
  const draftRef = useRef<Draft | null>(null);
  draftRef.current = draft;
  const [placed, setPlaced] = useState<{ media: ClipMedia; scene: number } | null>(null);
  /** 뮤즈에게 남길 메모(선택). */
  const [museNote, setMuseNote] = useState("");
  /** 같은 글의 다른 클립 중 써봄 영상이 있는 것(뮤즈 결과와 나란히 비교). */
  const [sibling, setSibling] = useState<Clip | null>(null);

  useEffect(() => {
    const hash = window.location.hash.slice(1);
    if (isStep(hash)) setStep(hash);
  }, []);

  function go(next: Step) {
    setStep(next);
    window.history.replaceState(null, "", `#${next}`);
    window.scrollTo({ top: 0 });
  }

  const dirty = Boolean(clip && draft && !sameDraft(draft, draftOf(clip)));
  useLeaveGuard(dirty, "저장하지 않은 수정이 있어요. 나가도 이 기기에 임시로 남아서 다음에 이어서 고칠 수 있어요. 나갈까요?");

  /** 고치기 시작할 때의 서버: 저장의 덮어쓰기 방지 값과 고칠 수 있는 칸. */
  const base = useRef<{ at: string; values: Draft } | null>(null);
  const stash = useLeftEdits<Draft>({
    scope: "clip",
    id,
    ready: Boolean(clip?.can_edit && clip.post && !isClipWorking(clip.status)),
    server: clip ? draftOf(clip) : null,
    draft,
    orig: () => base.current?.values ?? null,
    same: sameDraft,
  });

  /**
   * keepDraft: 고치던 것이 있으면 둔다. 그때의 updated_at은 고칠 수 있는 칸이 그대로일 때(내 목소리 올리기 등)만
   * 새것으로 바꾼다. 다른 곳에서 글을 고쳤으면 옛 값이 남아 저장이 409가 된다.
   * 고치던 것은 렌더 때의 값이 아니라 지금 값으로 본다(올리기는 오래 걸려 그사이에도 고친다).
   */
  function accept(next: Clip, keepDraft = false) {
    setClip(next);
    const values = draftOf(next);
    const current = draftRef.current;
    if (keepDraft && current && base.current && !sameDraft(current, base.current.values)) {
      if (sameDraft(values, base.current.values)) base.current = { at: next.updated_at, values };
      return;
    }
    // 고치던 것을 덮는 것은 사람이 저장·버리기를 고른 길뿐이다(다시 읽기는 위에서 옮겨 둔다)
    if (current && base.current && !sameDraft(current, base.current.values)) stash.clear();
    base.current = { at: next.updated_at, values };
    draftRef.current = values;
    setDraft(values);
  }

  /** 남겨 둔 고침을 편집 칸에. 지금 고치던 것이 있으면 그것도 남긴다. */
  function resume(item: Parameters<typeof stash.drop>[0]) {
    stash.drop(item);
    if (dirty && draft && base.current) stash.keep(draft, base.current.values);
    base.current = { at: clip!.updated_at, values: draftOf(clip!) };
    setDraft(applyLeft(draftOf(clip!), item));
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
      // 고치던 내용이 있으면 덮지 않는다. 다른 곳에서 만들기를 시작했으면 칸은 바꾸되 고치던 것은 남겨 둔다
      const mine = draftRef.current;
      if (stillWorking && mine && base.current && !sameDraft(mine, base.current.values)) stash.keep(mine, base.current.values);
      accept(data, !stillWorking);
      return stillWorking || mediaWorking(data);
    },
    3000,
    { enabled: polling, key: id },
  );

  const canEdit = clip?.can_edit ?? false;
  const postId = clip?.post?.id ?? null;
  const isMuse = clip?.maker === "muse";
  useEffect(() => {
    if (!canEdit || !isMuse || postId === null) return;
    let cancelled = false;
    clipApi
      .list("mine")
      .then((list) => {
        if (!cancelled) setSibling(list.find((c) => c.id !== id && c.post_id === postId && c.video_url && c.maker !== "muse") ?? null);
      })
      .catch(() => {
        // 비교할 영상을 못 읽어도 화면은 그대로 쓴다
      });
    return () => {
      cancelled = true;
    };
  }, [canEdit, isMuse, postId, id]);

  // 뮤즈 상태 다시 읽기(12-14 점검 2번): 맡긴 동안(대기·만드는 중)은 30초, 끝난 뒤에도 60초마다(뮤즈가 결과를 바꿔 보내면 보이게),
  // 탭·창으로 돌아오면 바로. 고치던 장면표는 건드리지 않고 뮤즈 칸만 바꾼다.
  const voiceFields = clip as ClipWithVoice | null;
  const museInFlight = museOpen(clip?.muse) || museOpen(voiceFields?.muse_voice);
  const museKnown = Boolean(clip?.can_edit && (clip?.muse || clip?.muse_result || voiceFields?.muse_voice || voiceFields?.muse_voice_result));
  usePolling(
    async (live) => {
      const data = await clipApi.get(id);
      if (!live()) return false;
      const voice = data as ClipWithVoice;
      setClip((current) =>
        current
          ? ({
              ...current,
              muse: data.muse,
              muse_result: data.muse_result,
              muse_connected: data.muse_connected,
              muse_voice: voice.muse_voice,
              muse_voice_result: voice.muse_voice_result,
              muse_voice_last: voice.muse_voice_last,
              muse_voice_blocked: voice.muse_voice_blocked,
            } as Clip)
          : current,
      );
      return true;
    },
    museInFlight ? MUSE_OPEN_POLL_MS : MUSE_IDLE_POLL_MS,
    { enabled: museKnown && !polling && !busy, key: `muse-${id}` },
  );
  const now = useNow();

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
      setConflict("");
      return true;
    } catch (e) {
      if (isConflict(e)) setConflict((e as Error).message);
      else setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  const saveDraft = () => {
    const caption = draft!.captionLook;
    const effects = {
      ...(caption && caption !== (clip!.effects?.caption || captionDefault(clip!.style ?? "basic", clip!.maker)) ? { caption } : {}),
      ...(draft!.blogTag !== (clip!.effects?.blog_tag ?? true) ? { blog_tag: draft!.blogTag } : {}),
    };
    const sent = draft!;
    return clipApi.update(id, {
      base_updated_at: dirty && base.current ? base.current.at : clip!.updated_at,
      scenes: draft!.scenes.map((s) => ({ ...s, seconds: Number(s.seconds) })),
      caption: draft!.caption,
      hashtags: clipHashtags(draft!.hashtags),
      music_id: draft!.music_id,
      style: draft!.style,
      headline: draft!.headline,
      sound: draft!.sound,
      ...(draft!.maker !== clip!.maker ? { maker: draft!.maker } : {}),
      ...(Object.keys(effects).length ? { effects } : {}),
    }).then((saved) => {
      stash.saved(sent);
      return saved;
    });
  };

  // 소재를 올리거나 지워도 고치던 장면 표는 그대로 둔다
  const setMedia = (media: ClipMedia[]) => setClip((current) => (current ? { ...current, media } : current));

  const save = () => run(saveDraft);

  // 스타일·만들 곳을 바꾸면 자막 스타일도 그 기본으로(사용자가 고른 것이면 그대로). 뮤즈 기본은 손글씨
  function changeStyle(style: ClipStyle) {
    const d = draftRef.current!;
    const wasDefault = !d.captionLook || d.captionLook === captionDefault(d.style, d.maker);
    setDraft({ ...d, style, captionLook: wasDefault ? captionDefault(style, d.maker) : d.captionLook });
  }

  function changeMaker(maker: ClipMaker) {
    const d = draftRef.current!;
    const wasDefault = !d.captionLook || d.captionLook === captionDefault(d.style, d.maker);
    setDraft({ ...d, maker, captionLook: wasDefault ? captionDefault(d.style, maker) : d.captionLook });
  }

  // 대본 다시 쓰기는 편집 단계의 "대본 다시 쓰기" 카드 한 곳(확인을 거친다). 다른 곳에서는 그 카드로 보내기만 한다
  function toScriptCard() {
    if (step !== "edit") go("edit");
    setTimeout(() => document.getElementById("make-heading")?.scrollIntoView({ block: "center" }), 50);
  }

  // 추가 5: 올린 소재는 바로 장면에 넣는다(저장은 사용자가). 사용자가 고른 장면 소재는 건드리지 않는다.
  function placeMedia(...items: ClipMedia[]) {
    const current = draftRef.current; // 올리는 동안 고친 장면도 살린다(올리기는 오래 걸린다)
    if (!current || !clip?.can_edit || !items.length) return;
    let scenes = current.scenes;
    let index = -1;
    for (const item of items) {
      index = slotFor(scenes);
      if (index < 0) break;
      scenes = scenes.map((s, i) => (i === index ? { text: s.text, seconds: s.seconds, media: item.id, start: 0 } : s));
    }
    setDraft({ ...current, scenes });
    setPlaced({ media: items[items.length - 1], scene: index });
  }

  // 저장 안 된 수정이 있을 때 덮는 동작은 모두 saveUnsaved(true=저장하고 실행)로 부른다(편집 내용을 말없이 버리지 않는다)
  const scriptBase = async (saveFirst: boolean) => {
    if (!saveFirst) return clip!;
    const saved = await saveDraft();
    accept(saved);
    return saved;
  };

  const makeScript = (saveFirst = false) =>
    run(async () => {
      setConfirm(null);
      setPlaced(null);
      const base = await scriptBase(saveFirst);
      return clipApi.script(id, base.updated_at);
    });

  // [다른 느낌으로 대본 다시 쓰기](7단계 '추가 2'): AI가 처음 생각한 기획 중 아직 안 쓴 것 하나로 다시 쓴다.
  // 안 쓴 기획이 없으면 지금까지 본 것과 다른 기획 3개부터, 기획이 없는 예전 클립은 그냥 다시 쓴다.
  const scriptWith = (saveFirst: boolean, choice?: { concept: ClipConcept } | { avoid: string[] }) =>
    run(async () => {
      setConfirm(null);
      setPlaced(null);
      const base = await scriptBase(saveFirst);
      return clipApi.script(id, base.updated_at, choice);
    });

  function otherFeel(saveFirst = false) {
    const concepts = clip!.plan?.concepts ?? [];
    if (!concepts.length) return scriptWith(saveFirst);
    const chosen = Math.min(Math.max(clip!.plan.chosen ?? 0, 0), concepts.length - 1);
    const unused = concepts.find((_, index) => index !== chosen);
    return scriptWith(saveFirst, unused ? { concept: unused } : { avoid: clip!.plan.seen ?? concepts.map((c) => c.title) });
  }

  // 스타일을 바꾼 뒤 '이 스타일에 맞게 대본 다시 만들기': 고친 내용(스타일 포함)을 저장하고 대본을 맡긴다
  // 저장하고 실행(기본): 스타일을 포함한 수정을 저장하고 맡긴다. 버리고 실행: 수정(스타일 포함)을 버리고 저장된 스타일로 맡긴다
  const restyleScript = (saveFirst = true) =>
    run(async () => {
      setConfirm(null);
      const base = await scriptBase(saveFirst);
      return clipApi.script(id, base.updated_at);
    });

  const makeVideo = () =>
    run(async () => {
      const base = dirty ? await saveDraft() : clip!;
      if (dirty) accept(base);
      return clipApi.render(id, base.updated_at);
    });

  // [뮤즈에게 맡기기]: 고친 내용이 있으면 저장한 뒤 지금 장면표·디자인을 굳혀 보낸다
  const entrustMuse = () =>
    run(async () => {
      const base = dirty ? await saveDraft() : clip!;
      if (dirty) accept(base);
      const next = await clipApi.entrust(id, base.updated_at, museNote.trim());
      setMuseNote("");
      return next;
    });

  const cancelMuse = () =>
    run(async () => {
      await museApi.cancel(clip!.muse!.id);
      accept(await clipApi.get(id), true);
    });

  // 오래 걸리는 요청(점검 3번): 만드는 중인 요청을 취소하고 지금 장면표로 새로 맡긴다(대기 중이면 서버가 취소하고 새로 낸다)
  const cancelAndEntrust = () =>
    run(async () => {
      const base = dirty ? await saveDraft() : clip!;
      if (dirty) accept(base);
      let cancelled = false;
      if (clip!.muse?.status === "taken") {
        await museApi.cancel(clip!.muse.id);
        cancelled = true;
      }
      let next: Clip;
      try {
        next = await clipApi.entrust(id, base.updated_at, museNote.trim());
      } catch (e) {
        if (!cancelled) throw e;
        // 취소만 되고 새 요청이 안 생긴 반쪽 상태(검토 2번): 화면을 '취소됨'으로 맞추고 분명히 알린다(고치던 장면표는 그대로)
        try {
          accept(await clipApi.get(id), true);
        } catch {
          // 다시 읽기를 못 해도 아래 안내는 보인다
        }
        throw new Error(`앞 요청은 취소됐지만 새로 맡기지 못했어요(${(e as Error).message}). 고친 뒤 [뮤즈에게 맡기기]로 다시 맡겨 주세요.`);
      }
      setMuseNote("");
      return next;
    });

  // 써봄 영상만 지우기·뮤즈 영상 지우기: 고치던 장면 표는 그대로 둔다(덮어쓰기 방지 값만 새로)
  const removeVideo = () =>
    run(async () => {
      accept(await clipApi.removeVideo(id), true);
    });

  // 확인 창을 열 때 보이던 요청 id만 지운다(검토 1번). 창이 열린 동안 다시 읽기로 대상이 바뀌면 확인 창은 닫힌다(아래 museDeleteKey).
  const removeMuse = (requestId: number) =>
    run(async () => {
      await museApi.remove(requestId);
      accept(await clipApi.get(id), true);
    });

  const cancel = () => run(() => clipApi.cancel(id));

  const remove = () =>
    run(async () => {
      await clipApi.remove(id);
      router.replace("/clips");
    });

  async function reload() {
    setReloadAsk(false);
    setConflict("");
    setError("");
    try {
      accept(await clipApi.get(id));
    } catch (e) {
      setError((e as Error).message);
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
  /** 직접 찍은 영상을 쓰는 장면이 있는가(있을 때만 현장 소리를 고른다). */
  const hasVideoScene = draft.scenes.some((s) => (clip.media ?? []).some((m) => m.id === s.media && m.kind === "video"));
  /** 영상 장면이 없는데 sound=live로 저장된 예전 클립: 음악이 안 들어가니 소리 고르기를 다시 보여 준다 */
  const liveWithoutVideo = !hasVideoScene && draft.sound === "live";
  const showSound = hasVideoScene || liveWithoutVideo;
  const total = draft.scenes.reduce((sum, s) => sum + (Number(s.seconds) || 0), 0);
  const styleChanged = draft.style !== (clip.style ?? "basic");
  const top = splitTopTitle(draft.headline);
  const topBigLength = top.big.replaceAll("\n", "").length;
  const headlineOver =
    draft.style === "info"
      ? visibleLength(infoHeadline(draft.headline)) > CLIP_LIMITS.headlineMax
      : draft.style === "shorts" || draft.style === "story"
        ? top.small.length > CLIP_LIMITS.topSmallMax || topBigLength > CLIP_LIMITS.topBigMax
        : false;
  const converting = (clip.media ?? []).filter((m) => m.status === "queued" || m.status === "converting").length;
  const shareText = [clip.share_text, clip.hashtags.map((t) => `#${t}`).join(" ")].filter(Boolean).join("\n\n");
  const unused = (clip.media ?? []).filter((m) => m.status !== "failed" && !draft.scenes.some((s) => s.media === m.id));
  /** 올린 소재가 장면에 없을 때 안내. 다시 쓰기는 "대본 다시 쓰기" 카드 한 곳이라 여기서는 그 카드로 보내기만(link). */
  const unusedNotice = (link: boolean) =>
    editable && unused.length > 0 ? (
      <div className="notice warn" role="note">
        <p style={{ margin: 0 }}>
          올린 영상·사진 {unused.length}개가 아직 장면에 없어서 영상에 안 들어가요.
          {link && (
            <>
              {" "}
              대본을 다시 쓰면 메모를 보고 알맞은 장면에 넣어요.{" "}
              <button type="button" className="link-btn" onClick={toScriptCard}>
                대본 다시 쓰기로
              </button>
            </>
          )}
        </p>
        <div className="actions">
          <Button small disabled={locked} onClick={() => placeMedia(...unused)}>
            장면에 넣기
          </Button>
        </div>
      </div>
    ) : null;
  const canRender = !locked && hasScenes && total <= CLIP_LIMITS.totalMax && !headlineOver;
  const renderLabel = clip.video_url ? (dirty ? "저장하고 영상 다시 만들기" : "영상 다시 만들기") : dirty ? "저장하고 영상 만들기" : "영상 만들기";
  const museBlocked = museBlockReason({ postStatus: clip.post?.status, style: draft.style, connected: clip.muse_connected });
  const museState = museProgress(clip);
  const museWorking = museOpen(clip.muse);
  // 진행 상태(써봄·뮤즈 같은 자리·같은 말투): 지금 대기·만드는 중인 쪽
  const sseobomState = sseobomProgress(clip);
  const active: Progress | null =
    clip.maker === "muse"
      ? museWorking
        ? museState
        : null
      : sseobomState && (sseobomState.label === "대기" || sseobomState.label === "만드는 중")
        ? sseobomState
        : null;
  /** 취소하고 다시 맡기기에 필요한 조건(canEntrust와 같은 검사). 못 맡길 장면표면 취소만 되는 반쪽 상태를 막으려고 버튼을 숨긴다. */
  const canReentrust = hasScenes && total <= CLIP_LIMITS.totalMax && !headlineOver && !museBlocked;
  const canEntrust = !locked && hasScenes && total <= CLIP_LIMITS.totalMax && !headlineOver && !museBlocked && clip.muse?.status !== "taken";
  const entrustLabel =
    clip.muse?.status === "taken"
      ? "뮤즈가 만드는 중이에요"
      : `${dirty ? "저장하고 " : ""}${clip.muse?.status === "waiting" ? "새 장면표로 다시 맡기기" : clip.muse && clip.muse.status !== "cancelled" ? "다시 맡기기" : "뮤즈에게 맡기기"}`;
  /** 뮤즈 모드에서 결과가 오기 전에는 올리기 탭을 흐리게(영상이 없으니 올릴 곳별 설명도 없다). */
  const shareWaiting = draft.maker === "muse" && !clip.muse?.results.length;
  /** 뮤즈 영상 카드에 보일 요청: 결과가 있는 가장 최근 것(예전 서버면 최근 요청에 결과가 있을 때). */
  const museShown = clip.muse_result ?? (clip.muse?.results.length ? clip.muse : null);
  const museSplit = museShown ? splitResults(museShown) : { main: [], legacy: [] };
  const museVideo = museSplit.main[0] ?? museSplit.legacy[0] ?? null;
  const museLegacy = museSplit.legacy.filter((r) => r !== museVideo);
  /** 보이는 영상과 다른, 진행 중인 새 요청(다시 맡긴 뒤). 지우기·안내에서 둘을 나눠 말한다(점검 4번). */
  const museNewer = museShown && clip.muse && clip.muse.id !== museShown.id && museWorking ? clip.muse : null;
  const museStuck = museStale(clip.muse, now);
  const captionLabel = CLIP_CAPTIONS.find((c) => c.key === (draft.captionLook || captionDefault(draft.style, draft.maker)))?.label;
  const videoSummary = [
    `장면 ${draft.scenes.length}개`,
    secondsLabel(total),
    draft.style === "story"
      ? clip.voice_status === "ready"
        ? draft.maker === "muse"
          ? "내 목소리"
          : "목소리 있음"
        : draft.maker === "muse"
          ? "목소리: 뮤즈가 입힘"
          : "목소리 없음"
      : "",
    captionLabel ? `자막 ${captionLabel}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  /** 맡기기(영상) 탭에서 크게 보일 쪽(12-20): 고른 만들 곳. 뮤즈 카드를 못 보는 다른 사람 클립은 써봄 카드. */
  const primary: ClipMaker = clip.can_edit ? draft.maker : "sseobom";
  const primaryVideo = primary === "muse" ? Boolean(museVideo) : Boolean(clip.video_url) && !rendering;
  // 다음 단계: 편집 → 목소리(해설형만) → 영상 만들기 → 올리기(고른 쪽 영상이 있을 때)
  const next: { id: Step; label: string } | null =
    step === "edit"
      ? draft.style === "story"
        ? { id: "voice", label: "목소리" }
        : { id: "video", label: draft.maker === "muse" ? "맡기기" : "영상" }
      : step === "voice"
        ? {
            id: "video",
            label:
              draft.maker === "muse"
                ? "맡기기"
                : draft.style === "story" && clip.voice_status !== "ready"
                  ? "목소리 없이 영상"
                  : "영상",
          }
        : step === "video" && primaryVideo
          ? { id: "share", label: "올리기" }
          : null;
  /** [다음: …]은 그 탭 마지막 작업 카드의 맨 아래 줄(docs/ui-rules.md "자리"). 저장 안 된 수정이 있으면 아래 고정 바가 먼저라 숨긴다 */
  const nextButton =
    next && !(editable && dirty) && !(step === "edit" && (working || !hasScenes)) ? (
      <StepNext label={next.label} primary={step === "voice" && draft.maker === "muse"} onClick={() => go(next.id)} />
    ) : null;

  /* 써봄 영상·뮤즈 영상 카드(맡기기 탭). 같은 모양·같은 안 순서(보기 · 내려받기 · 지우기, 주 버튼은 고른 쪽 카드에만) */
  const sseobomCard = (
    <VideoCard
      id="sseobom-video-heading"
      title="써봄 영상"
      folded={primary !== "sseobom"}
      foldNote={
        rendering ? (
          "만드는 중이에요"
        ) : (
          <>
            만들 곳을 바꾸면 만들 수 있어요
            {sibling && (
              <>
                {" "}
                · 같은 글로 만든 써봄 영상은 <Link href={`/clips/${sibling.id}#video`}>그 클립</Link>에 있어요
              </>
            )}
          </>
        )
      }
      src={clip.video_url}
      meta={clip.video_url ? `${secondsLabel(clip.video_seconds)} · ${sizeLabel(clip.video_bytes)}` : undefined}
      downloadHref={clip.video_url ? clipApi.downloadUrl(clip.id) : undefined}
      status={
        clip.video_url && rendering ? (
          <p className="notice">예전 영상이에요. 새 영상을 만드는 중이고, 끝나면 이 자리가 바뀌어요. 그 전에는 이 영상을 보고 내려받을 수 있어요.</p>
        ) : clip.video_url && clip.video_stale ? (
          <p className="notice warn">고친 내용이 아직 영상에 없어요. 다시 만들면 들어가요.</p>
        ) : undefined
      }
      remove={
        editable && clip.video_url ? (
          <ConfirmButton label="써봄 영상 지우기" what={SSEOBOM_DELETE_WHAT} disabled={locked} onConfirm={removeVideo} onError={setError} />
        ) : undefined
      }
      empty={
        rendering ? (
          <p className="hint">만드는 중이에요. 다 되면 여기에 나와요.</p>
        ) : !clip.can_edit ? undefined : (
          <p className="card-sub">
            {hasScenes ? videoSummary : scripting ? "AI가 대본을 쓰고 있어요. 끝나면 만들 수 있어요." : "장면이 없어요. 편집에서 대본을 먼저 만들어 주세요."}
          </p>
        )
      }
    >
      {draft.maker === "sseobom" && editable && !rendering && (
        <>
          {unusedNotice(true)}
          {hasScenes && (!clip.video_url || clip.video_stale || dirty) && (
            <div className="actions">
              <Button kind="primary" disabled={!canRender} onClick={makeVideo}>
                {renderLabel}
              </Button>
            </div>
          )}
          {!hasScenes && !scripting && (
            <div className="actions">
              <Button onClick={() => go("edit")}>편집으로</Button>
            </div>
          )}
        </>
      )}
      {primary === "sseobom" && nextButton}
    </VideoCard>
  );
  const museVoiceCard = clip.can_edit && draft.maker === "sseobom" && (
    <MuseVoiceCard
      clip={clip as ClipWithVoice}
      now={now}
      busy={busy}
      blockedNote={dirty ? "저장하지 않은 고침이 있어요. 저장한 뒤 맡겨 주세요." : undefined}
      onClip={(next) => accept(next, true)}
      onError={setError}
    />
  );
  const museCard = clip.can_edit && (
    <VideoCard
      id="muse-video-heading"
      title="뮤즈 영상"
      folded={primary !== "muse"}
      foldNote="만들 곳을 바꾸면 맡길 수 있어요"
      src={museVideo ? museResultUrl(museVideo) : ""}
      aspect={museVideo?.width && museVideo.height ? `${museVideo.width} / ${museVideo.height}` : undefined}
      meta={museVideo ? `${MUSE_VARIANT_LABEL[museVideo.variant]} · ${secondsLabel(museVideo.seconds)} · ${sizeLabel(museVideo.size_bytes)}` : undefined}
      downloadHref={museVideo ? museResultUrl(museVideo, true) : undefined}
      status={
        museShown ? (
          <>
            <p className="card-sub">
              <MuseStatusBadge request={museShown} /> {museNewer ? "보이는 영상: " : ""}
              {statusLine(museShown, now)}
            </p>
            {museNewer ? (
              <p className="hint" role="status" style={{ margin: "0 0 8px" }}>
                {museTime(museSince(museNewer))}에 새로 맡긴 요청은 {MUSE_STATUS_LABEL[museNewer.status]}이에요. 새 영상이 오면 이
                자리에 바뀌어 보여요.
              </p>
            ) : museOpen(museShown) && museShown.results.length > 0 ? (
              <p className="hint" role="status" style={{ margin: "0 0 8px" }}>
                보이는 영상은 {museTime(museReceivedAt(museShown))}에 받은 지난 영상이에요. 새 영상이 오면 바뀌어 보여요.
              </p>
            ) : null}
          </>
        ) : undefined
      }
      remove={
        museShown && editable ? (
          <ConfirmButton
            key={museDeleteKey(museShown, clip.muse)}
            label={MUSE_DELETE_LABEL}
            what={museDeleteWhat(museShown, clip.muse)}
            disabled={locked}
            onConfirm={() => removeMuse(museShown.id)}
            onError={setError}
          />
        ) : undefined
      }
      empty={
        museState && !museWorking && clip.muse?.status === "cancelled" ? (
          <ProgressLine progress={museState} />
        ) : undefined
      }
    >
      {museShown?.notes && <MuseNotes notes={museShown.notes} />}
      {museShown && museLegacy.length > 0 && (
        <details style={{ marginTop: 8 }}>
          <summary className="muted small">예전 자막 없는 판 ({museLegacy.length}개)</summary>
          <MuseResultVideos request={{ results: museLegacy, subs_only: false }} />
        </details>
      )}
      {draft.maker === "muse" && editable && (
        <>
          {hasScenes ? (
            <p className="card-sub" style={{ marginTop: 12 }}>
              {videoSummary} · 지금 장면표·자막 모양·글꼴을 그대로 보내요. {MUSE_ESTIMATE}
            </p>
          ) : (
            <p className="card-sub">{scripting ? "AI가 대본을 쓰고 있어요. 끝나면 맡길 수 있어요." : "장면이 없어요. 편집에서 대본을 먼저 만들어 주세요."}</p>
          )}
          {hasScenes && (
            <p className="hint" style={{ margin: "0 0 8px" }}>
              사진은 얼굴 가림을 켠 것만 가려져요(끈 사진은 그대로 나가요).
            </p>
          )}
          {museBlocked && (
            <p className="notice warn" role="note">
              {museBlocked}
              {museBlocked === MUSE_NOT_CONNECTED && (
                <>
                  {" "}
                  <Link href="/account">계정 관리로</Link>
                </>
              )}
            </p>
          )}
          {unusedNotice(true)}
          {hasScenes && !museBlocked && !museWorking && (
            <>
              <label htmlFor="muse-note">
                뮤즈에게 남길 메모 <span className="hint">선택, {MUSE_NOTE_MAX}자까지</span>
              </label>
              <textarea id="muse-note" rows={2} maxLength={MUSE_NOTE_MAX} value={museNote} disabled={locked} onChange={(e) => setMuseNote(e.target.value)} />
            </>
          )}
          <div className="actions">
            {hasScenes && clip.muse?.status === "waiting" ? (
              // 대기 중에 다시 맡기면 앞 요청이 취소된다: 무엇이 취소되는지 확인을 거친다(점검 4번)
              <ConfirmButton
                tone="cancel"
                label={entrustLabel}
                what={`${museTime(museSince(clip.muse))}에 맡긴 대기 중 요청을 취소하고, 지금 장면표로 새로 맡겨요.${museShown ? " 이미 받은 뮤즈 영상은 그대로예요." : ""}`}
                disabled={!canEntrust}
                onConfirm={entrustMuse}
              />
            ) : hasScenes ? (
              <Button kind="primary" disabled={!canEntrust} onClick={entrustMuse}>
                {entrustLabel}
              </Button>
            ) : (
              <Button onClick={() => go("edit")}>편집으로</Button>
            )}
          </div>
        </>
      )}
      {primary === "muse" && nextButton}
    </VideoCard>
  );

  return (
    <main>
      <Link href="/clips" className="back">
        {readOnly ? "다른 사람 클립" : "클립"}
      </Link>
      <div className="status-strip">
        {clip.maker === "muse" && museState ? (
          <span className={`badge ${museState.badge}`}>뮤즈 {museState.label}</span>
        ) : (
          <span className={`badge ${clipBadge(clip)}`}>{clip.status_label}</span>
        )}
        <span>{clip.style_label || "기본"}</span>
        <span className="badge">{clip.maker === "muse" ? "뮤즈" : "써봄"}</span>
        {clip.video_url && !clip.video_stale ? (
          <span>{secondsLabel(clip.video_seconds)}</span>
        ) : (
          hasScenes && <span>{secondsLabel(total)}</span>
        )}
        {clip.voice_status === "ready" && <span>목소리 있음</span>}
        {dirty && <span>저장 안 됨</span>}
      </div>
      <h1 style={{ margin: "0 0 8px" }}>{clipName(clip)}</h1>

      <div className="tabs" role="tablist" aria-label="클립 만들기 단계">
        {STEPS.map((s) => (
          <button
            key={s.id}
            type="button"
            role="tab"
            className="tab"
            style={s.id === "share" && shareWaiting ? { opacity: 0.5 } : undefined}
            aria-selected={step === s.id}
            onClick={() => go(s.id)}
          >
            {s.id === "video" && draft.maker === "muse" ? "맡기기" : s.label}
            {s.id === "video" && clip.video_url && !clip.video_stale && <span className="count">✓</span>}
            {s.id === "voice" && clip.voice_status === "ready" && <span className="count">✓</span>}
          </button>
        ))}
      </div>

      {readOnly && (
        <p className="notice" role="note">
          {clip.owner?.display_name ? `${clip.owner.display_name}님이 만든 클립이에요.` : "다른 사람이 만든 클립이에요."} 보기와 내려받기, 복사만
          할 수 있어요.
        </p>
      )}
      {!clip.post && <p className="notice warn">글이 지워져서 대본이나 영상을 새로 만들 수 없어요. 지금 영상은 내려받을 수 있어요.</p>}
      {conflict && (
        <div className="notice warn">
          <p>{conflict}</p>
          <div className="actions">
            {!reloadAsk && (
              <Button kind="primary" onClick={() => (dirty ? setReloadAsk(true) : reload())}>
                새로 불러오기
              </Button>
            )}
          </div>
          {reloadAsk && (
            <UnsavedChoice
              text="저장하지 않은 수정이 있어요. 새로 불러오면 고친 내용이 사라져요. 다른 곳에서 먼저 고쳐서 지금은 저장할 수 없어요."
              discardLabel="버리고 새로 불러오기"
              busy={busy}
              onDiscard={reload}
              onCancel={() => setReloadAsk(false)}
            />
          )}
        </div>
      )}
      {editable && draft && (
        <LeftEdits
          items={stash.left}
          server={draftOf(clip)}
          same={sameDraft}
          fields={leftFields}
          onResume={resume}
          onDrop={stash.drop}
          disabled={locked}
        />
      )}
      {clip.error && !working && <ClipError text={clip.error} tone={clip.status === "failed" ? "error" : "warn"} />}

      {step === "video" && (
        <>
          {active && (
            <section className="card" aria-live="polite" aria-labelledby="progress-heading">
              <h2 id="progress-heading">
                {active.maker === "뮤즈" ? "뮤즈가 영상을 만들고 있어요" : "영상을 만들고 있어요"}
              </h2>
              <ProgressLine progress={active} />
              {active.maker === "뮤즈" && clip.muse && <p className="hint" style={{ margin: "0 0 8px" }}>{statusLine(clip.muse, now)}</p>}
              {active.maker === "뮤즈" && <MuseStaleNotice request={clip.muse} now={now} />}
              {active.maker === "써봄" && <WorkerNotice worker={worker} />}
              {!readOnly && (
                <div className="actions">
                  {active.maker === "뮤즈" ? (
                    <>
                      <ConfirmButton tone="cancel" label={MUSE_CANCEL_LABEL} what={MUSE_CANCEL_WHAT} disabled={busy} onConfirm={cancelMuse} />
                      {museStuck && editable && canReentrust && (
                        <ConfirmButton
                          tone="cancel"
                          label={`${dirty ? "저장하고 " : ""}취소하고 다시 맡기기`}
                          what={`${museTime(museSince(clip.muse!))}에 ${clip.muse!.status === "taken" ? "뮤즈가 가져간" : "맡긴"} 요청(${MUSE_STATUS_LABEL[clip.muse!.status]})을 취소하고, 지금 장면표로 새로 맡겨요. 이미 받은 뮤즈 영상은 그대로예요.`}
                          disabled={busy || locked}
                          onConfirm={cancelAndEntrust}
                        />
                      )}
                    </>
                  ) : (
                    <Button disabled={busy} onClick={cancel}>
                      멈추기
                    </Button>
                  )}
                </div>
              )}
            </section>
          )}

          {editable && (
            <section className="card" aria-labelledby="maker-heading">
              <h2 id="maker-heading">만들 곳</h2>
              <p className="card-sub">써봄이나 뮤즈 중 하나만 만들면 돼요.</p>
              <MakerPicker value={draft.maker} onChange={changeMaker} disabled={locked} museBlocked={museBlocked} />
              {draft.maker !== clip.maker && <p className="hint">바꾼 만들 곳은 저장하거나 그 카드의 버튼을 누르면 남아요.</p>}
            </section>
          )}

          {/* 써봄 영상·뮤즈 영상(12-20): 고른 만들 곳 카드만 크게(주 버튼 포함) 먼저, 다른 쪽은 접힌 한 줄로 아래에.
              다른 쪽에 영상이 있으면 펼쳐서 보기·내려받기·지우기를 할 수 있다(docs/ui-rules.md "자리") */}
          {primary === "sseobom" ? (
            <>
              {sseobomCard}
              {museVoiceCard}
              {museCard}
            </>
          ) : (
            <>
              {museCard}
              {sseobomCard}
            </>
          )}
        </>
      )}

      {step === "edit" && (
        <>
          {(scripting || (converting > 0 && !rendering)) && (
            <section className="card" aria-live="polite">
              <h2>{scripting ? "AI가 대본을 쓰고 있어요" : "올린 영상을 다듬고 있어요"}</h2>
              <p className="card-sub">
                {converting
                  ? `올린 영상·사진 ${converting}개를 다듬는 중이에요. ${scripting ? "끝나면 대본을 써요. " : ""}다른 화면에 가도 계속돼요.`
                  : clip.status === "script_queued"
                    ? "차례를 기다리고 있어요. 앞의 작업이 끝나면 바로 시작해요."
                    : "보통 1~3분 걸려요. 다른 화면에 가도 계속 써요. 다 쓰면 여기에 장면이 나와요."}
              </p>
              <WorkerNotice worker={worker} />
              {!readOnly && scripting && (
                <div className="actions">
                  <button type="button" className="btn grow" disabled={busy} onClick={cancel}>
                    멈추기
                  </button>
                </div>
              )}
            </section>
          )}
          {rendering && (
            <p className="notice" role="status">
              영상을 만드는 중이라 지금은 고칠 수 없어요. <button type="button" className="btn small" onClick={() => go("video")}>영상 보기</button>
            </p>
          )}
          {!hasScenes && !working && editable && (
            <section className="card">
              <h2>대본부터 만들어요</h2>
              <p className="card-sub">AI가 글을 읽고 장면별 대본을 써요. 영상은 편집을 마친 뒤 마지막에 만들어요.</p>
              <div className="actions">
                <button
                  type="button"
                  className="btn primary grow"
                  disabled={locked}
                  onClick={() => {
                    if (!dirty) return makeScript();
                    setConfirm("script");
                    toScriptCard();
                  }}
                >
                  대본 만들기
                </button>
              </div>
            </section>
          )}

          {editable && (
            <details className="card" open={styleChanged}>
              <summary>
                <strong>스타일</strong> <span className="muted">· {CLIP_STYLES.find((s) => s.key === draft.style)?.label ?? "기본"}</span>
              </summary>
              <div style={{ marginTop: 12 }}>
                <StylePicker value={draft.style} disabled={locked} onChange={changeStyle} />
              </div>
              {styleChanged && clip.scenes.length > 0 && (
                <div className="confirm" style={{ marginTop: 12 }}>
                  <p>대본도 이 스타일에 맞게 다시 쓸까요? 지금 장면·설명글은 새 대본으로 바뀌어요. 저장하지 않은 수정이 있어요.</p>
                  <UnsavedButtons
                    saveLabel="저장하고 대본 다시 쓰기"
                    discardLabel="버리고 대본 다시 쓰기"
                    cancelLabel="스타일 되돌리기"
                    busy={busy}
                    onSave={() => restyleScript(true)}
                    onDiscard={() => restyleScript(false)}
                    onCancel={() => setDraft({ ...draft, style: clip.style ?? "basic" })}
                  />
                </div>
              )}
              {draft.style === "info" && (
                <>
                  <label htmlFor="clip-headline">
                    위 제목{" "}
                    <span className={`char-count${headlineOver ? " over" : ""}`}>
                      {visibleLength(infoHeadline(draft.headline))}/{CLIP_LIMITS.headlineMax}
                    </span>
                    <span className="hint">영상 내내 위에 고정돼요. 비우면 가게 이름. ==낱말== 처럼 감싸면 노란색이에요.</span>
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
              {(draft.style === "shorts" || draft.style === "story") && (
                <>
                  <label htmlFor="clip-top-small">
                    위 제목 · 작은 줄{" "}
                    <span className={`char-count${top.small.length > CLIP_LIMITS.topSmallMax ? " over" : ""}`}>
                      {top.small.length}/{CLIP_LIMITS.topSmallMax}
                    </span>
                    <span className="hint">둘 다 비우면 위 제목 없이 만들어요.</span>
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
                    <span className="hint">두 줄까지.</span>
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
            </details>
          )}


          {editable && CAPTION_DEFAULT[draft.style] && (
            <CaptionPicker
              value={draft.captionLook || captionDefault(draft.style, draft.maker)}
              disabled={locked}
              onChange={(captionLook) => setDraft({ ...draft, captionLook })}
              blogTag={draft.style === "story" ? draft.blogTag : undefined}
              onBlogTag={(blogTag) => setDraft({ ...draft, blogTag })}
            />
          )}

          {(hasScenes || editable) && !scripting && (
            <section className="card" aria-labelledby="scenes-heading">
              <h2 id="scenes-heading">장면</h2>
              {!hasScenes && <p className="card-sub">아직 장면이 없어요. 대본을 만들거나 장면을 더해 주세요.</p>}
              {hasScenes && draft.style === "story" && clip.voice_status === "ready" && (
                <p className="card-sub">목소리를 올려서 장면 길이는 목소리에 맞춰져요. 자막 글자는 그대로 쓰여요.</p>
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

          {(clip.can_edit ? Boolean(clip.post) : (clip.media ?? []).length > 0) && (
            <MediaPanel clip={clip} canEdit={clip.can_edit && Boolean(clip.post)} onChange={setMedia} onUploaded={(item) => placeMedia(item)} />
          )}
          {placed && editable && (
            <div className="notice" role="status">
              <p style={{ margin: 0 }}>
                {placed.scene >= 0
                  ? `${placed.scene + 1}번째 장면에 넣었어요. 저장하고 영상을 다시 만들면 들어가요.`
                  : "넣을 장면이 없어요. 대본을 다시 쓰면 메모를 보고 알맞은 장면에 넣어요."}
              </p>
              <div className="actions">
                {placed.scene < 0 && (
                  <Button small onClick={toScriptCard}>
                    대본 다시 쓰기로
                  </Button>
                )}
                <Button small onClick={() => setPlaced(null)}>
                  닫기
                </Button>
              </div>
            </div>
          )}

          {/* 소리·음악(12-20): 직접 찍은 영상 장면이 있을 때만 현장 소리 고르기. 사진만이면 '음악' 고르기만(저장된 sound 값은 그대로) */}
          {!readOnly && clip.post && (
            <section className="card" aria-labelledby="music-heading">
              <h2 id="music-heading">
                {showSound ? "소리·음악" : "음악"} {draft.maker === "muse" && <span className={css.approx}>{MUSE_APPROX}</span>}
              </h2>
              {liveWithoutVideo && (
                <p className="hint" role="alert">
                  현장 소리만으로 되어 있어 음악이 안 들어가요. 아래에서 소리를 바꿔 주세요.
                </p>
              )}
              {showSound && (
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
              )}
              {/* 사진만일 때는 제목이 곧 '음악'이라 칸 이름은 화면 읽기용으로만 */}
              <label htmlFor="clip-music" className={showSound ? undefined : "sr-only"}>
                음악 {draft.maker === "muse" && <span className={css.approx}>{MUSE_APPROX}</span>}
              </label>
              <p className="hint" style={{ margin: showSound ? "4px 0 0" : 0 }}>
                앱에서 올릴 때 앱 음악을 넣는 쪽이 저작권 걱정이 없어요. 내 음악은 <Link href="/clips/music">음악</Link>에 먼저 올려요.
              </p>
              <select
                id="clip-music"
                value={draft.music_id ?? ""}
                disabled={locked || !editable}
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

          {!editable && nextButton && <section className="card">{nextButton}</section>}
          {editable && (
            <section className="card" aria-labelledby="make-heading">
              <h2 id="make-heading">대본 다시 쓰기</h2>
              {confirm !== "script" && confirm !== "feel" && unusedNotice(false)}
              {confirm === "script" || confirm === "feel" ? (
                <div className="confirm">
                  <p>
                    대본을 다시 쓰면 지금 장면·설명글·해시태그가 바뀌어요.
                    {dirty ? " 저장하지 않은 수정이 있어요. 저장하고 쓸지, 버리고 쓸지 골라 주세요." : " 할까요?"}
                  </p>
                  {dirty ? (
                    <UnsavedButtons
                      saveLabel="저장하고 다시 쓰기"
                      discardLabel="버리고 다시 쓰기"
                      busy={busy}
                      onSave={() => (confirm === "feel" ? otherFeel(true) : makeScript(true))}
                      onDiscard={() => (confirm === "feel" ? otherFeel(false) : makeScript(false))}
                      onCancel={() => setConfirm(null)}
                    />
                  ) : (
                    <div className="actions">
                      <button type="button" className="btn primary grow" disabled={busy} onClick={() => (confirm === "feel" ? otherFeel() : makeScript())}>
                        다시 쓰기
                      </button>
                      <button type="button" className="btn grow" onClick={() => setConfirm(null)}>
                        그만두기
                      </button>
                    </div>
                  )}
                </div>
              ) : (
                <div className="actions">
                  <button type="button" className="btn grow" disabled={locked} onClick={() => (clip.scenes.length || dirty ? setConfirm(clip.scenes.length ? "feel" : "script") : makeScript())}>
                    {clip.scenes.length ? "다른 느낌으로 대본 다시 쓰기" : "대본 만들기"}
                  </button>
                </div>
              )}
              {nextButton}
            </section>
          )}

        </>
      )}

      {step === "voice" && (
        <VoicePanel
          clip={clip}
          canEdit={!readOnly && Boolean(clip.post)}
          locked={locked}
          muse={draft.maker === "muse"}
          next={nextButton}
          onClip={(next) => accept(next, true)}
        />
      )}

      {step === "share" && shareWaiting && (
        <section className="card">
          <h2>올리기</h2>
          <p className="card-sub" style={{ marginBottom: 0 }}>
            뮤즈 결과가 오면 여기서 올릴 곳별 설명을 볼 수 있어요.
          </p>
        </section>
      )}

      {step === "share" && !shareWaiting && (
        <SharePanel
          clip={clip}
          stale={dirty && editable}
          onError={setError}
          onVideoStep={() => go("video")}
          videoStepLabel={draft.maker === "muse" ? "맡기기" : "영상"}
          onSaved={editable ? (next) => accept(next, true) : undefined}
        >
          {editable ? (
            <details className="card" open={!clip.caption}>
              <summary>
                <strong>설명글·해시태그 고치기</strong>
              </summary>
              <label htmlFor="clip-caption">
                설명글 <span className="char-count">{draft.caption.length}/{CLIP_LIMITS.captionMax}</span>
              </label>
              <p className="hint" style={{ margin: "0 0 6px" }}>
                첫 줄은 한 줄 요약, 둘째 줄부터는 가격 같은 덧붙임이에요. 가게 이름·위치(📍)와 블로그 안내는 복사할 때 붙어요.
              </p>
              <textarea
                id="clip-caption"
                rows={3}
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
              </label>
              <textarea id="clip-hashtags" rows={2} value={draft.hashtags} disabled={locked} onChange={(e) => setDraft({ ...draft, hashtags: e.target.value })} />
            </details>
          ) : (
            shareText && (
              <section className="card">
                <p style={{ whiteSpace: "pre-line", margin: 0 }}>{shareText}</p>
              </section>
            )
          )}
        </SharePanel>
      )}

      {/* 클립 전체 지우기: 탭과 상관없이 맨 아래 한 곳(목록 카드 ⋯ 메뉴와 같은 부품·문구) */}
      {!readOnly && (
        <section className="card" aria-labelledby="delete-heading">
          <h2 id="delete-heading">클립 지우기</h2>
          {isClipBusy(clip) && <p className="hint">만드는 중이에요. 멈춘 뒤 지울 수 있어요.</p>}
          <div className="actions" style={{ marginTop: 8 }}>
            <ConfirmButton label="클립 지우기" what={clipDeleteWhat(clip)} disabled={busy || isClipBusy(clip)} onConfirm={remove} />
          </div>
        </section>
      )}

      {/* 아래 고정 바는 저장 계열(되돌리기·저장)과 실패한 까닭. 영상 만들기·맡기기 버튼은 각 영상 카드 안 */}
      <DockBar error={error || (conflict && <ConflictNote message={conflict} />)}>
        {editable && dirty && (
          <>
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={() => {
                setError("");
                accept(clip);
              }}
            >
              되돌리기
            </button>
            {/* 영상 단계에는 카드 안 [저장하고 영상 만들기]·[저장하고 뮤즈에게 맡기기]가 주 버튼이라 저장은 보조로(주 버튼은 하나) */}
            <button
              type="button"
              className={step === "video" ? "btn" : "btn primary"}
              disabled={busy || total > CLIP_LIMITS.totalMax || headlineOver}
              onClick={save}
            >
              {busy ? "저장 중…" : "저장"}
            </button>
          </>
        )}
      </DockBar>
    </main>
  );
}

/** 진행 상태 한 줄(써봄·뮤즈 같은 모양): [만들 곳 상태] 설명. */
function ProgressLine({ progress }: { progress: Progress }) {
  return (
    <p className="card-sub" role="status">
      <span className={`badge ${progress.badge}`}>
        {progress.maker} {progress.label}
      </span>{" "}
      {progress.detail}
    </p>
  );
}

/** 저장 안 된 수정을 덮는 동작 앞의 확인 버튼 줄: 저장하고 실행 / 버리고 실행 / 취소(모든 곳 같은 방식) */
function UnsavedButtons({
  saveLabel,
  discardLabel,
  cancelLabel = "그만두기",
  busy,
  onSave,
  onDiscard,
  onCancel,
}: {
  saveLabel?: string;
  discardLabel: string;
  cancelLabel?: string;
  busy: boolean;
  onSave?: () => unknown;
  onDiscard: () => unknown;
  onCancel: () => void;
}) {
  return (
    <div className="actions">
      {onSave && saveLabel && (
        <Button kind="primary" small disabled={busy} onClick={onSave}>
          {saveLabel}
        </Button>
      )}
      <Button small disabled={busy} onClick={onDiscard}>
        {discardLabel}
      </Button>
      <Button small disabled={busy} onClick={onCancel}>
        {cancelLabel}
      </Button>
    </div>
  );
}

function UnsavedChoice({ text, discardLabel, busy, onDiscard, onCancel }: { text: string; discardLabel: string; busy: boolean; onDiscard: () => unknown; onCancel: () => void }) {
  return (
    <div className="confirm neutral" role="alertdialog" aria-label="저장하지 않은 수정">
      <p>{text}</p>
      <UnsavedButtons discardLabel={discardLabel} busy={busy} onDiscard={onDiscard} onCancel={onCancel} />
    </div>
  );
}
