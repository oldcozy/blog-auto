"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";

import { BodyPreview } from "@/components/BodyPreview";
import { DecorFields, StoreInputs } from "@/components/DecorFields";
import { PhotoBlurPanel } from "@/components/PhotoBlurPanel";
import { MemoFields } from "@/components/MemoFields";
import { PublishSteps } from "@/components/PublishSteps";
import { ProofreadPanel } from "@/components/ProofreadPanel";
import { RevisionPanel, type FailedRevision } from "@/components/RevisionPanel";
import { VersionHistory } from "@/components/VersionHistory";
import { WorkerNotice, workerStuck } from "@/components/WorkerNotice";

import { StoreCard } from "./StoreCard";
import { StyleSampleCard } from "./StyleSampleCard";
import {
  api,
  EMPTY_DECOR,
  isConflict,
  isWorking,
  pickDecor,
  refIds,
  STATUS_LABEL,
  type Memo,
  type Photo,
  type Post,
  type WorkerStatus,
} from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { EMPTY_MEMO } from "@/lib/memo";
import { startPolling } from "@/lib/poll";
import { reveal } from "@/lib/reveal";
import { addKept, clearStash, readKept, readStash, sameKept, writeKept, writeStash, type EditStash, type KeptDraft } from "@/lib/storage";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

const REFRESH_MS = 3000;
/** 이보다 오래 걸리면 "평소보다 오래 걸려요"와 작성 취소 버튼을 보인다 */
const SLOW_MINUTES = 3;

type Draft = { title: string; body: string; tags: string };

const tagsToText = (tags: string[]) => tags.join(", ");
const textToTags = (text: string) =>
  text
    .split(/[,#\n]/)
    .map((tag) => tag.trim())
    .filter(Boolean);
const draftOf = (post: Post): Draft => ({ title: post.title, body: post.body, tags: tagsToText(post.tags) });

const FORMAT_HELP: [string, string][] = [
  ["## 소제목", "굵은 소제목"],
  ["[사진1]", "1번 사진 자리"],
  ["[가게정보]", "가게 정보 상자(적은 칸만, 비면 안 보임)"],
  ["[지도]", "지도 자리 안내"],
  [":::center ~ :::", "가운데 정렬 줄들"],
  [":::title ~ :::", "큰 제목 블록"],
  ["> 문장", "크게 강조한 문장"],
  ["---", "구분선"],
  ["**굵게**", "굵은 글씨"],
  ["==형광펜==", "형광펜"],
  ["{파랑:문구}", "색 글씨(파랑, 분홍, 보라, 회색)"],
];

const DECOR_LABEL: Record<string, string> = { naver: "네이버 감성", plain: "담백하게", review: "맛집 리뷰형", "ref:auto": "참고 글 돌아가며" };

/** 글 화면에 보이는 컨셉 이름. 참고 글을 여러 개 골랐으면 "참고 블로그 N개 중". */
function decorLabelOf(style: string): string {
  if (DECOR_LABEL[style]) return DECOR_LABEL[style];
  if (!style.startsWith("ref:")) return "";
  const count = refIds(style).length;
  return count > 1 ? `참고 블로그 ${count}개 중` : "참고 블로그";
}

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

/** 초안 → 승인 → 올림 중 지금 어디인지. */
function Flow({ status }: { status: Post["status"] }) {
  const order = ["draft", "approved", "published"] as const;
  const at = order.indexOf(status as (typeof order)[number]);
  if (at < 0) return null;
  const labels = ["초안 확인", "승인", "네이버에 올림"];
  return (
    <ol className="flow" aria-label="진행 단계">
      {labels.map((label, index) => (
        <li key={label} data-state={index < at ? "done" : index === at ? "now" : "todo"} aria-current={index === at ? "step" : undefined}>
          {label}
        </li>
      ))}
    </ol>
  );
}

export default function PostPage() {
  const router = useRouter();
  const id = Number(useParams<{ id: string }>().id);

  const [post, setPost] = useState<Post | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [confirmingUnpublish, setConfirmingUnpublish] = useState(false);
  const [blogUrl, setBlogUrl] = useState(""); // 네이버 글 주소 입력칸
  const [urlMessage, setUrlMessage] = useState("");
  const savedBlogUrl = post?.blog_url ?? "";
  useEffect(() => setBlogUrl(savedBlogUrl), [savedBlogUrl]);
  const [loadError, setLoadError] = useState(""); // 자동으로 다시 읽기 실패(계속 다시 시도한다)
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [dismissedError, setDismissedError] = useState(""); // 닫은 오류 문구(화면에서만 숨김)

  // 직접 고치기
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Draft>({ title: "", body: "", tags: "" });
  const [original, setOriginal] = useState<Draft>({ title: "", body: "", tags: "" });
  const [editBase, setEditBase] = useState(""); // 고치기 시작할 때 글의 updated_at
  const dirty = editing && !sameKept(draft, original);

  // 다른 곳에서 먼저 고쳐 저장이 거절됨(409). kept는 그때 내가 고치던 내용
  const [conflict, setConflict] = useState<{ message: string; kept: Draft | null } | null>(null);
  const [kept, setKept] = useState<KeptDraft[]>([]); // 저장하지 못해 남겨 둔 내 내용(이 기기에도 보관)
  const [keptMessage, setKeptMessage] = useState("");
  const usedKept = useRef<KeptDraft[]>([]); // 지금 편집 칸에 다시 채운 것(저장에 성공하면 지운다)
  const [stashOffer, setStashOffer] = useState<EditStash | null>(null); // 저장 못 하고 남은 편집 내용
  const stashChecked = useRef(false);
  const keptLoaded = useRef(false);

  // 결과 안내가 화면 밖에 뜨지 않게 그 자리로 옮긴다
  const errorRef = useRef<HTMLParagraphElement>(null);
  const conflictRef = useRef<HTMLDivElement>(null);
  const publishedRef = useRef<HTMLDivElement>(null);
  const publishRef = useRef<HTMLDivElement>(null);
  const justPublished = useRef(false);

  // 처리 중인 AI 수정 요청. 실패하면 적었던 글을 다시 채운다
  const asked = useRef<Omit<FailedRevision, "message"> | null>(null);
  const [failedRevision, setFailedRevision] = useState<FailedRevision | null>(null);

  // 처음부터 다시 쓰기(메모 고쳐서)
  const [editingMemo, setEditingMemo] = useState(false);
  const [memo, setMemo] = useState<Memo>({ ...EMPTY_MEMO, ...EMPTY_DECOR });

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

  useEffect(() => {
    if (error) reveal(errorRef.current);
  }, [error]);
  useEffect(() => {
    if (conflict) reveal(conflictRef.current);
  }, [conflict]);
  useEffect(() => {
    if (post?.status !== "published" || !justPublished.current) return;
    justPublished.current = false;
    reveal(publishedRef.current, "start");
  }, [post?.status]);

  useEffect(() => {
    if (!post) return;
    if (post.revision_instruction) {
      asked.current = { instruction: post.revision_instruction, target: post.revision_target };
      setFailedRevision(null);
    } else if (asked.current && !isWorking(post.status)) {
      if (post.error) setFailedRevision({ ...asked.current, message: post.error });
      asked.current = null;
    }
  }, [post]);

  useEffect(() => {
    if (!post || keptLoaded.current) return;
    keptLoaded.current = true;
    setKept(readKept(id));
  }, [post, id]);

  // 처음 불러왔을 때 저장하지 못한 편집 내용(로그인 풀림, 새로고침, 화면 이탈)이 남아 있으면 이어서 고칠지 묻는다
  useEffect(() => {
    // 쓰는 중(queued/generating)이면 끝난 뒤에 확인한다
    if (!post || stashChecked.current || isWorking(post.status)) return;
    stashChecked.current = true;
    if (post.can_edit === false) return; // 다른 사람 글은 고칠 수 없다
    const stash = readStash(id);
    if (!stash) return;
    if (sameKept(stash, draftOf(post))) clearStash(id);
    else if (post.status === "draft" || post.status === "approved") setStashOffer(stash);
  }, [post, id]);

  // 저장하지 않은 수정이 있으면 창 닫기/새로고침과 앱 안 이동 전에 묻는다
  useLeaveGuard(dirty, "저장하지 않은 수정이 있어요. 나가도 이 기기에 임시로 남아서 다음에 이어서 고칠 수 있어요. 나갈까요?");

  /** 서버 작업을 실행하고 결과로 화면을 갱신한다. 실패하면 null. 409면 새로 불러오기 안내를 띄운다. */
  const call = useCallback(
    async (action: () => Promise<Post>, keptDraft: Draft | null = null): Promise<Post | null> => {
      setBusy(true);
      setError("");
      try {
        const result = await action();
        setPost(result);
        setConflict(null);
        return result;
      } catch (e) {
        if (isConflict(e)) setConflict({ message: (e as Error).message, kept: keptDraft });
        else setError((e as Error).message);
        return null;
      } finally {
        setBusy(false);
      }
    },
    [],
  );
  const run = useCallback(async (action: () => Promise<Post>) => (await call(action)) !== null, [call]);

  /** 편집 칸 밖으로 밀려나는 내용을 남겨 둔다. 이 기기에 남았으면 true. */
  function keep(item: Draft): boolean {
    const entry = { title: item.title, body: item.body, tags: item.tags, saved_at: Date.now() };
    const next = addKept(readKept(id), entry);
    writeKept(id, next);
    setKept((current) => addKept(current, entry));
    setKeptMessage("");
    return readKept(id).some((other) => sameKept(other, entry));
  }

  function dropKept(items: KeptDraft[]) {
    const gone = (entry: KeptDraft) => items.some((item) => sameKept(item, entry));
    writeKept(id, readKept(id).filter((entry) => !gone(entry)));
    setKept((current) => current.filter((entry) => !gone(entry)));
  }

  /**
   * 고치는 내용을 화면에 넣고 이 기기에 임시 보관한다. 임시 보관은 저장 성공·취소·버리기 때만 지우므로,
   * 사용자가 내용을 바꿀 때만 쓴다(편집 칸을 열거나 새로 불러올 때 덮어쓰지 않는다).
   */
  function change(next: Draft, base = editBase) {
    setDraft(next);
    writeStash(id, { ...next, base, saved_at: Date.now() });
  }

  function openEditor(values: Draft, base: string) {
    if (!post) return;
    // 이어서 고치기 대신 다른 내용으로 열면, 남아 있던 임시 보관은 따로 옮겨 둔다
    const left = readStash(id);
    if (left && !sameKept(left, values) && !sameKept(left, draftOf(post)) && keep(left)) clearStash(id);
    setStashOffer(null);
    usedKept.current = [];
    setOriginal(draftOf(post));
    setDraft(values);
    setEditBase(base);
    setEditing(true);
    setEditingMemo(false);
  }

  const startEditing = () => post && openEditor(draftOf(post), post.updated_at);

  function cancelEditing() {
    if (dirty && !window.confirm("고친 내용을 버릴까요?")) return;
    clearStash(id);
    usedKept.current = [];
    setEditing(false);
  }

  /** 남겨 둔 내용을 편집 칸에 다시 채운다. 지금 고치던 것이 있으면 그것도 남긴다. */
  function refill(item: KeptDraft) {
    if (!post) return;
    const values = { title: item.title, body: item.body, tags: item.tags };
    if (!editing) {
      openEditor(values, post.updated_at);
      writeStash(id, { ...values, base: post.updated_at, saved_at: Date.now() });
    } else {
      if (dirty && !sameKept(draft, values)) keep(draft);
      change(values);
    }
    usedKept.current.push(item);
    setKeptMessage("편집 칸에 다시 채웠어요. 확인하고 저장해 주세요.");
  }

  /** 고친 내용을 저장한다. 성공하면 저장된 글, 실패하면 null. */
  async function save(): Promise<Post | null> {
    const saved = await call(
      () => api.updatePost(id, { title: draft.title, body: draft.body, tags: textToTags(draft.tags) }, editBase),
      draft,
    );
    if (saved) {
      clearStash(id);
      setEditing(false);
      dropKept([...usedKept.current, { ...draft, saved_at: 0 }]);
      usedKept.current = [];
      setKeptMessage("");
    }
    return saved;
  }

  /** AI 요청 전에: 저장 안 한 수정이 있으면 먼저 저장한다. 요청에 쓸 글(updated_at 기준)을 돌려준다. */
  async function saveIfDirty(): Promise<Post | null> {
    if (!post) return null;
    if (!editing) return post;
    if (!dirty) {
      setEditing(false);
      return post;
    }
    return save();
  }

  async function sendRevision(instruction: string, target: string) {
    setFailedRevision(null);
    const base = await saveIfDirty();
    if (!base) return false;
    return run(() => api.revise(id, instruction, target, base.updated_at));
  }

  /** 다른 곳에서 바뀐 글을 새로 읽는다. 고치던 내용은 지우지 않고 따로 남긴다. */
  async function reload() {
    const mine = editing && dirty ? draft : (conflict?.kept ?? null);
    const fresh = await call(() => api.getPost(id));
    if (!fresh) return;
    setConflict(null);
    // 남겨 둔 쪽으로 옮겼으면 임시 보관은 비운다(새로고침하면 '내가 고치던 내용'으로 다시 보인다)
    if (mine && !sameKept(mine, draftOf(fresh)) && keep(mine)) clearStash(id);
    if (editing) {
      setOriginal(draftOf(fresh));
      setDraft(draftOf(fresh));
      setEditBase(fresh.updated_at);
    }
  }

  async function remove() {
    setBusy(true);
    try {
      await api.deletePost(id);
      clearStash(id);
      writeKept(id, []);
      router.push("/blog");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  async function unpublish() {
    if (await run(() => api.unpublish(id))) setConfirmingUnpublish(false);
  }

  async function saveBlogUrl() {
    setBusy(true);
    setUrlMessage("");
    try {
      const next = await api.setBlogUrl(id, blogUrl.trim());
      setPost(next); // updated_at이 바뀌므로 화면의 글을 바꿔 다음 고치기가 409로 막히지 않게
      setBlogUrl(next.blog_url ?? "");
      setUrlMessage(next.blog_url ? "저장했어요. 클립 설명란에 같이 들어가요." : "주소를 지웠어요.");
    } catch (e) {
      setUrlMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function startMemoEditing() {
    if (!post) return;
    setMemo({
      place: post.place,
      impression: post.impression,
      highlights: post.highlights,
      direction: post.direction,
      visit: post.visit ?? "",
      downside: post.downside ?? "",
      parking: post.parking ?? "",
      payment: post.payment ?? "",
      extra_request: post.extra_request ?? "",
      ...pickDecor(post),
    });
    setEditingMemo(true);
  }

  async function regenerateWithMemo() {
    const base = await saveIfDirty();
    if (!base) return;
    if (await run(() => api.regenerate(id, memo, base.updated_at))) setEditingMemo(false);
  }

  async function copyKept(label: string, text: string) {
    try {
      await copyText(text);
      setKeptMessage(`${label}을(를) 복사했어요.`);
    } catch {
      setKeptMessage("복사하지 못했어요. 글자를 길게 눌러 직접 복사해 주세요.");
    }
  }

  async function publish() {
    justPublished.current = true;
    if (!(await run(() => api.markPublished(id)))) justPublished.current = false;
  }

  if (!post) {
    return (
      <main>
        <Link href="/blog" className="back">
          내 글
        </Link>
        {loadError ? <p className="notice error">{loadError} 다시 시도하는 중…</p> : <p className="muted">불러오는 중…</p>}
      </main>
    );
  }

  // 다른 사람 글: 보기와 복사만(고치기·승인·삭제·다시 쓰기·수정 요청·대표 이미지 만들기 숨김)
  const readOnly = post.can_edit === false;
  const hasDraft = post.status === "draft" || post.status === "approved" || post.status === "published";
  const editable = !readOnly && (post.status === "draft" || post.status === "approved");
  const shared = post.status === "approved" || post.status === "published";

  // 대기/작성 중 경과 시간. updated_at은 상태가 바뀔 때(대기 → 작성 중) 갱신된다
  const minutes = Math.max(0, Math.floor((now - Date.parse(post.updated_at)) / 60000));
  const slow = minutes >= SLOW_MINUTES;
  const stuck = workerStuck(worker);
  const decorLabel = decorLabelOf(post.decor_style);

  return (
    <main>
      <Link href="/blog" className="back">
        {readOnly ? "다른 사람 글" : "내 글"}
      </Link>
      <div className="status-strip">
        <span className={`badge ${post.status}`}>{STATUS_LABEL[post.status]}</span>
        <Flow status={post.status} />
      </div>
      {readOnly && (
        <p className="notice" role="note">
          {post.owner?.display_name ? `${post.owner.display_name}님이 쓴 글이에요.` : "다른 사람이 쓴 글이에요."} 보기와 복사만 할 수 있어요.
        </p>
      )}
      {post.decor_style.startsWith("ref:") && post.reference_title && (
        <p className="muted small" style={{ margin: "0 0 12px", overflowWrap: "anywhere" }}>
          참고한 글: {post.reference_title}
        </p>
      )}

      {error && (
        <p className="notice error" role="alert" ref={errorRef} tabIndex={-1}>
          {error}
        </p>
      )}

      {conflict && (
        <div className="notice warn" role="alert" ref={conflictRef} tabIndex={-1}>
          <p>{conflict.message}</p>
          {(conflict.kept || dirty) && <p style={{ marginTop: 4 }}>고치던 내용은 지우지 않고 남겨 둘게요. 새로 불러온 뒤 다시 채울 수 있어요.</p>}
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={busy} onClick={reload}>
              새로 불러오기
            </button>
          </div>
        </div>
      )}

      {stashOffer && !editing && (
        <div className="notice warn" role="status">
          <p>저장하지 못한 수정 내용이 이 기기에 남아 있어요({new Date(stashOffer.saved_at).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" })}).</p>
          <div className="actions">
            <button
              type="button"
              className="btn primary grow"
              disabled={!editable}
              onClick={() => {
                openEditor(stashOffer, stashOffer.base);
                setStashOffer(null);
              }}
            >
              이어서 고치기
            </button>
            <button
              type="button"
              className="btn grow"
              onClick={() => {
                clearStash(id);
                setStashOffer(null);
              }}
            >
              버리기
            </button>
          </div>
        </div>
      )}

      {!readOnly &&
        kept.map((item, index) => (
          <details key={`${item.saved_at}-${index}`} className="card kept-draft" open>
            <summary>
              내가 고치던 내용
              <span className="hint">
                저장하지 못한 내용이에요 · {new Date(item.saved_at).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" })}
              </span>
            </summary>
            <label htmlFor={`kept-title-${index}`} style={{ marginTop: 8 }}>
              제목
            </label>
            <input id={`kept-title-${index}`} type="text" readOnly value={item.title} />
            <label htmlFor={`kept-body-${index}`}>본문</label>
            <textarea id={`kept-body-${index}`} readOnly rows={6} value={item.body} />
            <label htmlFor={`kept-tags-${index}`}>태그</label>
            <input id={`kept-tags-${index}`} type="text" readOnly value={item.tags} />
            <div className="actions">
              <button type="button" className="btn grow" onClick={() => copyKept("제목", item.title)}>
                제목 복사
              </button>
              <button type="button" className="btn grow" onClick={() => copyKept("본문", item.body)}>
                본문 복사
              </button>
              <button type="button" className="btn grow" onClick={() => copyKept("태그", item.tags)}>
                태그 복사
              </button>
            </div>
            <div className="actions">
              {editable && (
                <button type="button" className="btn grow" disabled={busy} onClick={() => refill(item)}>
                  내 내용으로 다시 채우기
                </button>
              )}
              <button
                type="button"
                className="btn danger grow"
                onClick={() => window.confirm("남겨 둔 내용을 버릴까요? 되돌릴 수 없어요.") && dropKept([item])}
              >
                버리기
              </button>
            </div>
          </details>
        ))}
      {!readOnly && kept.length > 0 && keptMessage && (
        <p className="notice" role="status">
          {keptMessage}
        </p>
      )}

      {working && (
        <section className="card" aria-live="polite">
          <h2>
            {post.revision_instruction
              ? "수정 요청을 반영하고 있어요"
              : post.status === "queued"
                ? "차례를 기다리고 있어요"
                : "AI가 초안을 쓰고 있어요"}
          </h2>
          {post.revision_instruction && (
            <p className="muted" style={{ margin: "0 0 4px" }}>
              &quot;{post.revision_instruction}&quot; {post.revision_target ? "(고른 부분만)" : "(글 전체)"}
            </p>
          )}
          {post.status === "generating" && worker?.state === "working" && worker.post_id === post.id && worker.message && (
            <p role="status" style={{ margin: "0 0 4px" }}>
              <b>{worker.message}</b>
              <span className="muted small"> (가게 정보 찾는 중… → 초안 쓰는 중…)</span>
            </p>
          )}
          <p className="card-sub">
            보통 1분 안에 끝나요. 이 화면은 자동으로 바뀌니 다른 일을 하다 와도 돼요.{" "}
            <b>{minutes < 1 ? "방금 시작" : `${minutes}분째`}</b>
          </p>
          {post.status === "queued" && post.error && (
            <p className="notice warn">글 쓰기가 잠시 멈춰 있어요: {post.error}</p>
          )}
          {loadError && (
            <p className="muted small" role="status">
              연결이 잠깐 끊겼어요. 다시 연결하는 중…
            </p>
          )}
          <WorkerNotice worker={worker} />
          {slow && !stuck && <p className="notice warn">평소보다 오래 걸려요. 조금 더 기다리거나 작성을 취소할 수 있어요.</p>}
          {!readOnly && (slow || stuck || (post.status === "queued" && post.error)) && (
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
        </section>
      )}

      {post.status === "failed" && !editingMemo && (
        <section className="card">
          <h2>초안을 만들지 못했어요</h2>
          <p className="notice error">{post.error || "알 수 없는 이유로 멈췄어요."}</p>
          {!readOnly && (
            <div className="actions">
              <button className="btn primary grow" disabled={busy} onClick={() => run(() => api.regenerate(id, undefined, post.updated_at))}>
                같은 메모로 다시 시도
              </button>
              <button className="btn grow" disabled={busy} onClick={startMemoEditing}>
                메모 고쳐서 다시 시도
              </button>
            </div>
          )}
        </section>
      )}

      {editingMemo && (post.status === "draft" || post.status === "failed") && (
        <section className="card" aria-labelledby="memo-heading">
          <h2 id="memo-heading">메모 고쳐서 처음부터 다시 쓰기</h2>
          {post.status === "draft" && (
            <p className="card-sub">지금 초안 대신 새 초안을 써요. 지금 글은 버전 기록에 남아서 다시 돌아갈 수 있어요.</p>
          )}
          <MemoFields value={memo} onChange={(text) => setMemo((current) => ({ ...current, ...text }))} idPrefix="memo-" trialLinked={post.trial_linked} />
          <details className="fold">
            <summary>
              꾸미기
              <span className="hint">선택 · 내 참고 블로그</span>
            </summary>
            <div style={{ padding: "4px 0 12px" }}>
              <DecorFields
                value={memo}
                onChange={(style) => setMemo((current) => ({ ...current, decor_style: style }))}
                disabled={busy}
                idPrefix="memo"
              />
            </div>
          </details>
          <details className="fold">
            <summary>
              가게 정보
              <span className="hint">선택 · 적은 칸만 정보 상자에</span>
            </summary>
            <div style={{ padding: "4px 0 12px" }}>
              <StoreInputs value={memo} onChange={(store) => setMemo((current) => ({ ...current, ...store }))} disabled={busy} idPrefix="memo-store" postId={post.id} />
            </div>
          </details>
          {post.photos.some((photo) => photo.note) && (
            <>
              <span className="label">
                사진별 메모
                <span className="hint">올릴 때 적은 그대로 다시 쓰기에 들어가요</span>
              </span>
              <PhotoNotes photos={post.photos} />
            </>
          )}
          <div className="actions">
            <button className="btn primary grow" disabled={busy} onClick={regenerateWithMemo}>
              이 메모로 다시 쓰기
            </button>
            <button className="btn grow" disabled={busy} onClick={() => setEditingMemo(false)}>
              그만두기
            </button>
          </div>
        </section>
      )}

      {!readOnly && post.status === "draft" && post.error && post.error !== dismissedError && post.error !== failedRevision?.message && (
        <div className="notice warn notice-row" role="status">
          <p>{post.error}</p>
          <button type="button" className="notice-close" onClick={() => setDismissedError(post.error)}>
            닫기
          </button>
        </div>
      )}

      {!readOnly && post.status === "approved" && !editing && (
        <div className="notice ok">
          <p>승인했어요. 아래 순서대로 네이버에 올리세요. AI에게 고치게 하거나 처음부터 다시 쓰려면 먼저 승인을 취소하세요.</p>
          <div className="actions">
            <button type="button" className="btn grow" onClick={() => reveal(publishRef.current, "start")}>
              복사하는 곳으로
            </button>
            <button type="button" className="btn grow" disabled={busy} onClick={() => run(() => api.unapprove(id))}>
              승인 취소 (다시 초안으로)
            </button>
          </div>
        </div>
      )}

      {!readOnly && post.status === "published" && (
        <div className="notice ok reveal-target" ref={publishedRef} tabIndex={-1}>
          <p>네이버에 올린 글이에요.</p>
          <label htmlFor="blog-url" style={{ display: "block", marginTop: 8 }}>
            네이버 글 주소
          </label>
          <input
            id="blog-url"
            type="url"
            inputMode="url"
            autoComplete="off"
            placeholder="https://blog.naver.com/..."
            value={blogUrl}
            maxLength={500}
            onChange={(e) => {
              setBlogUrl(e.target.value);
              setUrlMessage("");
            }}
          />
          <div className="actions" style={{ marginTop: 8 }}>
            <button
              type="button"
              className="btn small grow"
              disabled={busy || blogUrl.trim() === savedBlogUrl}
              onClick={saveBlogUrl}
            >
              {busy ? "저장하는 중" : blogUrl.trim() || !savedBlogUrl ? "주소 저장" : "주소 지우기"}
            </button>
          </div>
          {urlMessage && (
            <p className="hint" role="status" style={{ marginTop: 8 }}>
              {urlMessage}
            </p>
          )}
          {savedBlogUrl && (
            <p style={{ marginTop: 8 }}>
              <a href={post.blog_url} target="_blank" rel="noopener noreferrer">
              네이버에서 보기
            </a>
            </p>
          )}
          {confirmingUnpublish ? (
            <>
              <p style={{ marginTop: 6 }}>
                우리 앱에서만 &quot;승인됨&quot;으로 돌아가요. 네이버에 올린 글은 그대로 있으니 필요하면 네이버에서 직접 지워 주세요.
              </p>
              <div className="actions">
                <button className="btn primary grow" disabled={busy} onClick={unpublish}>
                  올리기 전으로 되돌리기
                </button>
                <button className="btn grow" disabled={busy} onClick={() => setConfirmingUnpublish(false)}>
                  그대로 두기
                </button>
              </div>
            </>
          ) : (
            <div className="actions">
              <button className="btn grow" disabled={busy} onClick={() => setConfirmingUnpublish(true)}>
                올림 취소
              </button>
            </div>
          )}
        </div>
      )}

      {!readOnly && post.status === "published" && <StyleSampleCard key={post.updated_at} postId={post.id} />}

      {(readOnly || post.status !== "published") && post.blog_url && (
        <p className="hint">
          <a href={post.blog_url} target="_blank" rel="noopener noreferrer">
              네이버에서 보기
            </a>
        </p>
      )}

      {hasDraft && !editing && (
        <article className="paper">
          {post.place && <p className="paper-category">{post.place}</p>}
          <h1 className="paper-title">{post.title || "(제목 없음)"}</h1>
          <div className="paper-meta">
            <span>{new Date(post.created_at).toLocaleDateString("ko-KR", { year: "numeric", month: "long", day: "numeric" })}</span>
            <span>사진 {post.photos.length}장</span>
            {decorLabel && <span>{decorLabel}</span>}
          </div>
          <BodyPreview body={post.body} photos={post.photos} ctx={post} />
          {post.tags.length > 0 && (
            <div className="paper-tags">
              {post.tags.map((tag) => (
                <span key={tag}>#{tag}</span>
              ))}
            </div>
          )}
          {post.photos.some((photo) => photo.note) && (
            <details>
              <summary>올릴 때 적은 사진 메모</summary>
              <PhotoNotes photos={post.photos} />
            </details>
          )}
        </article>
      )}

      {hasDraft && editing && (
        <section className="card" aria-labelledby="edit-heading">
          <div className="card-head">
            <h2 id="edit-heading">직접 고치기</h2>
            {dirty && <span className="muted small">저장 안 됨</span>}
          </div>
          <label htmlFor="title" style={{ marginTop: 8 }}>
            제목
          </label>
          <input id="title" type="text" value={draft.title} onChange={(e) => change({ ...draft, title: e.target.value })} />
          <label htmlFor="body">
            본문
            <span className="hint">빈 줄로 문단을 나눠요. 아래 기호를 쓰면 네이버에 붙여넣을 때 서식이 돼요.</span>
          </label>
          <textarea id="body" rows={18} value={draft.body} onChange={(e) => change({ ...draft, body: e.target.value })} />
          <details style={{ marginTop: 4 }}>
            <summary className="muted small" style={{ fontWeight: 700 }}>
              서식 기호 보기
            </summary>
            <dl style={{ display: "grid", gridTemplateColumns: "auto 1fr", gap: "4px 12px", margin: "4px 0 0", fontSize: 14 }}>
              {FORMAT_HELP.map(([code, meaning]) => (
                <div key={code} style={{ display: "contents" }}>
                  <dt>
                    <code>{code}</code>
                  </dt>
                  <dd style={{ margin: 0, color: "var(--muted)" }}>{meaning}</dd>
                </div>
              ))}
            </dl>
          </details>
          <label htmlFor="tags">
            태그
            <span className="hint">쉼표로 나눠요. 예: 수원맛집, 행궁동카페</span>
          </label>
          <input id="tags" type="text" value={draft.tags} onChange={(e) => change({ ...draft, tags: e.target.value })} />
          <p className="muted small" style={{ margin: "10px 0 0" }}>
            저장 전 글은 버전 기록에 남아요. 저장하지 않고 나가도 이 기기에 임시로 남아요.
          </p>
        </section>
      )}

      {!readOnly && hasDraft && !editingMemo && <StoreCard post={post} busy={busy} locked={editing} run={run} />}

      {!readOnly && !working && !editing && (
        <PhotoBlurPanel
          post={post}
          disabled={busy}
          onPhoto={(photo) =>
            setPost((current) =>
              current ? { ...current, photos: current.photos.map((p) => (p.id === photo.id ? { ...p, ...photo } : p)) } : current,
            )
          }
        />
      )}

      {/* 주요 동작: 휴대폰에서 아래에 붙는다 */}
      {hasDraft && editing && (
        <div className="dock">
          <button className="btn" disabled={busy} onClick={cancelEditing}>
            취소
          </button>
          <button className="btn primary" disabled={busy || !dirty} onClick={() => save()}>
            {busy ? "저장 중…" : "저장"}
          </button>
        </div>
      )}
      {!readOnly && post.status === "draft" && !editing && !editingMemo && (
        <div className="dock">
          <button className="btn" disabled={busy} onClick={startEditing}>
            직접 고치기
          </button>
          <button className="btn primary" disabled={busy} onClick={() => run(() => api.approve(id))}>
            승인하기
          </button>
        </div>
      )}
      {!readOnly && post.status === "approved" && !editing && (
        <div className="dock">
          <button className="btn" disabled={busy} onClick={startEditing}>
            직접 고치기
          </button>
          <button className="btn primary" disabled={busy} onClick={publish}>
            네이버에 올렸어요
          </button>
        </div>
      )}

      {!readOnly && post.status === "draft" && !editingMemo && (
        <RevisionPanel post={editing ? { ...post, body: draft.body } : post} busy={busy} dirty={dirty} send={sendRevision} failed={failedRevision} />
      )}

      {!readOnly && (post.status === "draft" || post.status === "approved") && !editingMemo && (
        <ProofreadPanel post={post} busy={busy} editing={editing} dirty={dirty} save={saveIfDirty} run={run} />
      )}

      {!readOnly && post.status === "draft" && !editingMemo && (
        <section className="card" aria-labelledby="restart-heading">
          <h2 id="restart-heading">처음부터 다시 쓰기</h2>
          <p className="card-sub">
            메모(감상, 강조할 점, 꾸미기)를 고쳐서 AI가 새 초안을 써요. 가게 정보만 바꿀 때는 위 가게 정보에서 고치면 돼요. 지금 초안을 조금 고치는 게 아니라 통째로 바꿔요.
          </p>
          {editing ? (
            <p className="muted small" style={{ margin: 0 }}>
              직접 고치는 중이에요. 저장하거나 취소한 뒤에 쓸 수 있어요.
            </p>
          ) : (
            <div className="actions" style={{ marginTop: 0 }}>
              <button className="btn grow" disabled={busy} onClick={startMemoEditing}>
                메모 고쳐서 다시 쓰기
              </button>
            </div>
          )}
        </section>
      )}

      {!readOnly && post.status === "draft" && !editing && !editingMemo && (
        <p className="muted small" style={{ margin: "4px 0 12px" }}>
          승인하면 제목·본문·태그 복사, 사진 저장, 대표 이미지 만들기가 열려요.
        </p>
      )}

      {!readOnly && shared && !editing && (
        <div className="reveal-target" ref={publishRef} tabIndex={-1}>
          <PublishSteps post={post} />
        </div>
      )}
      {/* 다른 사람 글은 초안이어도 복사할 수 있게 연다(대표 이미지 만들기와 진행 체크는 빼고) */}
      {readOnly && hasDraft && <PublishSteps post={post} readOnly />}

      {!readOnly && hasDraft && <VersionHistory post={post} busy={busy} run={run} />}

      {!readOnly && post.status !== "generating" && (
        <div style={{ marginTop: 24 }}>
          {confirmingDelete ? (
            <div className="confirm" role="alert">
              <p>사진과 글을 모두 지워요. 되돌릴 수 없어요.</p>
              <div className="actions">
                <button className="btn danger solid grow" disabled={busy} onClick={remove}>
                  삭제하기
                </button>
                <button className="btn grow" disabled={busy} onClick={() => setConfirmingDelete(false)}>
                  그만두기
                </button>
              </div>
            </div>
          ) : (
            <button type="button" className="link-btn danger" disabled={busy} onClick={() => setConfirmingDelete(true)}>
              이 글 삭제
            </button>
          )}
        </div>
      )}
    </main>
  );
}
