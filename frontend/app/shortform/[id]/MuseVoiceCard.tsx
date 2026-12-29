"use client";

import { useEffect, useState } from "react";

import {
  MUSE_CANCEL_LABEL,
  MUSE_CANCEL_WHAT,
  MuseNotes,
  MuseStaleNotice,
  MuseStatusBadge,
  museDeleteKey,
  museDeleteWhat,
  statusLine,
  useNow,
} from "@/components/MusePanel";
import { Button, buttonClass } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { shortformApi } from "@/lib/api";
import {
  MUSE_NOTE_MAX,
  MUSE_OPEN_POLL_MS,
  MUSE_VARIANT_LABEL,
  SHORTFORM_MUSE_VOICES,
  SHORTFORM_VOICE_DEFAULT,
  museApi,
  museOpen,
  museResultUrl,
  museSince,
  museTime,
  shortformVoiceCostNote,
} from "@/lib/api/muse";
import { DraftNotice, useDraft } from "@/lib/draft";
import { usePolling } from "@/lib/poll";

import css from "../shortform.module.css";
import { secondsLabel, voiceWhy } from "../shortformText";
import type { StepProps } from "./common";

const sizeLabel = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(1)}MB`;

/**
 * 숏폼 [뮤즈에게 목소리 입히기](12-21 #95): 목소리 없이 만든 완성 영상에 뮤즈가 목소리만 입혀 같은 길이 MP4로 돌려준다.
 * 클립 목소리 카드(components/MusePanel.tsx MuseVoiceCard)와 같은 요청·결과·말을 쓴다. 숏폼 상태는 바꾸지 않으므로
 * 뮤즈가 늦어도 목소리 없는 영상으로 최종 승인·내려받기를 그대로 할 수 있다. 진행 중이면 30초마다 다시 읽는다.
 * 완성 영상에 목소리가 이미 들어 있으면 맡기기는 보이지 않고, 남은 예전 목소리 판만 접어서 보인다(#126).
 */
export function MuseVoiceCard({ sf, canEdit, busy, run, onError, accept }: StepProps) {
  const info = sf.muse_voice ?? null;
  const request = info?.request ?? null;
  const shown = info?.result ?? null;
  const result = shown?.results.find((r) => r.variant === "with_voice") ?? null;
  const working = museOpen(request);
  const stale = Boolean(info?.stale);
  const last = info?.last || SHORTFORM_VOICE_DEFAULT;
  const blocked = info?.blocked ?? "";
  const now = useNow();
  const [voice, setVoice] = useState<string>(last);
  const [touched, setTouched] = useState(false);
  const note = useDraft(`${sf.id}:muse-voice-note`, "", MUSE_NOTE_MAX);
  useEffect(() => {
    if (!touched) setVoice(last);
  }, [last, touched]);

  usePolling(
    async (live) => {
      const next = await shortformApi.get(sf.id);
      if (!live()) return false;
      accept(next);
      return museOpen(next.muse_voice?.request ?? null);
    },
    MUSE_OPEN_POLL_MS,
    { enabled: canEdit && working && !busy, key: `${sf.id}:${request?.id ?? 0}` },
  );

  if (!canEdit || !info) return null;
  if ((!sf.has_video || blocked) && !request && !shown) return null; // 지금 맡길 수 없고 맡긴 것도 없으면 할 일이 없는 칸이다(#198)

  const reload = () => run(() => shortformApi.get(sf.id));
  const send = async () => {
    if (await run(() => shortformApi.museVoice(sf, voice, note.text.trim()))) {
      note.clear();
      setTouched(false);
    }
  };
  const cancel = async () => {
    if (request) await run(() => museApi.cancel(request.id).then(() => shortformApi.get(sf.id)));
  };
  const remove = async (id: number) => {
    await run(() => museApi.remove(id).then(() => shortformApi.get(sf.id)));
  };

  const resultView = result && shown && (
    <figure style={{ margin: "8px 0 0" }}>
      <figcaption className="muted small" style={{ marginBottom: 6, textAlign: "center" }}>
        {MUSE_VARIANT_LABEL[result.variant]} · {secondsLabel(result.seconds)} · {sizeLabel(result.size_bytes)}
      </figcaption>
      <video className={css.video} src={museResultUrl(result)} controls playsInline preload="metadata" />
    </figure>
  );
  const removeButton = shown && (
    <ConfirmButton
      label="목소리 판 지우기"
      what={museDeleteWhat(shown, request)}
      key={museDeleteKey(shown, request)}
      disabled={busy}
      onConfirm={() => remove(shown.id)}
      onError={onError}
    />
  );

  // 열린 요청이 남아 있으면 취소할 수 있어야 한다(열려 있으면 목소리 먼저 맡기기가 막힌다)
  if (sf.has_video && sf.has_voice) {
    if (!result && !working) return null;
    return (
      <details className="card">
        <summary>{result ? "예전 뮤즈 목소리 판" : "예전 뮤즈 목소리 요청"}</summary>
        {resultView}
        <div className="actions">
          {result && removeButton}
          {working && (
            <ConfirmButton tone="cancel" label={MUSE_CANCEL_LABEL} what={MUSE_CANCEL_WHAT} disabled={busy} onConfirm={cancel} onError={onError} />
          )}
        </div>
      </details>
    );
  }

  const canSend = !blocked && sf.has_video;
  const disabled = busy || !canSend || (request?.status === "taken" && !stale);
  return (
    <section className="card" aria-labelledby="muse-voice-heading">
      <h2 id="muse-voice-heading">뮤즈 목소리</h2>
      <p className="card-sub">
        목소리 없이 만든 영상의 그림·자막·길이는 그대로 두고 뮤즈가 목소리만 입혀 돌려줘요. 뮤즈를 기다리지 않아도 목소리 없는 영상으로
        최종 승인·내려받기를 그대로 할 수 있어요.
      </p>
      {blocked && (
        <p className="notice warn" role="note">
          {blocked}
        </p>
      )}
      {request && (
        <p className="hint" style={{ margin: "0 0 8px" }}>
          {stale ? <span className="badge failed">뮤즈 실패</span> : <MuseStatusBadge request={request} />}{" "}
          {SHORTFORM_MUSE_VOICES.find((v) => v.key === request.voice)?.label ?? request.voice} · {statusLine(request, now)}
          {request.status === "cancelled" ? "취소했어요" : ""}
        </p>
      )}
      {stale && (
        <p className="notice warn" role="alert">
          맡긴 뒤 영상을 다시 만들었거나 목소리를 넣어서 뮤즈가 이 영상을 받을 수 없어요. 요청을 취소하고 지금 영상으로 다시 맡겨 주세요.
        </p>
      )}
      {!stale && (
        <MuseStaleNotice request={request} now={now}>
          <p className="hint" style={{ margin: "6px 0 0" }}>
            기다리지 않고 목소리 없는 영상으로 계속 가도 돼요.
          </p>
        </MuseStaleNotice>
      )}
      {canSend && (
        <>
          <label htmlFor="sf-muse-voice-pick">목소리 고르기</label>
          <select
            id="sf-muse-voice-pick"
            value={voice}
            disabled={disabled}
            onChange={(e) => {
              setVoice(e.target.value);
              setTouched(true);
            }}
          >
            {SHORTFORM_MUSE_VOICES.map((v) => (
              <option key={v.key} value={v.key}>
                {v.label} · {v.credit ? "크레딧 사용" : "무료"}
                {v.key === last && request ? " (이 편에 맡긴 것)" : ""}
              </option>
            ))}
          </select>
          <p className="hint" style={{ margin: "4px 0 0" }}>
            {voiceWhy(sf.narration, voice)}
            {shortformVoiceCostNote(voice)}
          </p>
          {!(request?.status === "taken" && !stale) && (
            <>
              <label htmlFor="sf-muse-voice-note">
                뮤즈에게 남길 메모 <span className="hint">선택, {MUSE_NOTE_MAX}자까지</span>
              </label>
              <textarea
                id="sf-muse-voice-note"
                rows={2}
                disabled={disabled}
                {...note.input}
              />
              <DraftNotice draft={note} />
            </>
          )}
        </>
      )}
      <div className="actions">
        {canSend &&
          (working && request?.status === "waiting" ? (
            <ConfirmButton
              tone="cancel"
              label="목소리를 바꿔 다시 맡기기"
              what={`${museTime(museSince(request))}에 맡긴 대기 중 요청을 취소하고 새로 맡겨요.`}
              disabled={disabled}
              onConfirm={send}
              onError={onError}
            />
          ) : working && stale ? null : (
            <Button disabled={disabled} onClick={send}>
              {result ? "목소리 다시 입히기" : "뮤즈에게 목소리 입히기"}
            </Button>
          ))}
        {working && <ConfirmButton tone="cancel" label={MUSE_CANCEL_LABEL} what={MUSE_CANCEL_WHAT} disabled={busy} onConfirm={cancel} onError={onError} />}
        {working && (
          <Button small disabled={busy} onClick={reload}>
            새로 확인
          </Button>
        )}
      </div>
      {result && shown && (
        <div>
          {/* 위의 요청 줄과 같은 요청이면 상태 줄을 한 번만 보인다(#126) */}
          {shown.id !== request?.id && (
            <p className="hint" style={{ margin: "12px 0 0" }}>
              <MuseStatusBadge request={shown} /> {SHORTFORM_MUSE_VOICES.find((v) => v.key === shown.voice)?.label ?? shown.voice} ·{" "}
              {statusLine(shown, now)}
            </p>
          )}
          {resultView}
          {/* 두 버튼은 같은 작은 크기·한 줄(이슈 #104: 휴대폰 폭에서 내려받기만 두 줄로 꺾이고 왼쪽 정렬이라 어긋나 보였다) */}
          <div className="actions">
            <a className={buttonClass("secondary", { small: true })} href={museResultUrl(result, true)} download>
              목소리 판 내려받기
            </a>
            {removeButton}
          </div>
          {info.result_stale && (
            <p className="notice warn" role="note">
              이 목소리 판은 지금 영상보다 먼저 만든 영상으로 만들었어요. 그림·자막이 다를 수 있으니 지금 영상으로 다시 맡겨 주세요.
            </p>
          )}
          {shown.notes && <MuseNotes notes={shown.notes} />}
        </div>
      )}
    </section>
  );
}
