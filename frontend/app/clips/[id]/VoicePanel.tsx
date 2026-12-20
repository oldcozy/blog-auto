"use client";

import { useRef, useState } from "react";

import { CLIP_VOICE, clipApi, isVoiceWorking, type Clip } from "@/lib/api";
import { copyText } from "@/lib/clipboard";

import { secondsLabel } from "../clipText";
import { ClipError } from "./ClipError";

/**
 * 목소리 단계(docs/tasks/clips.md '목소리'): 대본을 CapCut 글자→음성이나 휴대폰 녹음으로 읽어 파일 하나를 올리면
 * 서버가 낱말 시간을 찾아 자막·장면을 목소리에 맞춘다(영상은 다음 단계에서 사용자가 만든다, 7단계). CapCut에서 직접 넣는 받기는 접어 둔다.
 */
export function VoicePanel({
  clip,
  canEdit,
  locked,
  muse,
  next,
  onClip,
}: {
  clip: Clip;
  /** 내 클립이고 글이 남아 있음. */
  canEdit: boolean;
  /** 대본·영상 작업 중이거나 저장 중. */
  locked: boolean;
  /** 만들 곳이 뮤즈: 목소리는 뮤즈가 입히니 올리기는 보조, CapCut 칸은 숨긴다. */
  muse?: boolean;
  /** [다음: …] 버튼(StepNext). 목소리 카드 맨 아래 줄에 넣는다(docs/ui-rules.md "자리"). */
  next?: React.ReactNode;
  onClip: (clip: Clip) => void;
}) {
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const working = isVoiceWorking(clip.voice_status);
  const has = clip.voice_status !== "";
  const busy = locked || progress !== null || working;

  async function send(file: File | null) {
    if (input.current) input.current.value = "";
    if (!file) return;
    setError("");
    if (file.size > clip.media_max_mb * 1024 * 1024) {
      setError(`목소리 파일은 ${clip.media_max_mb}MB까지 올릴 수 있어요.`);
      return;
    }
    setProgress(0);
    try {
      onClip(await clipApi.voice.upload(clip.id, file, setProgress));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setProgress(null);
    }
  }

  async function remove() {
    setError("");
    try {
      onClip(await clipApi.voice.remove(clip.id));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function copyScript() {
    try {
      await copyText(clip.script_text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("복사하지 못했어요. 대본을 길게 눌러 직접 복사해 주세요.");
    }
  }

  if (clip.style !== "story") {
    return (
      <section className="card">
        <h2>목소리</h2>
        <p className="card-sub" style={{ marginBottom: 0 }}>
          목소리는 해설형 영상에 넣어요. 편집에서 스타일을 해설형으로 바꾸고 대본을 다시 만들어 주세요.
        </p>
        {next}
      </section>
    );
  }

  return (
    <>
      <section className="card" aria-labelledby="voice-heading">
        <h2 id="voice-heading">목소리</h2>
        <p className="card-sub">
          {muse
            ? "목소리는 뮤즈가 입혀요. 직접 녹음한 목소리를 쓰고 싶을 때만 올려요."
            : "아래 대본을 CapCut 글자→음성으로 읽히거나 직접 녹음해서 올리면, 자막과 장면이 목소리에 맞춰져요."}
        </p>
        {error && (
          <p className="notice error" role="alert">
            {error}
          </p>
        )}

        {clip.script_text ? (
          <blockquote style={{ whiteSpace: "pre-line", margin: "0 0 8px" }}>{clip.script_text}</blockquote>
        ) : (
          <p className="muted small">대본이 아직 없어요.</p>
        )}
        <div className="actions">
          <button type="button" className="btn grow" disabled={!clip.script_text} onClick={copyScript}>
            {copied ? "복사했어요" : "대본 복사"}
          </button>
        </div>

        {has && (
          <div style={{ marginTop: 16 }} aria-live="polite">
            <p style={{ margin: "0 0 6px" }}>
              <strong>{clip.voice_name || "올린 목소리"}</strong>
              {clip.voice_seconds > 0 && <span className="muted"> · {secondsLabel(clip.voice_seconds)}</span>}
            </p>
            {working && <p className="notice">목소리에 자막을 맞추고 있어요. 1분 안쪽이면 끝나고, 다른 화면에 가도 돼요.</p>}
            {clip.voice_status === "failed" && <ClipError text={clip.voice_error || "목소리를 맞추지 못했어요."} />}
            {clip.voice_status === "ready" && clip.voice_approx && (
              <p className="notice warn">타이밍을 대략 맞췄어요. 목소리가 대본과 많이 다르면 자막이 조금 어긋날 수 있어요.</p>
            )}
            {clip.voice_url && <audio src={clip.voice_url} controls preload="none" style={{ width: "100%" }} />}
          </div>
        )}

        {canEdit && (
          <>
            <input
              ref={input}
              type="file"
              accept={CLIP_VOICE.accept}
              hidden
              aria-hidden="true"
              tabIndex={-1}
              onChange={(e) => send(e.target.files?.[0] ?? null)}
            />
            <div className="actions" style={{ marginTop: 12 }}>
              {has && (
                <button type="button" className="btn grow" disabled={busy} onClick={remove}>
                  목소리 빼기
                </button>
              )}
              <button type="button" className={`btn grow${has || muse ? "" : " primary"}`} disabled={busy} onClick={() => input.current?.click()}>
                {progress !== null ? `올리는 중 ${Math.round(progress * 100)}%` : has ? "다른 목소리로 바꾸기" : "목소리 올리기"}
              </button>
            </div>
            <p className="hint" style={{ marginTop: 8 }}>
              mp4·m4a·mp3·wav 파일 하나, {clip.media_max_mb}MB까지. 목소리 길이에 맞춰 영상 길이도 바뀌어요.
            </p>
          </>
        )}
        {next}
      </section>

      {!muse && (clip.capcut_url || clip.srt_url) && (
        <details className="card">
          <summary>
            <strong>CapCut에서 직접 넣기</strong>
          </summary>
          <p className="card-sub" style={{ marginTop: 8 }}>
            영상과 SRT를 CapCut에 넣고, 대본으로 목소리를 만들어 얹어요.
          </p>
          <div className="actions">
            {clip.capcut_url && (
              <a className="btn grow" href={clipApi.downloadUrl(clip.id, "capcut")} download>
                자막 없는 영상
              </a>
            )}
            {clip.video_url && (
              <a className="btn grow" href={clipApi.downloadUrl(clip.id)} download>
                자막 넣은 영상
              </a>
            )}
            {clip.srt_url && (
              <a className="btn grow" href={clip.srt_url} download>
                SRT 자막
              </a>
            )}
          </div>
        </details>
      )}
    </>
  );
}
