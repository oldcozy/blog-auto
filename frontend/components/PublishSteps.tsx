"use client";

import { useEffect, useState, type ReactNode } from "react";

import { bodyAsHtml, bodyBlocks, bodyForPaste, colorSpots } from "@/components/BodyPreview";
import { CoverMaker } from "@/components/CoverMaker";
import type { Post } from "@/lib/api";
import { canCopyImage, copyImage, copyRich, copyText } from "@/lib/clipboard";
import { canShareFiles, fetchAsFile, shareFiles } from "@/lib/share";
import { readJson, writeJson } from "@/lib/storage";

type StepId = "title" | "body" | "tags" | "photos" | "cover";
const STEP_IDS: StepId[] = ["title", "body", "tags", "photos", "cover"];
const stepsKey = (postId: number) => `blog-auto:publish-steps:${postId}`;

/**
 * 네이버에 올리는 순서(제목 → 본문 → 태그 → 사진 → 대표 이미지).
 * 복사/저장/공유하면 자동으로 체크되고 손으로도 체크할 수 있다. 체크는 글별로 이 브라우저에만 기억한다.
 * readOnly(다른 사람 글): 제목·본문·태그 복사와 사진 저장만. 대표 이미지 만들기와 진행 체크는 없다.
 */
export function PublishSteps({ post, readOnly = false }: { post: Post; readOnly?: boolean }) {
  const [done, setDone] = useState<StepId[]>([]);
  const [message, setMessage] = useState<{ step: StepId; text: string; error?: boolean } | null>(null);
  const [canShare, setCanShare] = useState(false);
  const [photoFiles, setPhotoFiles] = useState<File[] | null>(null);
  const [preparing, setPreparing] = useState(false);
  const [canCopyPhoto, setCanCopyPhoto] = useState(false);

  useEffect(() => {
    const saved = readJson<StepId[]>(stepsKey(post.id));
    if (Array.isArray(saved)) setDone(saved.filter((id) => STEP_IDS.includes(id)));
    setCanShare(canShareFiles());
    setCanCopyPhoto(canCopyImage());
  }, [post.id]);

  // 사진이 바뀌면(드물다) 준비한 파일을 버린다
  const photoKey = post.photos.map((photo) => photo.url).join("|");
  useEffect(() => setPhotoFiles(null), [photoKey]);

  function setStep(step: StepId, checked: boolean) {
    setDone((current) => {
      const next = checked ? [...new Set([...current, step])] : current.filter((id) => id !== step);
      writeJson(stepsKey(post.id), next);
      return next;
    });
  }

  const mark = (step: StepId) => setStep(step, true);
  const say = (step: StepId, text: string, error = false) => setMessage({ step, text, error });

  async function copyPlain(step: StepId, label: string, text: string) {
    try {
      await copyText(text);
      say(step, `${label}을(를) 복사했어요. 네이버 글쓰기에 붙여넣으세요.`);
      mark(step);
    } catch {
      say(step, "복사하지 못했어요. 글자를 길게 눌러 직접 복사해 주세요.", true);
    }
  }

  async function copyBodyRich() {
    try {
      const rich = await copyRich(bodyAsHtml(post.body, post), bodyForPaste(post.body, post));
      say("body", rich ? "본문을 서식과 함께 복사했어요." : "이 브라우저는 서식 복사가 안 돼서 글자만 복사했어요.");
      mark("body");
    } catch {
      say("body", "복사하지 못했어요. '글자만 복사'를 눌러 보세요.", true);
    }
  }

  async function sharePhotos() {
    setPreparing(true);
    try {
      const files =
        photoFiles ??
        (await Promise.all(post.photos.map((photo) => fetchAsFile(photo.url, `사진${photo.position}.jpg`))));
      setPhotoFiles(files);
      const result = await shareFiles(files, "블로그 사진");
      if (result === "shared") {
        say("photos", `사진 ${files.length}장을 공유했어요. 사진 앱에 저장한 뒤 본문의 (사진 N) 자리에 넣어 주세요.`);
        mark("photos");
      } else if (result === "needs-tap") say("photos", "사진을 준비했어요. 공유 버튼을 한 번 더 눌러 주세요.");
      else if (result === "unsupported") say("photos", "이 브라우저는 여러 장 공유가 안 돼요. 아래에서 한 장씩 저장해 주세요.", true);
    } catch {
      say("photos", "사진을 공유하지 못했어요. 아래에서 한 장씩 저장해 주세요.", true);
    } finally {
      setPreparing(false);
    }
  }

  async function copyPhoto(photo: Post["photos"][number]) {
    try {
      await copyImage(photo.url);
      say("photos", `사진 ${photo.position}을(를) 복사했어요. 네이버 글쓰기의 (사진 ${photo.position}) 자리에 붙여넣으세요.`);
    } catch {
      say("photos", "사진을 복사하지 못했어요. 아래에서 저장해 주세요.", true);
    }
  }

  // 본문의 (사진 N) 나오는 순서대로. 본문에 없는 사진은 뒤에 붙인다
  const orderedPhotos = (() => {
    const byPosition = new Map(post.photos.map((photo) => [photo.position, photo]));
    const seen = new Set<number>();
    const list: Post["photos"] = [];
    for (const block of bodyBlocks(post.body, post)) {
      if (block.kind !== "photo" || seen.has(block.position)) continue;
      seen.add(block.position);
      const photo = byPosition.get(block.position);
      if (photo) list.push(photo);
    }
    return [...list, ...post.photos.filter((photo) => !seen.has(photo.position))];
  })();
  const spots = colorSpots(post.body, post);

  const tagsText = post.tags.map((tag) => `#${tag}`).join(" ");
  const count = done.length;

  const allSteps: { id: StepId; title: string; note?: string; body: ReactNode; extra?: ReactNode }[] = [
    {
      id: "title",
      title: "제목",
      body: (
        <div className="actions">
          <button type="button" className="btn grow" onClick={() => copyPlain("title", "제목", post.title)}>
            제목 복사
          </button>
        </div>
      ),
    },
    {
      id: "body",
      title: "본문",
      note: "소제목과 문단 서식이 함께 복사돼요. 휴대폰 앱에서 서식이 깨지면 글자만 복사를 쓰세요.",
      body: (
        <div className="actions">
          <button type="button" className="btn grow" onClick={copyBodyRich}>
            본문 복사 (서식 포함)
          </button>
          <button type="button" className="btn grow" onClick={() => copyPlain("body", "본문 글자", bodyForPaste(post.body, post))}>
            글자만 복사
          </button>
        </div>
      ),
      extra: (
        <>
          <p className="muted small" style={{ margin: "6px 0 0" }}>
            글자만 복사하면 색 글씨는 빠져요.
          </p>
          {spots.length > 0 && (
            <details style={{ marginTop: 8 }}>
              <summary className="muted small" style={{ fontWeight: 700 }}>
                색 칠할 곳 {spots.length}군데 (휴대폰 앱용)
              </summary>
              <p className="muted small" style={{ margin: "4px 0" }}>
                휴대폰 앱에 붙여 넣으면 색이 빠져요. 아래 문구를 찾아 직접 칠하세요. PC는 서식 복사로 색이 살아남아요.
              </p>
              <ol className="small" style={{ margin: 0, paddingLeft: 20 }}>
                {spots.map((spot, i) => (
                  <li key={i}>
                    {spot.paragraph}번째 문단 · “{spot.text}” · <b>{spot.color}</b>
                  </li>
                ))}
              </ol>
            </details>
          )}
        </>
      ),
    },
    {
      id: "tags",
      title: "태그",
      note: post.tags.length ? tagsText : readOnly ? "태그가 없어요." : "태그가 없어요. 수정에서 넣을 수 있어요.",
      body: post.tags.length ? (
        <div className="actions">
          <button type="button" className="btn grow" onClick={() => copyPlain("tags", "태그", tagsText)}>
            태그 복사
          </button>
        </div>
      ) : null,
    },
    {
      id: "photos",
      title: `사진 ${post.photos.length}장`,
      note: "본문의 (사진 N) 자리에 같은 번호 사진을 넣어요.",
      body: (
        <>
          {canShare && (
            <div className="actions">
              <button type="button" className="btn grow" disabled={preparing} onClick={sharePhotos}>
                {preparing ? "사진 준비 중…" : photoFiles ? `사진 ${photoFiles.length}장 공유하기` : `사진 ${post.photos.length}장 한 번에 공유`}
              </button>
            </div>
          )}
          {canCopyPhoto && (
            <div className="actions" style={{ marginTop: canShare ? 8 : 0, flexWrap: "wrap" }}>
              {orderedPhotos.map((photo) => (
                <button key={photo.id} type="button" className="btn" onClick={() => copyPhoto(photo)}>
                  사진 {photo.position} 복사
                </button>
              ))}
            </div>
          )}
          <details style={{ marginTop: canShare || canCopyPhoto ? 8 : 0 }} open={!canShare && !canCopyPhoto}>
            <summary className="muted small" style={{ fontWeight: 700 }}>
              한 장씩 저장
            </summary>
            <div className="thumbs" style={{ marginTop: 4 }}>
              {post.photos.map((photo) => (
                <a
                  key={photo.id}
                  className="thumb"
                  href={photo.url}
                  download={`사진${photo.position}.jpg`}
                  onClick={() => {
                    if (post.photos.length === 1) mark("photos");
                  }}
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={photo.url} alt={`사진 ${photo.position} 저장`} loading="lazy" />
                  <span className="order">{photo.position}</span>
                </a>
              ))}
            </div>
          </details>
        </>
      ),
    },
    {
      id: "cover",
      title: "대표 이미지",
      note: "글 맨 앞에 넣는 사진이에요. 없어도 올릴 수 있어요.",
      body: <CoverMaker key={post.id} post={post} onDone={() => mark("cover")} />,
    },
  ];

  const steps = readOnly ? allSteps.filter((step) => step.id !== "cover") : allSteps;

  if (readOnly) {
    return (
      <section className="card" aria-labelledby="publish-heading">
        <h2 id="publish-heading">복사하기</h2>
        <p className="card-sub" style={{ marginBottom: 0 }}>
          제목, 본문, 태그를 복사하고 사진을 저장할 수 있어요.
        </p>
        <ol className="steps">
          {steps.map((step, index) => (
            <li key={step.id} className="step">
              <span className="step-check">
                <span className="mark" aria-hidden="true">
                  {index + 1}
                </span>
              </span>
              <div className="step-body">
                <span className="step-title">{step.title}</span>
                {step.note && <p className="step-note">{step.note}</p>}
                {step.body}
                {step.extra}
                {message?.step === step.id && (
                  <p className={message.error ? "notice error" : "muted small"} role="status" style={{ margin: "8px 0 0" }}>
                    {message.text}
                  </p>
                )}
              </div>
            </li>
          ))}
        </ol>
      </section>
    );
  }

  return (
    <section className="card" aria-labelledby="publish-heading">
      <div className="card-head">
        <h2 id="publish-heading">{post.status === "published" ? "네이버에 올린 글" : "네이버에 올리기"}</h2>
        <span className="muted small" aria-live="polite">
          {count}/{STEP_IDS.length}
        </span>
      </div>
      <p className="card-sub" style={{ marginBottom: 0 }}>
        {post.status === "published"
          ? "다시 붙여넣어야 하면 여기서 그대로 복사하고 사진을 저장할 수 있어요."
          : "네이버 블로그 글쓰기 화면을 열어 두고 위에서부터 차례로 붙여넣으세요."}
      </p>
      <div className="progress" aria-hidden="true">
        <span style={{ width: `${(count / STEP_IDS.length) * 100}%` }} />
      </div>
      <ol className="steps">
        {steps.map((step, index) => {
          const checked = done.includes(step.id);
          return (
            <li key={step.id} className={`step${checked ? " done" : ""}`}>
              <label className="step-check">
                <input
                  type="checkbox"
                  className="sr-only"
                  checked={checked}
                  onChange={(e) => setStep(step.id, e.target.checked)}
                  aria-label={`${step.title} ${checked ? "끝냄" : "끝냈으면 체크"}`}
                />
                <span className="mark" aria-hidden="true">
                  {checked ? "✓" : index + 1}
                </span>
              </label>
              <div className="step-body">
                <span className="step-title">{step.title}</span>
                {step.note && <p className="step-note">{step.note}</p>}
                {step.body}
                {step.extra}
                {message?.step === step.id && (
                  <p className={message.error ? "notice error" : "muted small"} role="status" style={{ margin: "8px 0 0" }}>
                    {message.text}
                  </p>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
