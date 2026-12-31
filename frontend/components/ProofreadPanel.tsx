"use client";

import { useEffect, useState } from "react";

import { WorkerNotice, workerStuck } from "@/components/WorkerNotice";
import { usePolling } from "@/lib/poll";
import { api, type Post, type Proofread, type ProofSuggestion, type WorkerStatus } from "@/lib/api";

const POLL_MS = 3000;
// 처음에 골라 두는 종류. 표현·추천은 말투를 바꾸므로 사용자가 직접 고른다
const PRESELECT = new Set(["맞춤법", "띄어쓰기"]);
const KIND_COLOR: Record<string, string> = {
  맞춤법: "var(--danger)",
  띄어쓰기: "var(--warn-text)",
  표현: "var(--info-text)",
  추천: "var(--green-ink)",
};

/** 고칠 곳 앞뒤 몇 글자(한 줄로). 짧은 틀림('됬')도 어디인지 알 수 있게. */
function around(text: string, original: string): { before: string; after: string } | null {
  const at = text.indexOf(original);
  if (at < 0) return null;
  const flat = (value: string) => value.replace(/\s+/g, " ");
  const before = flat(text.slice(Math.max(0, at - 14), at));
  const after = flat(text.slice(at + original.length, at + original.length + 14));
  return { before: (at > 14 ? "…" : "") + before, after: after + (at + original.length + 14 < text.length ? "…" : "") };
}

/**
 * 맞춤법·표현 검토(docs/tasks/proofread.md): 저장된 글을 AI가 읽고 고칠 곳만 제안한다.
 * 글을 다시 쓰지 않고, 고른 제안만 그 자리에 넣는다(반영 전 글은 버전 기록에 남음).
 * save는 직접 고치던 내용을 먼저 저장하고 기준 글을 돌려준다. run은 부모의 서버 작업(409 안내 포함).
 */
export function ProofreadPanel({
  post,
  busy,
  editing,
  dirty,
  save,
  run,
}: {
  post: Post;
  busy: boolean;
  editing: boolean;
  dirty: boolean;
  save: () => Promise<Post | null>;
  run: (action: () => Promise<Post>) => Promise<boolean>;
}) {
  const [job, setJob] = useState<Proofread | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const pending = job?.status === "queued" || job?.status === "running";
  const stuck = pending && workerStuck(worker);

  const textOf = (s: ProofSuggestion) => (s.field === "title" ? post.title : post.body);
  const usable = (s: ProofSuggestion) => !s.applied && textOf(s).includes(s.original);

  // 처음에 마지막 검토 결과를 읽는다
  useEffect(() => {
    let cancelled = false;
    api
      .getProofread(post.id)
      .then((data) => {
        if (cancelled) return;
        setJob(data);
        setLoaded(true);
      })
      .catch(() => !cancelled && setLoaded(true));
    return () => {
      cancelled = true;
    };
  }, [post.id]);

  // 검토 중이면 끝날 때까지 다시 읽는다(요청이 겹치지 않고, 실패하면 간격을 늘리고, 화면이 다시 보이면 바로 읽는다)
  usePolling(
    async (live) => {
      const data = await api.getProofread(post.id);
      if (!live()) return false;
      setJob(data);
      const again = data?.status === "queued" || data?.status === "running";
      const status = again ? await api.workerStatus() : null;
      if (!live()) return false;
      setWorker(status);
      return again;
    },
    POLL_MS,
    { enabled: pending, key: post.id },
  );

  // 결과가 새로 오면 맞춤법·띄어쓰기만 골라 둔다
  const doneId = job?.status === "done" ? job.id : null;
  useEffect(() => {
    if (!job || job.status !== "done") return;
    setSelected(new Set(job.suggestions.filter((s) => PRESELECT.has(s.kind) && !s.applied).map((s) => s.id)));
    // 같은 결과를 다시 읽을 때(반영 뒤)는 고른 것을 다시 정하지 않도록 id·생성 시각으로만 본다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doneId, job?.created_at]);

  async function start() {
    setError("");
    setWorking(true);
    try {
      const base = await save();
      if (!base) return;
      setJob(await api.startProofread(post.id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setWorking(false);
    }
  }

  async function apply() {
    if (!job) return;
    const ids = job.suggestions.filter((s) => selected.has(s.id) && usable(s)).map((s) => s.id);
    if (!ids.length) return;
    setError("");
    if (await run(() => api.applyProofread(post.id, ids, post.updated_at))) {
      setSelected(new Set());
      try {
        setJob(await api.getProofread(post.id));
      } catch {
        // 반영은 됐다. 표시는 다음에 다시 읽을 때 맞춰진다
      }
    }
  }

  function toggle(id: number) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const suggestions = job?.status === "done" ? job.suggestions : [];
  const open = suggestions.filter(usable);
  const chosen = open.filter((s) => selected.has(s.id)).length;
  const disabled = busy || working;

  return (
    <section className="card" aria-labelledby="proofread-heading">
      <h2 id="proofread-heading">맞춤법·표현 검토</h2>
      <p className="card-sub">
        고친 글을 AI가 읽고 맞춤법, 띄어쓰기, 어색한 표현, 자연스럽게 넣을 만한 말을 골라 줘요. 글을 다시 쓰지 않고 고른 것만 그 자리에 넣어요.
      </p>

      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      {stuck && <WorkerNotice worker={worker} />}
      {pending && !stuck && (
        <p className="notice" role="status" aria-live="polite">
          {job?.status === "queued" && job.error ? `검토가 잠시 멈춰 있어요: ${job.error}` : "검토하고 있어요. 보통 1분 안에 끝나요. 이 화면은 자동으로 바뀌어요."}
        </p>
      )}

      {job?.status === "failed" && <p className="notice error">{job.error || "검토하지 못했어요."}</p>}

      {job?.status === "done" && suggestions.length === 0 && <p className="notice ok">고칠 곳을 찾지 못했어요. 잘 쓴 글이에요.</p>}

      {suggestions.length > 0 && (
        <>
          <p className="muted small" style={{ margin: "0 0 6px" }}>
            제안 {suggestions.length}개{open.length < suggestions.length ? ` · 반영했거나 글이 바뀐 것 ${suggestions.length - open.length}개` : ""}
            {" · "}맞춤법·띄어쓰기는 골라 뒀어요
          </p>
          <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 8 }}>
            {suggestions.map((s) => {
              const where = around(textOf(s), s.original);
              const can = usable(s);
              return (
                <li
                  key={s.id}
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: 8,
                    padding: "10px 12px",
                    opacity: can ? 1 : 0.55,
                  }}
                >
                  <label style={{ display: "flex", gap: 10, alignItems: "flex-start", margin: 0, fontWeight: 400, cursor: can ? "pointer" : "default" }}>
                    <input
                      type="checkbox"
                      checked={can && selected.has(s.id)}
                      disabled={!can || disabled}
                      onChange={() => toggle(s.id)}
                      style={{ marginTop: 4, width: 20, height: 20, flex: "none" }}
                    />
                    <span style={{ minWidth: 0, overflowWrap: "anywhere" }}>
                      <span style={{ fontSize: 13, fontWeight: 700, color: KIND_COLOR[s.kind] ?? "var(--muted)" }}>
                        {s.kind}
                        {s.field === "title" ? " · 제목" : ""}
                      </span>
                      {s.applied ? (
                        <span className="muted small"> · 반영함</span>
                      ) : !can ? (
                        <span className="muted small"> · 글이 바뀌어 찾지 못했어요</span>
                      ) : null}
                      <span style={{ display: "block", marginTop: 4, lineHeight: 1.6 }}>
                        {where?.before}
                        <del style={{ color: "var(--muted)" }}>{s.original}</del>
                        {s.suggestion && (
                          <ins style={{ textDecoration: "none", background: "var(--green-wash)", fontWeight: 700, padding: "0 2px", borderRadius: 3 }}>
                            {s.suggestion}
                          </ins>
                        )}
                        {where?.after}
                      </span>
                      {s.reason && <span className="muted small" style={{ display: "block", marginTop: 2 }}>{s.reason}</span>}
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
          {open.length > 0 && (
            <div className="actions" style={{ marginTop: 8 }}>
              <button type="button" className="link-btn" disabled={disabled} onClick={() => setSelected(new Set(open.map((s) => s.id)))}>
                모두 고르기
              </button>
              <button type="button" className="link-btn" disabled={disabled} onClick={() => setSelected(new Set())}>
                모두 빼기
              </button>
            </div>
          )}
        </>
      )}

      {editing && dirty && !pending && <p className="notice warn">직접 고친 내용을 먼저 저장한 뒤 검토해요.</p>}

      <div className="actions">
        {open.length > 0 && !editing && (
          <button type="button" className="btn primary grow" disabled={disabled || chosen === 0} onClick={apply}>
            고른 {chosen}개 반영
          </button>
        )}
        <button type="button" className="btn soft grow" disabled={disabled || pending || !loaded} onClick={start}>
          {pending ? (stuck ? "기다리는 중…" : "검토 중…") : `${editing && dirty ? "저장하고 " : ""}${job ? "다시 검토" : "검토 받기"}`}
        </button>
      </div>
      {open.length > 0 && editing && (
        <p className="muted small" style={{ margin: "6px 0 0" }}>
          직접 고치기를 저장하거나 취소하면 제안을 반영할 수 있어요.
        </p>
      )}
    </section>
  );
}
