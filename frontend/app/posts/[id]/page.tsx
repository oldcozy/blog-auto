"use client";

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { BodyPreview, bodyForPaste } from "@/components/BodyPreview";
import { api, isWorking, STATUS_LABEL, type Post } from "@/lib/api";

const REFRESH_MS = 3000;

export default function PostPage() {
  const router = useRouter();
  const id = Number(useParams<{ id: string }>().id);

  const [post, setPost] = useState<Post | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [copied, setCopied] = useState("");

  // 수정 중인 값
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [tags, setTags] = useState("");

  const working = post ? isWorking(post.status) : false;

  // 처음 불러오고, 초안 작성 중이면 끝날 때까지 주기적으로 다시 읽는다
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const load = async () => {
      try {
        const data = await api.getPost(id);
        if (cancelled) return;
        setPost(data);
        if (isWorking(data.status)) timer = setTimeout(load, REFRESH_MS);
      } catch (e) {
        if (!cancelled) setError((e as Error).message);
      }
    };
    if (post === null || working) load();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // post 전체가 아니라 '작성 중인지'가 바뀔 때만 다시 시작한다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, working]);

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

  async function copy(label: string, text: string) {
    try {
      if (navigator.clipboard) {
        await navigator.clipboard.writeText(text);
      } else {
        // http 주소(같은 와이파이의 휴대폰 등)에서는 clipboard API가 없어 예전 방식으로 복사한다
        const area = document.createElement("textarea");
        area.value = text;
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        const ok = document.execCommand("copy");
        area.remove();
        if (!ok) throw new Error("copy failed");
      }
      setCopied(label);
    } catch {
      setError("복사하지 못했습니다. 수정 화면에서 글자를 길게 눌러 직접 복사해 주세요.");
    }
  }

  if (error && !post) return <p className="notice error">{error}</p>;
  if (!post) return <p className="muted">불러오는 중…</p>;

  const hasDraft = post.status === "draft" || post.status === "approved" || post.status === "published";

  return (
    <main>
      <p>
        <span className={`badge ${post.status}`}>{STATUS_LABEL[post.status]}</span>
      </p>
      {error && <p className="notice error">{error}</p>}

      {working && (
        <div className="card">
          <p className="notice">AI가 사진을 보고 초안을 쓰고 있습니다. 보통 1분 안에 끝나며, 이 화면은 자동으로 바뀝니다.</p>
          <div className="thumbs">
            {post.photos.map((photo) => (
              <div key={photo.id} className="thumb">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={photo.url} alt="" />
                <span className="order">{photo.position}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {post.status === "failed" && (
        <div className="card">
          <p>초안을 만들지 못했습니다.</p>
          <p className="notice error">{post.error}</p>
          <div className="actions">
            <button className="btn primary grow" disabled={busy} onClick={() => run(() => api.regenerate(id))}>
              다시 시도
            </button>
          </div>
        </div>
      )}

      {hasDraft && !editing && (
        <article className="card">
          <h1>{post.title}</h1>
          <BodyPreview body={post.body} photos={post.photos} />
          <div className="tags">
            {post.tags.map((tag) => (
              <span key={tag}>#{tag}</span>
            ))}
          </div>
        </article>
      )}

      {hasDraft && editing && (
        <div className="card">
          <label htmlFor="title" style={{ marginTop: 0 }}>
            제목
          </label>
          <input id="title" type="text" value={title} onChange={(e) => setTitle(e.target.value)} />
          <label htmlFor="body">
            본문 <span className="hint">(## 은 소제목, [사진1] 은 사진 자리)</span>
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

      {post.status === "draft" && !editing && (
        <div className="actions">
          <button className="btn primary grow" disabled={busy} onClick={() => run(() => api.approve(id))}>
            승인
          </button>
          <button className="btn grow" disabled={busy} onClick={startEditing}>
            수정
          </button>
          <button className="btn grow" disabled={busy} onClick={() => run(() => api.regenerate(id))}>
            다시 쓰기
          </button>
        </div>
      )}

      {post.status === "approved" && !editing && (
        <div className="card">
          <h2 style={{ marginTop: 0 }}>네이버에 올리기</h2>
          <p className="muted">
            네이버 블로그 글쓰기 화면에서 아래 내용을 순서대로 붙여넣으세요. 본문의 (사진 N) 자리에 해당 사진을 넣으면 됩니다.
          </p>
          <div className="actions">
            <button className="btn grow" onClick={() => copy("제목", post.title)}>
              제목 복사
            </button>
            <button className="btn grow" onClick={() => copy("본문", bodyForPaste(post.body))}>
              본문 복사
            </button>
            <button className="btn grow" onClick={() => copy("태그", post.tags.map((tag) => `#${tag}`).join(" "))}>
              태그 복사
            </button>
          </div>
          {copied && <p className="muted" role="status">{copied}을(를) 복사했습니다.</p>}
          <div className="thumbs">
            {post.photos.map((photo) => (
              <a key={photo.id} className="thumb" href={photo.url} download={`사진${photo.position}.jpg`}>
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={photo.url} alt={`사진 ${photo.position} 내려받기`} />
                <span className="order">{photo.position} 저장</span>
              </a>
            ))}
          </div>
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
        </div>
      )}

      {!working && (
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
