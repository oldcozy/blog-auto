"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { MUSE_NOTE_MAX, museApi, museTime, type MuseRequest } from "@/lib/api/muse";

/**
 * 뮤즈로 보내기(docs/tasks/muse-feed.md): 이 글을 Meta Muse가 피드로 읽어 가게 내놓는다.
 * 자기 글(can_edit)이고 승인했거나 올린 글에서만 보인다. 대기 중이면 취소, 뮤즈가 가져갔으면 다시 보내기·취소.
 */
export function MusePanel({ postId }: { postId: number }) {
  const [request, setRequest] = useState<MuseRequest | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error?: boolean } | null>(null);

  const load = useCallback(async () => {
    try {
      setRequest((await museApi.get(postId)).request);
    } catch (e) {
      setMessage({ text: (e as Error).message, error: true });
    } finally {
      setLoaded(true);
    }
  }, [postId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function act(work: () => Promise<{ request: MuseRequest | null }>, done: string) {
    setBusy(true);
    setMessage(null);
    try {
      setRequest((await work()).request);
      setMessage({ text: done });
    } catch (e) {
      setMessage({ text: (e as Error).message, error: true });
      await load();
    } finally {
      setBusy(false);
    }
  }

  const open = request && (request.status === "waiting" || request.status === "taken");

  return (
    <section className="card" aria-labelledby="muse-heading">
      <h2 id="muse-heading">뮤즈로 보내기</h2>
      <p className="card-sub">
        뮤즈가 피드를 읽을 때 이 글(제목·본문·가게 이름과 주소·사진, 이 글 클립에 올린 영상)을 가져가 영상을 만들어요.
        열쇠는 <Link href="/account">계정 관리</Link>의 &quot;뮤즈 연결&quot;에서 만들어요.
      </p>
      {!loaded && <p className="muted small">불러오는 중…</p>}
      {loaded && open && request && (
        <>
          <p className="notice ok" role="status">
            {request.status === "waiting"
              ? "뮤즈 대기 중"
              : `뮤즈가 가져감 · ${museTime(request.taken_at)}`}
            {request.note && (
              <>
                <br />
                <span className="small">메모: {request.note}</span>
              </>
            )}
          </p>
          <div className="actions">
            {request.status === "taken" && (
              <button
                type="button"
                className="btn grow"
                disabled={busy}
                onClick={() => act(() => museApi.resend(request.id), "다시 보냈어요. 뮤즈가 다음에 읽을 때 또 가져가요.")}
              >
                다시 보내기
              </button>
            )}
            <button
              type="button"
              className="btn grow"
              disabled={busy}
              onClick={() => act(() => museApi.cancel(request.id), "취소했어요. 사진·영상 주소도 막혔어요.")}
            >
              취소
            </button>
          </div>
        </>
      )}
      {loaded && !open && (
        <>
          <label htmlFor="muse-note" style={{ marginTop: 0 }}>
            뮤즈에게 남길 메모
            <span className="hint">선택, {MUSE_NOTE_MAX}자까지(예: 30초 안으로, 국물 장면 먼저)</span>
          </label>
          <textarea
            id="muse-note"
            rows={2}
            maxLength={MUSE_NOTE_MAX}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="actions">
            <button
              type="button"
              className="btn primary grow"
              disabled={busy}
              onClick={() =>
                act(async () => {
                  const result = await museApi.send(postId, note.trim());
                  setNote("");
                  return result;
                }, "보냈어요. 뮤즈가 다음에 피드를 읽을 때 가져가요.")
              }
            >
              {busy ? "보내는 중…" : "뮤즈로 보내기"}
            </button>
          </div>
        </>
      )}
      {message && (
        <p className={message.error ? "notice error" : "hint"} role={message.error ? "alert" : "status"}>
          {message.text}
        </p>
      )}
    </section>
  );
}
