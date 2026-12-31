"use client";

import { useEffect, useState } from "react";

import { BodyPreview } from "@/components/BodyPreview";
import { api, ApiError, type Post, type Version, type VersionSummary } from "@/lib/api";

const when = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" });

/**
 * 버전 기록: 직접 수정, 다시 쓰기, 수정 요청, 되돌리기 전의 글을 서버가 보관한다. 펼쳤을 때만 불러온다.
 * 되돌리기는 초안(draft)에서만 된다. 지금 내용은 "되돌리기 전" 버전으로 남는다.
 * 서버에 버전 기록이 아직 없으면(404) AI가 바꾸기 전으로 되돌리기만 보여준다.
 */
export function VersionHistory({
  post,
  busy,
  run,
}: {
  post: Post;
  busy: boolean;
  run: (action: () => Promise<Post>) => Promise<boolean>;
}) {
  const [open, setOpen] = useState(false);
  const [list, setList] = useState<VersionSummary[] | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [error, setError] = useState("");
  const [viewing, setViewing] = useState<Version | null>(null);
  const [loadingId, setLoadingId] = useState<number | null>(null);
  const [confirming, setConfirming] = useState(false);

  const canRestore = post.status === "draft";

  // 펼쳤을 때, 그리고 글이 바뀔 때마다(새 버전이 생겼을 수 있다) 목록을 다시 읽는다
  useEffect(() => {
    if (!open) return;
    let active = true;
    setError("");
    api
      .listVersions(post.id)
      .then((data) => {
        if (active) setList(data);
      })
      .catch((e) => {
        if (!active) return;
        if (e instanceof ApiError && (e.status === 404 || e.status === 405)) setUnavailable(true);
        else setError((e as Error).message);
      });
    return () => {
      active = false;
    };
  }, [open, post.id, post.updated_at]);

  async function view(id: number) {
    if (viewing?.id === id) {
      setViewing(null);
      return;
    }
    setLoadingId(id);
    setError("");
    setConfirming(false);
    try {
      setViewing(await api.getVersion(post.id, id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoadingId(null);
    }
  }

  async function restore(version: Version) {
    if (await run(() => api.restoreVersion(post.id, version.id, post.updated_at))) {
      setViewing(null);
      setConfirming(false);
    }
  }

  return (
    <details className="card" open={open} onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary>
        버전 기록
        <span className="hint">고치기 전 글로 돌아갈 수 있어요</span>
      </summary>

      {post.can_undo && canRestore && (
        <div className="actions" style={{ marginTop: 8 }}>
          <button type="button" className="btn grow" disabled={busy} onClick={() => run(() => api.undo(post.id, post.updated_at))}>
            AI가 바꾸기 전으로 되돌리기
          </button>
        </div>
      )}

      {open && (
        <>
          {error && <p className="notice error">{error}</p>}
          {unavailable && <p className="muted small">버전 기록은 서버를 업데이트하면 볼 수 있어요.</p>}
          {!unavailable && list === null && !error && <p className="muted small">불러오는 중…</p>}
          {list?.length === 0 && <p className="muted small">아직 보관된 버전이 없어요. 글을 고치면 고치기 전 글이 여기에 남아요.</p>}
          {!canRestore && list && list.length > 0 && (
            <p className="muted small">되돌리기는 승인 전(초안)에만 할 수 있어요. 보기는 언제든 돼요.</p>
          )}
          {list && list.length > 0 && (
            <ul className="versions">
              {list.map((item) => (
                <li key={item.id}>
                  <button type="button" className="version-row" aria-expanded={viewing?.id === item.id} onClick={() => view(item.id)}>
                    <span className="reason">{item.reason}</span>
                    <span className="when">{when(item.created_at)}</span>
                    <span className="vtitle">{item.title || "(제목 없음)"}</span>
                    {item.preview && <span className="vpreview">{item.preview}</span>}
                    {loadingId === item.id && <span className="muted small">불러오는 중…</span>}
                  </button>
                  {viewing?.id === item.id && (
                    <>
                      <div className="version-view">
                        <strong style={{ fontSize: 18 }}>{viewing.title}</strong>
                        <BodyPreview body={viewing.body} photos={post.photos} ctx={{ ...post, tags: viewing.tags }} />
                      </div>
                      {canRestore &&
                        (confirming ? (
                          <div className="confirm" style={{ background: "var(--green-wash)", color: "var(--green-ink)" }}>
                            <p>이 버전으로 바꿀까요? 지금 글은 &quot;되돌리기 전&quot; 버전으로 남아요.</p>
                            <div className="actions">
                              <button type="button" className="btn primary grow" disabled={busy} onClick={() => restore(viewing)}>
                                이 버전으로 바꾸기
                              </button>
                              <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirming(false)}>
                                그만두기
                              </button>
                            </div>
                          </div>
                        ) : (
                          <div className="actions" style={{ marginTop: 0, marginBottom: 12 }}>
                            <button type="button" className="btn soft grow" disabled={busy} onClick={() => setConfirming(true)}>
                              이 버전으로 되돌리기
                            </button>
                          </div>
                        ))}
                    </>
                  )}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </details>
  );
}
