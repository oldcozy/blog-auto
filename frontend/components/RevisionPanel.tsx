"use client";

import { useState } from "react";

import { rawBlocks } from "@/components/BodyPreview";
import { api, type Post } from "@/lib/api";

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
 * 수정 요청: 요청을 적고 글 전체나 고른 부분만 AI가 다시 쓰게 한다. 바로 앞 버전으로 되돌릴 수 있다.
 * run은 서버 작업을 실행하고 화면을 갱신하는 부모의 함수.
 */
export function RevisionPanel({
  post,
  busy,
  run,
}: {
  post: Post;
  busy: boolean;
  run: (action: () => Promise<Post>) => Promise<boolean>;
}) {
  const [instruction, setInstruction] = useState("");
  const [target, setTarget] = useState(""); // 빈 문자열 = 글 전체
  // 사진 자리 하나뿐인 블록처럼 고칠 글이 없는 블록은 고르지 않게 한다
  const blocks = rawBlocks(post.body).filter((block) => !/^\[[^\]]+\]$/.test(block.trim()) && !/^-{3,}$/.test(block.trim()));

  async function send() {
    if (await run(() => api.revise(post.id, instruction, target))) {
      setInstruction("");
      setTarget("");
    }
  }

  return (
    <div className="card">
      <h2 style={{ marginTop: 0 }}>수정 요청</h2>
      <label htmlFor="revision-target" style={{ marginTop: 0 }}>
        고칠 범위
      </label>
      <select id="revision-target" value={target} onChange={(e) => setTarget(e.target.value)} disabled={busy}>
        <option value="">글 전체 다시 쓰기 (요청을 반영해 전체를 고침)</option>
        {blocks.map((block, index) => (
          <option key={index} value={block}>
            {blockLabel(block, index)}
          </option>
        ))}
      </select>
      {target && (
        <p className="muted" style={{ whiteSpace: "pre-wrap", margin: "6px 0 0" }}>
          이 부분만 고치고 나머지는 그대로 둡니다:{"\n"}
          {target.length > 200 ? `${target.slice(0, 200)}…` : target}
        </p>
      )}
      <label htmlFor="revision-instruction">
        요청 <span className="hint">(예: {EXAMPLES.join(" / ")})</span>
      </label>
      <textarea
        id="revision-instruction"
        rows={3}
        maxLength={2000}
        value={instruction}
        onChange={(e) => setInstruction(e.target.value)}
        disabled={busy}
      />
      <div className="actions">
        <button className="btn primary grow" disabled={busy || !instruction.trim()} onClick={send}>
          {target ? "이 부분만 고치기" : "전체 다시 쓰기"}
        </button>
        {post.can_undo && (
          <button className="btn grow" disabled={busy} onClick={() => run(() => api.undo(post.id))}>
            이전 버전으로 되돌리기
          </button>
        )}
      </div>
      {post.can_undo && (
        <p className="muted" style={{ margin: "6px 0 0" }}>
          되돌리기를 한 번 더 누르면 되돌리기 전 글로 돌아갑니다. 직접 수정한 내용도 수정 요청 전에 저장해 두세요.
        </p>
      )}
    </div>
  );
}
