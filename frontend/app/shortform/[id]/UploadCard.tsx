"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { Button, buttonClass } from "@/components/ui/Button";
import { isConflict, shortformApi } from "@/lib/api";
import {
  fullText, uploadApi, uploadMoving, whenLabel,
  type Upload, type UploadField, type UploadPlatform, type UploadPreview, type UploadProblem, type UploadText,
} from "@/lib/api/social";
import { applyLeft, LeftEdits, useLeftEdits } from "@/lib/draft";
import { usePolling } from "@/lib/poll";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import { secondsLabel } from "../shortformText";
import css from "../shortform.module.css";
import type { StepProps } from "./common";

const SAVE_MS = 800;
const pick = (u: UploadText): UploadText => ({ title: u.title, description: u.description, hashtags: u.hashtags, synthetic: u.synthetic });
const same = (a: UploadText, b: UploadText) =>
  a.title === b.title && a.description === b.description && a.hashtags === b.hashtags && a.synthetic === b.synthetic;

/** 올릴 곳마다 다른 것(YoutubeUpload·InstagramUpload가 채운다) */
/** 남겨 둔 것에서 내가 고친 칸의 글(복사해 쓸 수 있게). */
function leftFields(value: UploadText, orig: UploadText): [string, string][] {
  const rows: [keyof UploadText, string][] = [["title", "제목"], ["description", "설명"], ["hashtags", "해시태그"], ["synthetic", "AI 표시"]];
  return rows
    .filter(([key]) => value[key] !== orig[key])
    .map(([key, label]) => [label, typeof value[key] === "boolean" ? (value[key] ? "켬" : "끔") : String(value[key])]);
}

export type UploadPlace = {
  key: UploadPlatform;
  /** 카드 제목 */
  heading: string;
  /** 문장에 넣는 이름("○○에", "○○를"로 이어진다) */
  name: string;
  /** 올리는 자리를 부르는 말 */
  account: string;
  /** 제목 칸 자리에 대신 적을 말(제목이 없는 곳) */
  noTitle?: string;
  /** 'AI로 만든 영상이라고 표시' 밑의 말 */
  aiHint: string;
  problems: (text: UploadText, limits: Upload["limits"]) => UploadProblem[];
  tagCount: (text: UploadText) => number;
  /** 막지는 않고 알려만 주는 말 */
  advice?: (text: UploadText, field: UploadField) => string;
  /** 고치는 화면 위쪽에 더 알릴 것 */
  notice?: (upload: Upload) => ReactNode;
  /** 올라간 뒤의 말 */
  done: (upload: Upload) => ReactNode;
  /** 더 확인할 것이 없는 visibility */
  settled: string[];
};

/** 앱에서 공개로 올리는 카드(#226·#266): 글 고치기(저절로 저장) → 올리기 전에 확인 → 올리기 → 결과. 주인에게만 그린다. */
export function UploadCard({ sf, place }: Pick<StepProps, "sf"> & { place: UploadPlace }) {
  const api = uploadApi[place.key];
  const [upload, setUpload] = useState<Upload | null>(null);
  const [text, setText] = useState<UploadText | null>(null);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const [preview, setPreview] = useState<UploadPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [reads, setReads] = useState(0);
  const saved = useRef<Upload | null>(null); // 서버에 있는 마지막 값
  const writing = useRef<UploadText | null>(null); // 화면에 적힌 값
  const saving = useRef<Promise<boolean> | null>(null);
  const confirmBox = useRef<HTMLElement>(null);

  // 저절로 저장이 안 된 채 나가면 이 기기에 남긴다
  const stash = useLeftEdits<UploadText>({
    scope: `upload-${place.key}`,
    id: sf.id,
    ready: Boolean(upload?.editable),
    server: upload ? pick(upload) : null,
    draft: text,
    orig: () => (saved.current ? pick(saved.current) : null),
    same,
  });
  const forget = useRef(stash.saved); // flush가 새로 만들어지지 않게(만들어지면 그때마다 저장한다)
  forget.current = stash.saved;

  const accept = useCallback((next: Upload, keepText = false) => {
    saved.current = next;
    setUpload(next);
    if (!keepText) {
      writing.current = pick(next);
      setText(pick(next));
    }
  }, []);

  /** 적힌 것을 모두 저장한다. 한 번에 하나씩 보내고, 그사이 더 적었으면 이어서 보낸다. 실패하면 false(적은 글은 화면에 남는다). */
  const flush = useCallback((): Promise<boolean> => {
    if (saving.current) return saving.current;
    const job = (async () => {
      while (saved.current && writing.current && saved.current.editable && !same(saved.current, writing.current)) {
        try {
          const sent = writing.current;
          accept(await api.save(sf.id, saved.current.version, sent), true);
          forget.current(sent);
          setError("");
        } catch (e) {
          if (isConflict(e)) setStale(true);
          setError((e as Error).message);
          return false;
        }
      }
      return true;
    })().finally(() => {
      saving.current = null;
    });
    saving.current = job;
    return job;
  }, [accept, api, sf.id]);

  // 처음과 숏폼이 바뀔 때 한 번, 올리는 중·확인 중이면 끝날 때까지 다시 읽는다
  usePolling(
    async (live) => {
      const next = await api.get(sf.id).catch((e) => {
        if (live() && !saved.current) setError((e as Error).message);
        throw e;
      });
      if (!live()) return false;
      if (saved.current === null) setError("");
      const dirty = Boolean(saved.current?.editable && next.editable && writing.current && !same(saved.current, writing.current));
      if (dirty && next.version !== saved.current?.version) setStale(true);
      else accept(next, dirty);
      return uploadMoving(next);
    },
    3000,
    { key: `${sf.id}:${sf.updated_at}:${reads}` },
  );

  const dirty = Boolean(upload?.editable && text && !same(upload, text));
  useEffect(() => {
    if (!dirty || stale) return;
    const timer = setTimeout(() => void flush(), SAVE_MS);
    return () => clearTimeout(timer);
  }, [dirty, stale, text, flush]);
  useEffect(() => () => void flush(), [flush]); // 다른 탭으로 옮길 때 남은 것도 저장
  useLeaveGuard(dirty, "아직 저장하지 못한 글이 있어요. 나갈까요?");
  useEffect(() => {
    if (preview) confirmBox.current?.focus();
  }, [preview]);

  /** 남겨 둔 고침을 칸에. 지금 고치던 것이 있으면 그것도 남긴다. */
  function resume(item: Parameters<typeof stash.drop>[0]) {
    const server = saved.current && pick(saved.current);
    if (!server) return;
    stash.drop(item);
    if (writing.current && !same(writing.current, server)) stash.keep(writing.current, server);
    edit(applyLeft(server, item));
  }

  function edit(change: Partial<UploadText>) {
    if (!writing.current) return;
    writing.current = { ...writing.current, ...change };
    setText(writing.current);
  }

  async function act(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const openConfirm = () =>
    act(async () => {
      if (await flush()) setPreview(await api.preview(sf.id));
    });

  const start = () =>
    act(async () => {
      if (!preview) return;
      try {
        accept(await api.start(sf.id, preview.seen));
      } finally {
        // 됐으면 결과로, 그사이 바뀌었으면 새로 읽어 다시 확인하게. 응답을 못 받았어도 서버에 있는 상태를 다시 읽는다
        setPreview(null);
        setReads((n) => n + 1);
      }
    });

  const headingId = `${place.key}-heading`;
  const heading = <h2 id={headingId}>{place.heading}</h2>;
  if (!upload || !text) {
    return (
      <section className="card" aria-labelledby={headingId}>
        {heading}
        {error ? <p className="notice error">{error}</p> : <p className="muted">불러오는 중…</p>}
      </section>
    );
  }

  const alert = error && (
    <div className="notice error" role="alert">
      <p>{error}</p>
      {stale && (
        <div className="actions">
          <Button
            small
            onClick={() =>
              act(async () => {
                accept(await api.get(sf.id));
                setStale(false);
              })
            }
          >
            새로 불러오기(여기서 고친 것은 버려요)
          </Button>
        </div>
      )}
    </div>
  );

  if (preview) {
    return (
      <section ref={confirmBox} tabIndex={-1} className="card" aria-labelledby={`${place.key}-confirm`} style={{ outline: "none" }}>
        <h2 id={`${place.key}-confirm`}>{place.name}에 공개로 올릴까요?</h2>
        <p className="notice warn">누르면 바로 누구나 볼 수 있어요.</p>
        <video className={css.video} src={shortformApi.videoUrl(sf)} controls playsInline preload="metadata" />
        <dl className={css.confirmList}>
          <dt>{place.account}</dt>
          <dd>{preview.channel_title}</dd>
          <dt>영상 길이</dt>
          <dd>{secondsLabel(preview.video_seconds)}</dd>
          {!place.noTitle && (
            <>
              <dt>제목</dt>
              <dd>{preview.title}</dd>
            </>
          )}
          <dt>설명</dt>
          <dd>{preview.description || "없음"}</dd>
          <dt>해시태그</dt>
          <dd>{preview.hashtags.join(" ") || "없음"}</dd>
          <dt>AI로 만든 영상 표시</dt>
          <dd>{preview.synthetic ? "켬" : "끔"}</dd>
        </dl>
        <div className="actions">
          <Button kind="primary" disabled={busy} onClick={start}>
            {busy ? "맡기는 중…" : `${place.name}에 공개로 올리기`}
          </Button>
          <Button disabled={busy} onClick={() => setPreview(null)}>
            돌아가서 고치기
          </Button>
        </div>
      </section>
    );
  }

  if (!upload.editable) {
    return (
      <section className="card" aria-labelledby={headingId}>
        {heading}
        <Progress upload={upload} place={place}>{upload.status === "done" && place.done(upload)}</Progress>
        {alert}
        {upload.status === "done" && upload.url && (
          <div className="actions">
            <a className={buttonClass("primary")} href={upload.url} target="_blank" rel="noopener noreferrer">
              {place.name}에서 보기
            </a>
          </div>
        )}
        {(upload.status === "unknown" || (upload.status === "done" && !upload.verifying && !place.settled.includes(upload.visibility))) && (
          <div className="actions">
            {upload.action === "reconnect" && upload.connection.state !== "connected" && (
              <Link className={buttonClass("primary")} href={`/account#${place.key}`}>
                {place.name} 다시 연결
              </Link>
            )}
            <Button
              disabled={busy}
              onClick={() =>
                act(async () => {
                  accept(await api.check(sf.id));
                  setReads((n) => n + 1);
                })
              }
            >
              다시 확인하기
            </Button>
          </div>
        )}
      </section>
    );
  }

  const problems = place.problems(text, upload.limits);
  const { connection } = upload;
  const connected = connection.state === "connected";
  const describe = (field: UploadField) => problems.filter((p) => p.field === field).map((p) => p.message).join(" ");
  const fields: { field: UploadField; label: string; hint?: string; count: string; rows: number }[] = [
    ...(place.noTitle ? [] : [{ field: "title" as const, label: "제목", count: `${text.title.trim().length} / ${upload.limits.title}`, rows: 2 }]),
    {
      field: "description",
      label: "설명",
      hint: "글자 수에는 맨 끝에 붙는 해시태그도 들어가요",
      count: `${fullText(text).length.toLocaleString("ko-KR")} / ${upload.limits.description.toLocaleString("ko-KR")}`,
      rows: 7,
    },
    { field: "hashtags", label: "해시태그", hint: "설명 끝에 붙어요. 빈칸으로 나눠 적어요", count: `${place.tagCount(text)}개`, rows: 2 },
  ];

  return (
    <section className="card" aria-labelledby={headingId}>
      {heading}
      {connected ? (
        <p className="card-sub" style={{ overflowWrap: "anywhere" }}>
          <span className="badge approved">연결됨</span> {connection.channel_title}
        </p>
      ) : (
        <div className="notice">
          <p>
            {connection.state === "lost" ? `${place.name} 연결이 풀렸어요. 다시 연결해 주세요.` : `아직 ${place.name}를 연결하지 않았어요.`} 글은 먼저 고쳐 둘 수 있어요.
          </p>
          <div className="actions">
            <Link className={buttonClass("secondary", { small: true })} href={`/account#${place.key}`}>
              {connection.state === "lost" ? `${place.name} 다시 연결` : `${place.name} 연결하러 가기`}
            </Link>
          </div>
        </div>
      )}
      {upload.status === "failed" && (
        <p className="notice error" role="alert">
          올리지 못했어요. {upload.error}
        </p>
      )}
      {place.notice?.(upload)}
      {alert}
      <LeftEdits items={stash.left} server={pick(upload)} same={same} fields={leftFields} onResume={resume} onDrop={stash.drop} disabled={busy} />
      {place.noTitle && <p className="hint">{place.noTitle}</p>}
      {fields.map(({ field, label, hint, count, rows }) => {
        const problem = describe(field);
        return (
          <div key={field}>
            <label htmlFor={`${place.key}-${field}`} className={css.countLabel}>
              <span>{label}</span>
              <span className={problem ? css.countOver : "hint"} style={{ margin: 0 }}>
                {count}
              </span>
            </label>
            <textarea
              id={`${place.key}-${field}`}
              rows={rows}
              value={text[field]}
              disabled={busy}
              aria-invalid={Boolean(problem)}
              aria-describedby={`${place.key}-${field}-note`}
              onChange={(e) => edit({ [field]: field === "title" ? e.target.value.replace(/\n/g, " ") : e.target.value })}
            />
            <p id={`${place.key}-${field}-note`} className={problem ? css.countOver : "hint"} style={{ margin: "4px 0 0" }}>
              {problem || place.advice?.(text, field) || hint}
            </p>
          </div>
        );
      })}
      <label className="check-row">
        <input type="checkbox" checked={text.synthetic} disabled={busy} onChange={(e) => edit({ synthetic: e.target.checked })} />
        AI로 만든 영상이라고 표시
        <span className="hint">{place.aiHint}</span>
      </label>
      <p className="hint" role="status" style={{ marginBottom: 0 }}>
        {dirty ? (error ? "아직 저장하지 못했어요" : "저장하는 중…") : upload.version ? "고친 글은 저절로 저장돼요 · 저장했어요" : "고치면 저절로 저장돼요"}
      </p>
      {(upload.blocked || (connected && connection.problem)) && <p className="notice warn">{upload.blocked || connection.problem}.</p>}
      <div className="actions">
        <Button
          kind="primary"
          disabled={busy || stale || !connected || Boolean(upload.blocked || connection.problem) || problems.length > 0}
          onClick={openConfirm}
        >
          {busy ? "확인하는 중…" : upload.status === "failed" ? "다시 올리기 전에 확인" : "올리기 전에 확인"}
        </Button>
      </div>
      <p className="hint" style={{ marginBottom: 0 }}>
        {problems.length > 0 ? "빨간 글자로 적힌 곳을 고치면 누를 수 있어요." : "바로 올라가지 않아요. 다음 화면에서 한 번 더 확인해요."}
      </p>
    </section>
  );
}

function Progress({ upload, place, children }: { upload: Upload; place: UploadPlace; children: ReactNode }) {
  const channel = upload.channel_title && ` · ${upload.channel_title}`;
  switch (upload.status) {
    case "queued":
      return (
        <div role="status">
          <p style={{ margin: 0 }}>
            <span className="badge queued">기다리는 중</span> 올릴 차례를 기다리고 있어요{channel}
          </p>
          <p className="hint" style={{ margin: "8px 0 0" }}>이 화면을 닫아도 차례가 되면 올라가요.</p>
        </div>
      );
    case "uploading": {
      const percent = Math.round(upload.progress * 100);
      return (
        <div role="status">
          <p style={{ margin: 0 }}>
            <span className="badge generating">올리는 중</span> {percent}%{channel}
          </p>
          <progress className={css.uploadBar} value={percent} max={100} aria-label="올린 만큼" />
          <p className="hint" style={{ margin: 0 }}>이 화면을 닫아도 계속 올라가요.</p>
        </div>
      );
    }
    case "processing":
      return (
        <div role="status">
          <p style={{ margin: 0 }}>
            <span className="badge generating">살펴보는 중</span> {place.name}가 영상을 살펴보고 있어요{channel}
          </p>
          <p className="hint" style={{ margin: "8px 0 0" }}>보통 몇 분 걸리고, 끝나면 공개로 올라가요. 이 화면을 닫아도 돼요.</p>
        </div>
      );
    case "checking":
      return (
        <p className="notice" role="status">
          올라갔는지 먼저 확인하고 있어요. 확인이 끝날 때까지 다시 올릴 수 없어요. 이 화면을 닫아도 돼요.
        </p>
      );
    case "unknown":
      return (
        <p className="notice warn" role="alert">
          {upload.error}
        </p>
      );
    default:
      return (
        <>
          <p style={{ margin: 0, overflowWrap: "anywhere" }}>
            <span className="badge published">올라감</span> {upload.uploaded_at && whenLabel(upload.uploaded_at)}
            {channel}
          </p>
          {children}
        </>
      );
  }
}
