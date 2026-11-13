"use client";

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type ChangeEvent } from "react";

import { BodyPreview, bodyAsHtml, bodyForPaste } from "@/components/BodyPreview";
import { DecorFields } from "@/components/DecorFields";
import { CoverMaker } from "@/components/CoverMaker";
import { RevisionPanel } from "@/components/RevisionPanel";
import { WorkerNotice, workerStuck } from "@/components/WorkerNotice";
import {
  api,
  EMPTY_DECOR,
  isWorking,
  pickDecor,
  STATUS_LABEL,
  type Memo,
  type Photo,
  type Post,
  type WorkerStatus,
} from "@/lib/api";
import { copyRich, copyText } from "@/lib/clipboard";
import { MEMO_HINTS } from "@/lib/memo";
import { startPolling } from "@/lib/poll";

const REFRESH_MS = 3000;
/** 이보다 오래 걸리면 "평소보다 오래 걸려요"와 작성 취소 버튼을 보인다 */
const SLOW_MINUTES = 3;

/** 올릴 때 적은 사진별 한 줄 메모. 메모가 있는 사진만 보인다. */
function PhotoNotes({ photos }: { photos: Photo[] }) {
  const withNotes = photos.filter((photo) => photo.note);
  if (withNotes.length === 0) return null;
  return (
    <ul className="muted" style={{ margin: "8px 0 0", paddingLeft: 20 }}>
      {withNotes.map((photo) => (
        <li key={photo.id}>
          사진 {photo.position}: {photo.note}
        </li>
      ))}
    </ul>
  );
}

export default function PostPage() {
  const router = useRouter();
  const id = Number(useParams<{ id: string }>().id);

  const [post, setPost] = useState<Post | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [copied, setCopied] = useState("");
  const [confirmingUnpublish, setConfirmingUnpublish] = useState(false);
  const [loadError, setLoadError] = useState(""); // 자동으로 다시 읽기 실패(계속 다시 시도한다)
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [dismissedError, setDismissedError] = useState(""); // 닫은 오류 문구(화면에서만 숨김)

  // 수정 중인 값
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [tags, setTags] = useState("");

  // 다시 쓰기 전에 고치는 메모
  const [editingMemo, setEditingMemo] = useState(false);
  const [memo, setMemo] = useState<Memo>({ place: "", impression: "", highlights: "", direction: "", ...EMPTY_DECOR });
  const setMemoField = (field: keyof Memo) => (e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
    setMemo((current) => ({ ...current, [field]: e.target.value }));

  const working = post ? isWorking(post.status) : false;

  // 처음 불러오고, 초안 작성 중이면 끝날 때까지 주기적으로 다시 읽는다.
  // 못 읽어도(휴대폰 잠금, 앱 전환) 간격을 늘려 계속 시도하고, 화면이 다시 보이면 바로 읽는다
  useEffect(() => {
    if (post !== null && !working) return;
    let cancelled = false;
    const stop = startPolling(async () => {
      let data: Post;
      try {
        data = await api.getPost(id);
      } catch (e) {
        if (!cancelled) setLoadError((e as Error).message);
        throw e;
      }
      const stillWorking = isWorking(data.status);
      const workerStatus = stillWorking ? await api.workerStatus() : null;
      if (cancelled) return false;
      setPost(data);
      setWorker(workerStatus);
      setLoadError("");
      setNow(Date.now());
      return stillWorking;
    }, REFRESH_MS);
    return () => {
      cancelled = true;
      stop();
    };
    // post 전체가 아니라 '작성 중인지'가 바뀔 때만 다시 시작한다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, working]);

  // 작성 중에는 경과 시간을 갱신한다
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => setNow(Date.now()), 15000);
    return () => clearInterval(timer);
  }, [working]);

  /** 서버 작업을 실행하고 결과로 화면을 갱신한다. */
  const run = useCallback(async (action: () => Promise<Post>) => {
    setBusy(true);
    setError("");
    try {
      setPost(await action());
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  function startEditing() {
    if (!post) return;
    setTitle(post.title);
    setBody(post.body);
    setTags(post.tags.join(", "));
    setEditing(true);
  }

  async function save() {
    const tagList = tags
      .split(/[,#\n]/)
      .map((tag) => tag.trim())
      .filter(Boolean);
    if (await run(() => api.updatePost(id, { title, body, tags: tagList }))) setEditing(false);
  }

  async function remove() {
    setBusy(true);
    try {
      await api.deletePost(id);
      router.push("/");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  async function unpublish() {
    if (await run(() => api.unpublish(id))) setConfirmingUnpublish(false);
  }

  function startMemoEditing() {
    if (!post) return;
    setMemo({
      place: post.place,
      impression: post.impression,
      highlights: post.highlights,
      direction: post.direction,
      ...pickDecor(post),
    });
    setEditingMemo(true);
  }

  async function regenerateWithMemo() {
    if (await run(() => api.regenerate(id, memo))) setEditingMemo(false);
  }

  async function copy(label: string, text: string, html?: string) {
    try {
      if (html === undefined) {
        await copyText(text);
        setCopied(`${label}을(를) 복사했습니다.`);
      } else if (await copyRich(html, text)) {
        setCopied(`${label}을(를) 서식과 함께 복사했습니다.`);
      } else {
        setCopied(`${label}을(를) 글자만 복사했습니다. 이 브라우저에서는 서식 복사가 되지 않습니다.`);
      }
    } catch {
      setError("복사하지 못했습니다. 수정 화면에서 글자를 길게 눌러 직접 복사해 주세요.");
    }
  }

  if (!post) {
    return loadError ? (
      <p className="notice error">{loadError} 다시 시도하는 중…</p>
    ) : (
      <p className="muted">불러오는 중…</p>
    );
  }

  const hasDraft = post.status === "draft" || post.status === "approved" || post.status === "published";
  const shared = post.status === "approved" || post.status === "published";

  // 대기/작성 중 경과 시간. updated_at은 상태가 바뀔 때(대기 → 작성 중) 갱신된다
  const minutes = Math.max(0, Math.floor((now - Date.parse(post.updated_at)) / 60000));
  const slow = minutes >= SLOW_MINUTES;
  const stuck = workerStuck(worker);

  return (
    <main>
      <p>
        <span className={`badge ${post.status}`}>{STATUS_LABEL[post.status]}</span>
      </p>
      {post.decor_style.startsWith("ref:") && post.reference_title && (
        <p className="muted" style={{ margin: "0 0 12px", fontSize: 13, overflowWrap: "anywhere" }}>
          참고한 글: {post.reference_title}
        </p>
      )}
      {error && <p className="notice error">{error}</p>}

      {working && (
        <div className="card">
          <p className="notice">
            {post.revision_instruction
              ? `수정 요청을 반영하고 있습니다: "${post.revision_instruction}" ${post.revision_target ? "(고른 부분만)" : "(글 전체)"}`
              : "AI가 사진을 보고 초안을 쓰고 있습니다."}{" "}
            보통 1분 안에 끝나며, 이 화면은 자동으로 바뀝니다.
          </p>
          <p className="muted" style={{ margin: "0 0 8px" }}>
            {STATUS_LABEL[post.status]} · {minutes < 1 ? "방금 시작했어요" : `${minutes}분째`}
          </p>
          {loadError && (
            <p className="muted" role="status" style={{ margin: "0 0 8px" }}>
              연결이 잠깐 끊겼어요. 다시 연결하는 중…
            </p>
          )}
          <WorkerNotice worker={worker} />
          {slow && !stuck && <p className="notice warn">평소보다 오래 걸려요. 조금 더 기다리거나 작성을 취소할 수 있어요.</p>}
          {(slow || stuck) && (
            <div className="actions" style={{ marginBottom: 12 }}>
              <button className="btn grow" disabled={busy} onClick={() => run(() => api.cancel(id))}>
                작성 취소
              </button>
            </div>
          )}
          <div className="thumbs">
            {post.photos.map((photo) => (
              <div key={photo.id} className="thumb">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={photo.url} alt="" />
                <span className="order">{photo.position}</span>
              </div>
            ))}
          </div>
          <PhotoNotes photos={post.photos} />
        </div>
      )}

      {post.status === "failed" && !editingMemo && (
        <div className="card">
          <p>초안을 만들지 못했습니다.</p>
          <p className="notice error">{post.error}</p>
          <div className="actions">
            <button className="btn primary grow" disabled={busy} onClick={() => run(() => api.regenerate(id))}>
              다시 시도
            </button>
            <button className="btn grow" disabled={busy} onClick={startMemoEditing}>
              메모 고쳐서 다시 시도
            </button>
          </div>
        </div>
      )}

      {editingMemo && (post.status === "draft" || post.status === "failed") && (
        <div className="card">
          <h2 style={{ marginTop: 0 }}>메모 고쳐서 다시 쓰기</h2>
          {post.status === "draft" && (
            <p className="notice">지금 초안은 새 초안으로 바뀝니다. 직접 고친 내용도 함께 사라집니다.</p>
          )}
          <label htmlFor="memo-place">
            장소 / 주제 <span className="hint">(예: 양평 한옥 카페)</span>
          </label>
          <input id="memo-place" type="text" maxLength={200} value={memo.place} onChange={setMemoField("place")} />
          <label htmlFor="memo-impression">
            한 줄 감상 <span className="hint">({MEMO_HINTS.impression.hint})</span>
          </label>
          <textarea
            id="memo-impression"
            rows={2}
            value={memo.impression}
            onChange={setMemoField("impression")}
            placeholder={MEMO_HINTS.impression.placeholder}
          />
          <label htmlFor="memo-highlights">
            강조할 점 <span className="hint">({MEMO_HINTS.highlights.hint})</span>
          </label>
          <textarea
            id="memo-highlights"
            rows={2}
            value={memo.highlights}
            onChange={setMemoField("highlights")}
            placeholder={MEMO_HINTS.highlights.placeholder}
          />
          <label htmlFor="memo-direction">
            글 방향 <span className="hint">(예: 분위기 위주로 짧게)</span>
          </label>
          <input id="memo-direction" type="text" value={memo.direction} onChange={setMemoField("direction")} />
          <DecorFields value={memo} onChange={(decor) => setMemo((current) => ({ ...current, ...decor }))} disabled={busy} idPrefix="memo" />
          {post.photos.some((photo) => photo.note) && (
            <>
              <label>
                사진별 메모 <span className="hint">(올릴 때 적은 그대로 다시 쓰기에 들어갑니다)</span>
              </label>
              <PhotoNotes photos={post.photos} />
            </>
          )}
          <div className="actions">
            <button className="btn primary grow" disabled={busy} onClick={regenerateWithMemo}>
              이 메모로 다시 쓰기
            </button>
            <button className="btn grow" disabled={busy} onClick={() => setEditingMemo(false)}>
              취소
            </button>
          </div>
        </div>
      )}

      {post.status === "draft" && post.error && post.error !== dismissedError && (
        <div className="notice warn notice-row" role="status">
          <p>{post.error}</p>
          <button type="button" className="notice-close" onClick={() => setDismissedError(post.error)}>
            닫기
          </button>
        </div>
      )}

      {hasDraft && !editing && (
        <article className="card">
          <h1>{post.title}</h1>
          <BodyPreview body={post.body} photos={post.photos} ctx={post} />
          <div className="tags">
            {post.tags.map((tag) => (
              <span key={tag}>#{tag}</span>
            ))}
          </div>
          {post.photos.some((photo) => photo.note) && (
            <details style={{ marginTop: 12 }}>
              <summary className="muted">올릴 때 적은 사진 메모</summary>
              <PhotoNotes photos={post.photos} />
            </details>
          )}
        </article>
      )}

      {hasDraft && editing && (
        <div className="card">
          <label htmlFor="title" style={{ marginTop: 0 }}>
            제목
          </label>
          <input id="title" type="text" value={title} onChange={(e) => setTitle(e.target.value)} />
          <label htmlFor="body">
            본문{" "}
            <span className="hint">
              (## 소제목 · [사진1] 사진 · [가게정보] 정보 블록 · [지도] · [해시태그] · :::center / :::title / :::rating ~ ::: ·
              &gt; 강조 문장 · --- 구분선 · **굵게** · ==형광펜== · {"{파랑:문구}"} {"{분홍:…}"} {"{보라:…}"} {"{회색:…}"})
            </span>
          </label>
          <textarea id="body" rows={18} value={body} onChange={(e) => setBody(e.target.value)} />
          <label htmlFor="tags">
            태그 <span className="hint">(쉼표로 구분)</span>
          </label>
          <input id="tags" type="text" value={tags} onChange={(e) => setTags(e.target.value)} />
          <div className="actions">
            <button className="btn primary grow" disabled={busy} onClick={save}>
              저장
            </button>
            <button className="btn grow" disabled={busy} onClick={() => setEditing(false)}>
              취소
            </button>
          </div>
        </div>
      )}

      {post.status === "draft" && !editing && !editingMemo && (
        <div className="actions">
          <button className="btn primary grow" disabled={busy} onClick={() => run(() => api.approve(id))}>
            승인
          </button>
          <button className="btn grow" disabled={busy} onClick={startEditing}>
            수정
          </button>
          <button className="btn grow" disabled={busy} onClick={startMemoEditing}>
            다시 쓰기
          </button>
        </div>
      )}

      {post.status === "draft" && !editing && !editingMemo && <RevisionPanel post={post} busy={busy} run={run} />}

      {shared && !editing && (
        <div className="card">
          <h2 style={{ marginTop: 0 }}>{post.status === "published" ? "네이버에 올린 글" : "네이버에 올리기"}</h2>
          {post.status === "published" && (
            <p className="notice">네이버에 올린 글입니다. 다시 붙여넣어야 하면 아래에서 그대로 복사하고 사진을 저장할 수 있어요.</p>
          )}
          <p className="muted">
            네이버 블로그 글쓰기 화면에서 아래 내용을 순서대로 붙여넣으세요. 본문은 소제목과 문단 서식이 함께 복사됩니다. 본문의
            (사진 N) 자리에 해당 사진을 넣으면 됩니다.
          </p>
          <div className="actions">
            <button className="btn grow" onClick={() => copy("제목", post.title)}>
              제목 복사
            </button>
            <button className="btn grow" onClick={() => copy("본문", bodyForPaste(post.body, post), bodyAsHtml(post.body, post))}>
              본문 복사
            </button>
            <button className="btn grow" onClick={() => copy("태그", post.tags.map((tag) => `#${tag}`).join(" "))}>
              태그 복사
            </button>
          </div>
          {copied && <p className="muted" role="status">{copied}</p>}
          <div className="thumbs">
            {post.photos.map((photo) => (
              <a key={photo.id} className="thumb" href={photo.url} download={`사진${photo.position}.jpg`}>
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={photo.url} alt={`사진 ${photo.position} 내려받기`} />
                <span className="order">{photo.position} 저장</span>
              </a>
            ))}
          </div>
          {post.status === "approved" && (
            <div className="actions">
              <button className="btn primary grow" disabled={busy} onClick={() => run(() => api.markPublished(id))}>
                네이버에 올렸음
              </button>
              <button className="btn grow" disabled={busy} onClick={startEditing}>
                수정
              </button>
              <button className="btn grow" disabled={busy} onClick={() => run(() => api.unapprove(id))}>
                승인 취소
              </button>
            </div>
          )}
          {post.status === "published" && (
            <div className="actions">
              {confirmingUnpublish ? (
                <>
                  <button className="btn primary grow" disabled={busy} onClick={unpublish}>
                    올리기 전 상태로 되돌립니다
                  </button>
                  <button className="btn grow" disabled={busy} onClick={() => setConfirmingUnpublish(false)}>
                    그대로 두기
                  </button>
                </>
              ) : (
                <button className="btn grow" disabled={busy} onClick={() => setConfirmingUnpublish(true)}>
                  올림 취소
                </button>
              )}
            </div>
          )}
          {post.status === "published" && confirmingUnpublish && (
            <p className="muted" style={{ margin: "8px 0 0" }}>
              우리 앱에서만 &quot;승인됨&quot;으로 돌아갑니다. 네이버에 올린 글은 그대로 있으니 필요하면 네이버에서 직접 지워 주세요.
            </p>
          )}
        </div>
      )}

      {shared && !editing && <CoverMaker key={post.id} post={post} />}

      {post.status !== "generating" && (
        <div className="actions">
          {confirmingDelete ? (
            <>
              <button className="btn danger grow" disabled={busy} onClick={remove}>
                사진과 글을 삭제합니다
              </button>
              <button className="btn grow" disabled={busy} onClick={() => setConfirmingDelete(false)}>
                취소
              </button>
            </>
          ) : (
            <button className="btn danger" disabled={busy} onClick={() => setConfirmingDelete(true)}>
              삭제
            </button>
          )}
        </div>
      )}
    </main>
  );
}
