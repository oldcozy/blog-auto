"use client";

import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { shortformApi, type ShortformNarration } from "@/lib/api";
import { MUSE_NOTE_MAX, MUSE_OPEN_POLL_MS, SHORTFORM_MUSE_VOICES, shortformVoiceCostNote } from "@/lib/api/muse";
import { DraftNotice, useDraft } from "@/lib/draft";
import { usePolling } from "@/lib/poll";

import { secondsLabel, voiceWhy } from "../shortformText";
import type { StepProps } from "./common";

const CHECK_POLL_MS = 5_000;
/** 받은 목소리를 꽂을 수 있는 단계(서버 narration.PLACE_STATES와 같다). */
const PLACING: string[] = ["assets_queued", "assets_working", "voice_wait"];

const STATE_BADGE: Record<ShortformNarration["state"], string> = {
  none: "draft",
  waiting: "queued",
  making: "generating",
  checking: "generating",
  retrying: "generating",
  accepted: "approved",
  needs_human: "failed",
  stale: "failed",
  cancelled: "draft",
};

/** 배지 옆 한 줄: 맡김 → 만드는 중 → 검사 중 → 받음 / 다시 부탁함(몇 번째) / 사람 확인. */
function progressText(info: ShortformNarration): string {
  switch (info.state) {
    case "waiting":
      return "뮤즈가 가져가기를 기다려요.";
    case "making":
      return "뮤즈가 대본을 읽고 있어요.";
    case "checking":
      return "대본대로 읽었는지, 빠르기와 길이를 보고 있어요.";
    case "retrying":
      return `${info.attempt}번째 부탁(모두 ${info.max_attempts}번까지) · ${info.status === "taken" ? "뮤즈가 다시 읽고 있어요." : "뮤즈가 가져가기를 기다려요."}`;
    case "accepted":
      return info.candidate ? secondsLabel(info.candidate.seconds) : "";
    case "cancelled":
      return "다시 맡길 수 있어요.";
    default:
      return info.note;
  }
}

/** 맡겨야 다음으로 갈 수 있는가(처음, 대본을 고쳐 낡음, 사람 확인, 취소). 이때는 [뮤즈에게 맡기기]가 이 화면의 파란 버튼이다(#205). */
export const voiceNeeded = (info: ShortformNarration | null | undefined): boolean => Boolean(info && !info.reuse && !info.busy);

/** 맡기기 전에 보이는 어림 길이(대본 승인 체크칸과 이 카드). */
export function readingEstimate(info: ShortformNarration): string {
  const over = info.estimate_seconds > info.target_seconds;
  return `자연스럽게 읽으면 약 ${Math.round(info.estimate_seconds)}초예요.${over ? ` ${info.target_seconds}초를 넘어요. 줄이려면 대본을 줄여 주세요.` : ""}`;
}

/** 목소리 먼저 맡기기의 크레딧 안내(이 카드와 대본 승인 체크칸). */
export const narrationCostNote = (info: ShortformNarration, voice: string) =>
  shortformVoiceCostNote(voice, `문제가 있으면 최대 ${info.max_attempts - 1}번 더 자동으로 부탁하고, 그때마다 또 들어요.`);

function Issues({ title, issues }: { title: string; issues: ShortformNarration["issues"] }) {
  if (issues.length === 0) return null;
  return (
    <div className="hint" style={{ margin: "8px 0 0" }}>
      {title}
      <ul style={{ margin: "2px 0 0", paddingLeft: 18 }}>
        {issues.map((item, i) => (
          <li key={i}>
            {item.scene ? `장면 ${item.scene}: ` : ""}
            {item.issue}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * 숏폼 목소리 먼저(12-23 #122): 승인한 대본만 뮤즈에게 맡겨 소리를 먼저 받고, 영상을 그 목소리에 맞춘다. "목소리" 칸 안에 들어간다(#153).
 * 그림을 만드는 동안에도 맡길 수 있다. 진행 중이면 다시 읽는다(워커 차례면 page.tsx가 이미 읽으므로 쉰다).
 */
export function MuseNarration({ sf, canEdit, busy, run, onError, accept }: StepProps) {
  const info = sf.narration ?? null;
  const [picked, setPicked] = useState<string | null>(null);
  const note = useDraft(`${sf.id}:narration-note`, "", MUSE_NOTE_MAX);
  const voice = picked ?? info?.voice ?? "";

  usePolling(
    async (live) => {
      const next = await shortformApi.get(sf.id);
      if (!live()) return false;
      accept(next);
      return Boolean(next.narration?.busy);
    },
    info?.state === "checking" ? CHECK_POLL_MS : MUSE_OPEN_POLL_MS,
    { enabled: canEdit && Boolean(info?.busy) && !sf.working && !busy, key: `${sf.id}:${info?.request_id ?? 0}:${info?.state ?? ""}` },
  );

  if (!canEdit || !info) return null;
  const got = info.candidate;
  const have = info.reuse === "in_use" || info.reuse === "received"; // 지금 대본을 읽은 목소리가 이미 있다(#136)
  const placing = PLACING.includes(sf.status);
  // 아직 맡길 수 없으면 까닭만
  if (info.state === "none" && info.can_entrust && info.connected && !(placing && (got || have))) return <p className="hint">{info.can_entrust}</p>;

  const haveNote = !have
    ? ""
    : placing
      ? `이미 받은 목소리를 그대로 써요. ${sf.status === "voice_wait" ? "그림을 보고" : "그림이 다 되면"} 영상을 만들면 돼요.`
      : info.reuse === "received" && sf.status === "final_review"
        ? "받아 둔 목소리가 있어요. 맨 위의 [여기로 돌아가서 고치기]를 누르면 그대로 넣어요."
        : "";
  const settled = info.reuse === "in_use" && (info.state === "stale" || info.state === "cancelled"); // 꽂힌 목소리와 상관없는 지난 요청
  const needed = voiceNeeded(info); // 그러면 접어 두지 않는다(#198)
  const canSend = !info.can_entrust && (!info.busy || info.status === "waiting");
  const send = async () => {
    if (await run(() => shortformApi.narration.entrust(sf, voice, note.text.trim()))) {
      note.clear();
      setPicked(null);
    }
  };

  return (
    <div style={{ marginTop: 12 }}>
      {haveNote && (
        <p className="notice" role="status">
          {haveNote}
        </p>
      )}
      {info.state !== "none" && !settled && (
        <p style={{ margin: 0 }} role="status">
          <span className={`badge ${STATE_BADGE[info.state]}`}>{info.label}</span> <span className="hint">{progressText(info)}</span>
        </p>
      )}
      {info.entrust_note && (
        <p className="notice warn" role="alert">
          {info.entrust_note}
        </p>
      )}
      {!info.connected && (
        <p className="hint">
          뮤즈가 연결되지 않았어요. <Link href="/account">계정 화면에서 열쇠 만들기</Link>
        </p>
      )}
      {info.state === "retrying" && <Issues title="다시 부탁한 이유" issues={info.issues} />}
      {got && (
        <>
          {/* 이미 들어간 목소리는 칸 맨 위 재생기로 듣는다 */}
          {!(got.in_use && sf.has_voice) && (
            <audio controls preload="none" src={shortformApi.narration.audioUrl(got)} style={{ width: "100%", marginTop: 8 }} />
          )}
          {info.state === "accepted" && info.note && <p className="hint">{info.note}</p>}
          {got.length_note && <p className="hint">{got.length_note}</p>}
          <Issues title={`검사에서 걸린 곳(${got.attempt}번째로 받은 것)`} issues={got.issues} />
          {!got.in_use && got.blocked && !haveNote && <p className="hint">{got.blocked}</p>}
        </>
      )}
      {info.voice_outdated && (
        <p className="notice warn" role="note">
          지금 들어 있는 뮤즈 목소리는 고치기 전 대본을 읽은 것이에요. 다시 맡겨 주세요.
        </p>
      )}
      {got && !got.in_use && got.can_use && (info.reuse !== "received" || info.state === "needs_human") && (
        <div className="actions" style={{ marginTop: 8 }}>
          {got.replaces_upload ? (
            <ConfirmButton
              tone="cancel"
              label="이 목소리 쓰기"
              what="직접 올린 목소리 파일을 지우고 뮤즈 목소리로 바꿔요. 되돌릴 수 없어요."
              confirmLabel="바꾸기"
              disabled={busy}
              onConfirm={() => run(() => shortformApi.narration.use(sf))}
              onError={onError}
            />
          ) : (
            <Button small disabled={busy} onClick={() => run(() => shortformApi.narration.use(sf))}>
              이 목소리 쓰기
            </Button>
          )}
        </div>
      )}
      {canSend && (
        <details key={needed ? "needed" : "again"} open={needed} style={{ marginTop: 8 }}>
          <summary>{needed ? "목소리 고르기" : info.busy ? "목소리나 메모를 바꾸고 싶을 때" : "목소리를 새로 받고 싶을 때"}</summary>
          <label htmlFor="narration-voice">목소리</label>
          <select id="narration-voice" value={voice} disabled={busy} onChange={(e) => setPicked(e.target.value)}>
            {SHORTFORM_MUSE_VOICES.map((v) => (
              <option key={v.key} value={v.key}>
                {v.label} · {v.credit ? "크레딧 사용" : "무료"}
              </option>
            ))}
          </select>
          <p className="hint" style={{ margin: "4px 0 0" }}>
            {voiceWhy(info, voice)}
            {readingEstimate(info)} {narrationCostNote(info, voice)}
          </p>
          <label htmlFor="narration-note">
            뮤즈에게 남길 메모 <span className="hint">선택, {MUSE_NOTE_MAX}자까지</span>
          </label>
          <textarea id="narration-note" rows={2} disabled={busy} {...note.input} />
          <DraftNotice draft={note} />
          <div className="actions" style={{ marginTop: 8 }}>
            <Button kind={needed ? "primary" : "secondary"} disabled={busy} onClick={send}>
              뮤즈에게 맡기기
            </Button>
          </div>
        </details>
      )}
      {info.busy && (
        <div className="actions" style={{ marginTop: 8 }}>
          <ConfirmButton
            tone="cancel"
            label="뮤즈 요청 취소"
            what="맡긴 목소리를 그만 기다려요. 뮤즈가 이미 만들고 있었다면 그 결과는 받지 않아요."
            confirmLabel="요청 취소"
            disabled={busy}
            onConfirm={() => run(() => shortformApi.narration.cancel(sf))}
            onError={onError}
          />
        </div>
      )}
    </div>
  );
}
