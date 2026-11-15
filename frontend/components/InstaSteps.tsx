"use client";

import { useEffect, useState, type ReactNode } from "react";

import type { RenderedCard } from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { canShareFiles, fetchAsFile, shareFiles } from "@/lib/share";
import { readJson, writeJson } from "@/lib/storage";

type StepId = "cards" | "caption" | "post";
const STEP_IDS: StepId[] = ["cards", "caption", "post"];
const stepsKey = (collectionId: number) => `blog-auto:insta-steps:${collectionId}`;
const cardFileName = (index: number) => `카드${String(index + 1).padStart(2, "0")}.jpg`;

/**
 * 인스타에 올리는 순서(카드 저장/공유 → 캡션 복사 → 인스타 앱에서 게시).
 * 공유/복사하면 자동으로 체크되고 손으로도 체크할 수 있다. 체크는 모음별로 이 브라우저에만 기억한다.
 */
export function InstaSteps({
  collectionId,
  cards,
  stale,
  captionText,
  unsaved,
}: {
  collectionId: number;
  cards: RenderedCard[] | null;
  stale: boolean; // 카드가 지금 문구와 다름
  captionText: string; // 캡션 + 해시태그
  unsaved: boolean; // 저장하지 않은 수정이 있음
}) {
  const [done, setDone] = useState<StepId[]>([]);
  const [message, setMessage] = useState<{ step: StepId; text: string; error?: boolean } | null>(null);
  const [canShare, setCanShare] = useState(false);
  const [files, setFiles] = useState<File[] | null>(null);
  const [preparing, setPreparing] = useState(false);

  useEffect(() => {
    const saved = readJson<StepId[]>(stepsKey(collectionId));
    if (Array.isArray(saved)) setDone(saved.filter((id) => STEP_IDS.includes(id)));
    setCanShare(canShareFiles());
  }, [collectionId]);

  // 카드를 새로 만들면 준비해 둔 파일을 버린다
  const cardsKey = (cards ?? []).map((card) => card.url).join("|");
  useEffect(() => setFiles(null), [cardsKey]);

  function setStep(step: StepId, checked: boolean) {
    setDone((current) => {
      const next = checked ? [...new Set([...current, step])] : current.filter((id) => id !== step);
      writeJson(stepsKey(collectionId), next);
      return next;
    });
  }
  const mark = (step: StepId) => setStep(step, true);
  const say = (step: StepId, text: string, error = false) => setMessage({ step, text, error });

  async function shareCards() {
    if (!cards?.length) return;
    setPreparing(true);
    try {
      const ready = files ?? (await Promise.all(cards.map((card, index) => fetchAsFile(card.url, cardFileName(index)))));
      setFiles(ready);
      const result = await shareFiles(ready, "인스타 카드");
      if (result === "shared") {
        say("cards", `카드 ${ready.length}장을 공유했어요. 사진 앱에 저장해 두면 인스타에서 순서대로 고를 수 있어요.`);
        mark("cards");
      } else if (result === "needs-tap") say("cards", "카드를 준비했어요. 공유 버튼을 한 번 더 눌러 주세요.");
      else if (result === "unsupported") say("cards", "이 브라우저는 여러 장 공유가 안 돼요. 아래에서 한 장씩 저장해 주세요.", true);
    } catch {
      say("cards", "카드를 공유하지 못했어요. 아래에서 한 장씩 저장해 주세요.", true);
    } finally {
      setPreparing(false);
    }
  }

  async function copyCaption() {
    try {
      await copyText(captionText);
      say("caption", "캡션과 해시태그를 복사했어요. 인스타 캡션 칸에 붙여넣으세요.");
      mark("caption");
    } catch {
      say("caption", "복사하지 못했어요. 아래 캡션을 길게 눌러 직접 복사해 주세요.", true);
    }
  }

  const count = done.length;
  const hasCards = Boolean(cards?.length);

  const steps: { id: StepId; title: string; note?: string; body: ReactNode }[] = [
    {
      id: "cards",
      title: hasCards ? `카드 ${cards!.length}장 저장` : "카드 저장",
      note: !hasCards
        ? "먼저 위에서 카드를 만들어 주세요."
        : stale
          ? "문구를 고친 뒤라 카드가 예전 내용이에요. 카드를 다시 만든 뒤 저장하세요."
          : "인스타에 올릴 순서대로 저장돼요.",
      body: hasCards ? (
        <>
          {canShare && (
            <div className="actions">
              <button type="button" className="btn grow" disabled={preparing} onClick={shareCards}>
                {preparing ? "카드 준비 중…" : files ? `카드 ${files.length}장 공유하기` : `카드 ${cards!.length}장 한 번에 공유`}
              </button>
            </div>
          )}
          <details style={{ marginTop: canShare ? 8 : 0 }} open={!canShare}>
            <summary className="muted small" style={{ fontWeight: 700 }}>
              한 장씩 저장
            </summary>
            <div className="thumbs card-thumbs" style={{ marginTop: 4 }}>
              {cards!.map((card, index) => (
                <a
                  key={card.url}
                  className="thumb"
                  href={card.url}
                  download={cardFileName(index)}
                  onClick={() => {
                    if (index === cards!.length - 1) mark("cards");
                  }}
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={card.url} alt={`${index + 1}번째 카드 저장`} loading="lazy" />
                  <span className="order">{index + 1}</span>
                </a>
              ))}
            </div>
          </details>
        </>
      ) : null,
    },
    {
      id: "caption",
      title: "캡션 복사",
      note: unsaved ? "저장하지 않은 수정도 그대로 복사돼요." : "해시태그까지 한 번에 복사돼요.",
      body: (
        <>
          <div className="actions">
            <button type="button" className="btn grow" disabled={!captionText.trim()} onClick={copyCaption}>
              캡션 + 해시태그 복사
            </button>
          </div>
          {captionText.trim() && (
            <details style={{ marginTop: 8 }}>
              <summary className="muted small" style={{ fontWeight: 700 }}>
                복사될 내용 보기
              </summary>
              <p className="caption-preview">{captionText}</p>
            </details>
          )}
        </>
      ),
    },
    {
      id: "post",
      title: "인스타 앱에서 게시",
      note: "인스타 앱에서 + → 게시물 → 저장한 카드를 1번부터 순서대로 여러 장 고르고, 캡션 칸에 붙여넣은 뒤 공유해요. 끝나면 체크해 두세요.",
      body: null,
    },
  ];

  return (
    <section className="card" id="insta-steps" aria-labelledby="insta-heading">
      <div className="card-head">
        <h2 id="insta-heading">인스타에 올리기</h2>
        <span className="muted small" aria-live="polite">
          {count}/{STEP_IDS.length}
        </span>
      </div>
      <p className="card-sub" style={{ marginBottom: 0 }}>
        인스타 앱은 직접 열어서 올려요. 위에서부터 차례로 하면 돼요.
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
                {step.note && <p className={`step-note${stale && step.id === "cards" ? " warn-text" : ""}`}>{step.note}</p>}
                {step.body}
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
