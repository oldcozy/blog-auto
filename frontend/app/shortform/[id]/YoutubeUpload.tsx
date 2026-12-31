"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { Button, buttonClass } from "@/components/ui/Button";
import { isConflict, shortformApi } from "@/lib/api";
import {
  fullText, tagCount, uploadApi, uploadMoving, uploadProblems, whenLabel,
  type UploadField, type UploadPreview, type UploadText, type YoutubeUpload as Upload,
} from "@/lib/api/social";
import { usePolling } from "@/lib/poll";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import { secondsLabel } from "../shortformText";
import css from "../shortform.module.css";
import type { StepProps } from "./common";

const SAVE_MS = 800;
const pick = (u: UploadText): UploadText => ({ title: u.title, description: u.description, hashtags: u.hashtags, synthetic: u.synthetic });
const same = (a: UploadText, b: UploadText) =>
  a.title === b.title && a.description === b.description && a.hashtags === b.hashtags && a.synthetic === b.synthetic;

/** 유튜브 쇼츠에 공개로 올리기(#226): 글 고치기(저절로 저장) → 올리기 전에 확인 → 올리기 → 결과. 주인에게만 그린다. */
export function YoutubeUpload({ sf }: Pick<StepProps, "sf">) {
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
          accept(await uploadApi.save(sf.id, saved.current.version, writing.current), true);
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
  }, [accept, sf.id]);

  // 처음과 숏폼이 바뀔 때 한 번, 올리는 중·확인 중이면 끝날 때까지 다시 읽는다
  usePolling(
    async (live) => {
      const next = await uploadApi.get(sf.id).catch((e) => {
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
      if (await flush()) setPreview(await uploadApi.preview(sf.id));
    });

  const start = () =>
    act(async () => {
      if (!preview) return;
      try {
        accept(await uploadApi.start(sf.id, preview.seen));
      } finally {
        // 됐으면 결과로, 그사이 바뀌었으면 새로 읽어 다시 확인하게. 응답을 못 받았어도 서버에 있는 상태를 다시 읽는다
        setPreview(null);
        setReads((n) => n + 1);
      }
    });

  const heading = <h2 id="youtube-heading">유튜브 쇼츠</h2>;
  if (!upload || !text) {
    return (
      <section className="card" aria-labelledby="youtube-heading">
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
                accept(await uploadApi.get(sf.id));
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
      <section ref={confirmBox} tabIndex={-1} className="card" aria-labelledby="youtube-confirm" style={{ outline: "none" }}>
        <h2 id="youtube-confirm">유튜브에 공개로 올릴까요?</h2>
        <p className="notice warn">누르면 바로 누구나 볼 수 있어요.</p>
        <video className={css.video} src={shortformApi.videoUrl(sf)} controls playsInline preload="metadata" />
        <dl className={css.confirmList}>
          <dt>채널</dt>
          <dd>{preview.channel_title}</dd>
          <dt>영상 길이</dt>
          <dd>{secondsLabel(preview.video_seconds)}</dd>
          <dt>제목</dt>
          <dd>{preview.title}</dd>
          <dt>설명</dt>
          <dd>{preview.description || "없음"}</dd>
          <dt>해시태그</dt>
          <dd>{preview.hashtags.join(" ") || "없음"}</dd>
          <dt>AI로 만든 영상 표시</dt>
          <dd>{preview.synthetic ? "켬" : "끔"}</dd>
        </dl>
        <div className="actions">
          <Button kind="primary" disabled={busy} onClick={start}>
            {busy ? "맡기는 중…" : "유튜브에 공개로 올리기"}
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
      <section className="card" aria-labelledby="youtube-heading">
        {heading}
        <Progress upload={upload} />
        {alert}
        {upload.status === "done" && upload.url && (
          <div className="actions">
            <a className={buttonClass("primary")} href={upload.url} target="_blank" rel="noopener noreferrer">
              유튜브에서 보기
            </a>
          </div>
        )}
        {(upload.status === "unknown" || (upload.status === "done" && !upload.verifying && upload.visibility !== "public")) && (
          <div className="actions">
            {upload.action === "reconnect" && upload.connection.state !== "connected" && (
              <Link className={buttonClass("primary")} href="/account#youtube">
                유튜브 다시 연결
              </Link>
            )}
            <Button
              disabled={busy}
              onClick={() =>
                act(async () => {
                  accept(await uploadApi.check(sf.id));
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

  const problems = uploadProblems(text, upload.limits);
  const { connection } = upload;
  const connected = connection.state === "connected";
  const describe = (field: UploadField) => problems.filter((p) => p.field === field).map((p) => p.message).join(" ");
  const fields: { field: UploadField; label: string; hint?: string; count: string; rows: number }[] = [
    { field: "title", label: "제목", count: `${text.title.trim().length} / ${upload.limits.title}`, rows: 2 },
    {
      field: "description",
      label: "설명",
      hint: "글자 수에는 맨 끝에 붙는 해시태그도 들어가요",
      count: `${fullText(text).length.toLocaleString("ko-KR")} / ${upload.limits.description.toLocaleString("ko-KR")}`,
      rows: 7,
    },
    { field: "hashtags", label: "해시태그", hint: "설명 끝에 붙어요. 빈칸으로 나눠 적어요", count: `${tagCount(text)}개`, rows: 2 },
  ];

  return (
    <section className="card" aria-labelledby="youtube-heading">
      {heading}
      {connected ? (
        <p className="card-sub" style={{ overflowWrap: "anywhere" }}>
          <span className="badge approved">연결됨</span> {connection.channel_title}
        </p>
      ) : (
        <div className="notice">
          <p>
            {connection.state === "lost" ? "유튜브 연결이 풀렸어요. 다시 연결해 주세요." : "아직 유튜브를 연결하지 않았어요."} 글은 먼저 고쳐 둘 수 있어요.
          </p>
          <div className="actions">
            <Link className={buttonClass("secondary", { small: true })} href="/account#youtube">
              {connection.state === "lost" ? "유튜브 다시 연결" : "유튜브 연결하러 가기"}
            </Link>
          </div>
        </div>
      )}
      {upload.status === "failed" && (
        <p className="notice error" role="alert">
          올리지 못했어요. {upload.error}
        </p>
      )}
      {alert}
      {fields.map(({ field, label, hint, count, rows }) => {
        const problem = describe(field);
        return (
          <div key={field}>
            <label htmlFor={`youtube-${field}`} className={css.countLabel}>
              <span>{label}</span>
              <span className={problem ? css.countOver : "hint"} style={{ margin: 0 }}>
                {count}
              </span>
            </label>
            <textarea
              id={`youtube-${field}`}
              rows={rows}
              value={text[field]}
              disabled={busy}
              aria-invalid={Boolean(problem)}
              aria-describedby={`youtube-${field}-note`}
              onChange={(e) => edit({ [field]: field === "title" ? e.target.value.replace(/\n/g, " ") : e.target.value })}
            />
            <p id={`youtube-${field}-note`} className={problem ? css.countOver : "hint"} style={{ margin: "4px 0 0" }}>
              {problem || hint}
            </p>
          </div>
        );
      })}
      <label className="check-row">
        <input type="checkbox" checked={text.synthetic} disabled={busy} onChange={(e) => edit({ synthetic: e.target.checked })} />
        AI로 만든 영상이라고 표시
        <span className="hint">유튜브의 &apos;변경되거나 합성된 콘텐츠&apos;를 켜요</span>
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

const NOT_PUBLIC: Record<string, string> = {
  private: "올라갔지만 유튜브가 비공개로 두었어요. 다른 사람은 볼 수 없어요. 유튜브 스튜디오에서 공개로 바꿔 주세요.",
  unlisted: "올라갔지만 일부 공개예요. 주소를 아는 사람만 볼 수 있어요. 유튜브 스튜디오에서 공개로 바꿔 주세요.",
  rejected: "유튜브가 이 영상을 처리하지 못했거나 받아 주지 않았어요. 유튜브 스튜디오에서 까닭을 봐 주세요.",
  missing: "올렸는데 지금 유튜브에서 이 영상이 보이지 않아요. 유튜브 스튜디오에서 확인해 주세요.",
};

/** 비공개로 '잠긴' 영상(유튜브 도움말 7300965, 2026-12-31 확인): 항소가 받아들여지기 전에는 공개로 못 바꾸고, 항소할 수 없으면 직접 다시 올려야 한다. */
const LOCKED_STEPS = [
  "유튜브가 보낸 이메일이나 유튜브 스튜디오에서 잠근 까닭을 봐 주세요.",
  "스튜디오에서 '항소'(다시 봐 달라는 요청)를 해 주세요. 받아들여지면 그때 직접 공개로 바꾸면 돼요.",
  "항소할 수 없다고 나오면 아래에서 영상을 내려받아 유튜브 앱에서 직접 올려 주세요.",
];

function Progress({ upload }: { upload: Upload }) {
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
          {upload.visibility === "public" ? (
            <p className="notice ok">공개로 올라갔어요. 누구나 볼 수 있어요.</p>
          ) : NOT_PUBLIC[upload.visibility] ? (
            <div className="notice warn" role="alert">
              <p style={{ margin: 0 }}>{NOT_PUBLIC[upload.visibility]}</p>
              {upload.visibility === "private" && (
                <>
                  <p style={{ margin: "10px 0 0" }}>공개로 바꿀 수 없으면 유튜브가 잠근 영상이에요. 이렇게 해 주세요.</p>
                  <ol style={{ margin: "4px 0 0", paddingLeft: 20 }}>
                    {LOCKED_STEPS.map((step) => (
                      <li key={step}>{step}</li>
                    ))}
                  </ol>
                </>
              )}
            </div>
          ) : (
            <p className="notice" role="status">
              {upload.verifying ? "공개로 되었는지 유튜브에서 확인하고 있어요." : "올라갔어요. 공개로 되었는지는 확인하지 못했어요. 유튜브에서 직접 봐 주세요."}
            </p>
          )}
        </>
      );
  }
}
