"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { api, type PostStyleSample } from "@/lib/api";

const listLink = <Link href="/style#samples-heading">블로그 설정의 말투 샘플</Link>;

/** 네이버에 올린 내 글을 말투 샘플에 넣고 빼는 작은 칸. */
export function StyleSampleCard({ postId }: { postId: number }) {
  const [state, setState] = useState<PostStyleSample | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => api.getPostStyleSample(postId).then(setState), [postId]);

  useEffect(() => {
    load().catch((e: Error) => setError(e.message));
  }, [load]);

  async function change(action: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await action();
      await load();
    } catch (e) {
      setError((e as Error).message);
      // 다른 화면에서 이미 바뀌었을 수 있어 다시 읽는다
      await load().catch(() => {});
    } finally {
      setBusy(false);
    }
  }

  if (!state && !error) return null;
  const sampleId = state?.sample_id ?? null;

  return (
    <section className="card" aria-label="말투 샘플">
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      {sampleId !== null ? (
        <>
          <div className="actions" style={{ marginTop: 0, alignItems: "center" }}>
            <span className="grow" role="status">
              말투 샘플에 넣었어요.
            </span>
            <button type="button" className="btn small" disabled={busy} onClick={() => change(() => api.deleteStyleSample(sampleId))}>
              빼기
            </button>
          </div>
          <p className="muted small" style={{ margin: "8px 0 0" }}>
            넣은 글은 {listLink}에서 모두 보고 뺄 수 있어요.
          </p>
        </>
      ) : state?.blocked === "full" ? (
        <p className="muted small" style={{ margin: 0 }}>
          말투 샘플은 5편까지예요. 하나를 빼면 넣을 수 있어요. {listLink}
        </p>
      ) : state?.blocked === "short" ? (
        <p className="muted small" style={{ margin: 0 }}>
          글이 짧아서 말투 샘플에 넣을 수 없어요. 글자가 100자 이상이어야 해요.
        </p>
      ) : state ? (
        <>
          <button type="button" className="btn small" disabled={busy} onClick={() => change(() => api.addPostStyleSample(postId))}>
            이 글을 말투 샘플로
          </button>
          <p className="muted small" style={{ margin: "8px 0 0" }}>
            다음 초안부터 이 글의 말투를 따라 써요.
          </p>
        </>
      ) : null}
    </section>
  );
}
