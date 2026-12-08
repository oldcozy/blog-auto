"use client";

import { useSession } from "@/lib/session";

import { clipErrorHint, splitClipError } from "../clipText";

/**
 * 클립 실패 문구(7단계 다듬기): 누구나 쉬운 한 문장과 할 일, 기술 내용(로그인 명령·원문 오류)은 관리자에게만 접힌 '자세히'로.
 * 대본·영상(clip.error)·목소리(voice_error)·올린 소재(item.error)가 같이 쓴다.
 */
export function ClipError({ text, tone = "error" }: { text: string; tone?: "error" | "warn" }) {
  const session = useSession();
  const admin = Boolean(session?.user?.is_admin) || session?.locked === false;
  const { head, detail } = splitClipError(text);
  if (!head) return null;
  return (
    <div className={`notice ${tone}`} role="status">
      <p style={{ margin: 0 }}>
        {head} {clipErrorHint(head)}
      </p>
      {admin && detail && (
        <details style={{ marginTop: 6 }}>
          <summary className="small">자세히(관리자만 보여요)</summary>
          <p className="small" style={{ margin: "6px 0 0", whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
            {detail}
          </p>
        </details>
      )}
    </div>
  );
}
