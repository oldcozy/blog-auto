"use client";

import { useEffect, useRef, useState } from "react";

import { rawBlocks } from "@/components/BodyPreview";
import type { Post } from "@/lib/api";
import { reveal } from "@/lib/reveal";

/** 처리하지 못하고 돌아온 수정 요청. message는 서버가 남긴 까닭. */
export type FailedRevision = { instruction: string; target: string; message: string };

const EXAMPLES = ["두 번째 사진 문단을 더 짧게", "가격 이야기는 빼줘", "마무리를 더 유쾌하게", "말투를 조금 더 친근하게"];

/** 블록을 고르기 쉽게 한 줄로 줄인 이름. */
function blockLabel(block: string, index: number): string {
  const text = block
    .replace(/^:::\s*\w+\s*$/gm, "")
    .replace(/^:::$/gm, "")
    .replace(/\{(?:파랑|분홍|보라|회색):(.+?)\}/g, "$1")
    .replace(/\*\*|==|^#+\s*|^>\s*/gm, "")
    .replace(/\s+/g, " ")
    .trim();
  return `${index + 1}. ${text.length > 40 ? `${text.slice(0, 40)}…` : text || block.trim()}`;
}

/**
 * 수정 요청: 지금 초안을 두고 "이렇게 고쳐 줘"라고 AI에게 부탁한다(글 전체 또는 고른 부분만).
 * 메모부터 새로 쓰는 "처음부터 다시 쓰기"와는 다르다. send는 부모가 저장 안 한 수정을 먼저 저장한 뒤 요청을 보낸다.
 */
export function RevisionPanel({
  post,
  busy,
  dirty,
  send,
  failed,
}: {
  post: Post;
  busy: boolean;
  dirty: boolean; // 직접 고친 내용이 아직 저장되지 않았는지
  send: (instruction: string, target: string) => Promise<boolean>;
  failed: FailedRevision | null;
}) {
  const [instruction, setInstruction] = useState("");
  const [target, setTarget] = useState(""); // 빈 문자열 = 글 전체
  // 사진 자리 하나뿐인 블록처럼 고칠 글이 없는 블록은 고르지 않게 한다
  const blocks = rawBlocks(post.body).filter((block) => !/^\[[^\]]+\]$/.test(block.trim()) && !/^-{3,}$/.test(block.trim()));

  // 요청이 실패하면 적었던 글을 다시 채우고, 까닭이 보이는 곳으로 옮긴다
  const failureRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (!failed) return;
    setInstruction(failed.instruction);
    setTarget(rawBlocks(post.body).find((block) => block.trim() === failed.target) ?? "");
    reveal(failureRef.current);
    // 실패가 새로 생겼을 때만. 그 뒤 본문을 고쳐도 적는 글을 다시 덮지 않는다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [failed]);

  async function submit() {
    if (await send(instruction, target)) {
      setInstruction("");
      setTarget("");
    }
  }

  return (
    <section className="card" aria-labelledby="revise-heading">
      <h2 id="revise-heading">AI에게 고쳐 달라고 하기</h2>
      <p className="card-sub">지금 초안을 바탕으로 원하는 부분만 고쳐요. 고치기 전 글은 버전 기록에 남아요.</p>
      <label htmlFor="revision-instruction" style={{ marginTop: 0 }}>
        무엇을 바꿀까요?
        <span className="hint">구체적일수록 좋아요. 예: {EXAMPLES.join(" / ")}</span>
      </label>
      <textarea
        id="revision-instruction"
        rows={3}
        maxLength={2000}
        value={instruction}
        onChange={(e) => setInstruction(e.target.value)}
        disabled={busy}
      />
      <label htmlFor="revision-target">
        고칠 범위
        <span className="hint">한 부분만 고르면 나머지는 그대로 둬요</span>
      </label>
      <select id="revision-target" value={target} onChange={(e) => setTarget(e.target.value)} disabled={busy}>
        <option value="">글 전체</option>
        {blocks.map((block, index) => (
          <option key={index} value={block}>
            {blockLabel(block, index)}
          </option>
        ))}
      </select>
      {target && (
        <p className="muted small" style={{ whiteSpace: "pre-wrap", margin: "8px 0 0", padding: "8px 10px", background: "var(--canvas)", borderRadius: 6 }}>
          {target.length > 200 ? `${target.slice(0, 200)}…` : target}
        </p>
      )}
      {failed && (
        <p className="notice error" role="alert" ref={failureRef} tabIndex={-1}>
          {failed.message}
        </p>
      )}
      {dirty && <p className="notice warn">직접 고친 내용을 먼저 저장한 뒤 요청을 보내요.</p>}
      <div className="actions">
        <button type="button" className="btn soft grow" disabled={busy || !instruction.trim()} onClick={submit}>
          {dirty ? "저장하고 " : ""}
          {target ? "이 부분만 고치기 요청" : "글 전체 고치기 요청"}
        </button>
      </div>
    </section>
  );
}
