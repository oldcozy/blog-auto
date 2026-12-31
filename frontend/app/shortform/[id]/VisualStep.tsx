"use client";

import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ApiError, SHORTFORM_LIMITS, SHORTFORM_UPLOAD, shortformApi, type Shortform, type ShortformAsset, type ShortformScene, type ShortformVisual } from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { DraftKept, DraftNotice, useDraft, usePanelFocus, type Draft } from "@/lib/draft";

import css from "../shortform.module.css";
import { VISUAL_KIND_LABEL, isDoll, ownPicture, plainText, objectParticle, secondsLabel, shotLabel, towardParticle } from "../shortformText";
import { DraftClear } from "./DraftClear";
import { aiFillable, aiImageApi, aiRedrawable, needsShotPlan, pendingImages, withReveal } from "./aiImages";
import { AccentPicker, hasAccent } from "./AccentPicker";
import { BulkList, FillAction, OrderEditor } from "./BulkUpload";
import type { StepProps } from "./common";
import { reasonText } from "./ways";
import { LoginHint } from "./LoginHint";
import { LookCard } from "./LookCard";
import { DollWaiting, Looked, RemakeAll, RemakeScene } from "./DollCard";
import { More } from "./More";
import { MotionChoice } from "./MotionCard";
import { MuseNarration } from "./NarrationCard";
import { SceneViewer, thumbButtonClass, type ViewerItem } from "./SceneViewer";
import { StepAction, jumpTo, type Blocked } from "./StepAction";
import { ChangeFold, changeLine } from "./StepBack";

/** 그림·영상을 바꿀 수 있는 상태(서버 assets.EDIT_STATES). 영상 확인에서 바꾸면 그림·목소리 고르기로 돌아간다. */
const ASSET_EDIT = new Set(["voice_wait", "final_review"]);
/** 목소리를 바꿀 수 없는 상태(서버 api._voice_editable). */
const VOICE_LOCKED = new Set(["voice_queued", "voice_working", "render_queued", "rendering", "approved", "cancelled"]);

type VoiceMode = "upload" | "ai" | "none";

/** AI 그림 줄의 상태 문구(대기·만드는 중). 그 밖이면 빈 값. 인형 장면은 짜는 중 → 보고 고치는 중 → 그리는 중(서버 doll.scene_view, #186). */
function drawingLabel(sf: Shortform, asset: ShortformAsset | undefined): string {
  if (asset?.kind === "doll" && (asset.status === "queued" || asset.status === "working")) {
    return sf.motion?.scenes.find((s) => s.n === asset.scene_no && s.state === "working")?.label || "장면 짜는 중";
  }
  if (asset?.status === "queued") return "AI 그림 차례 기다리는 중";
  if (asset?.status === "working") return "AI 그림 그리는 중";
  return "";
}

/** 크게 보기로 넘겨 볼 장면들(파일이 있는 것만, 장면 차례대로). 속 그림(#140)은 앞 그림 바로 다음. */
function viewerItems(sf: Shortform): ViewerItem[] {
  return sf.visuals
    .filter((v) => v.has_file)
    .flatMap((v) => {
      const front = {
        n: v.n,
        src: shortformApi.scene.fileUrl(sf.id, v.n, v.file_v),
        video: v.asset_kind === "upload_video",
        shot: shotLabel(sf.scenes.find((s) => s.n === v.n)?.visual?.shot),
      };
      return v.after?.has_file ? [front, { n: v.n, src: afterSrc(sf, v), video: false, shot: "속 그림" }] : [front];
    });
}

const afterSrc = (sf: Shortform, v: ShortformVisual, small = false) => shortformApi.scene.afterUrl(sf.id, v.n, v.after?.file_v ?? "", small);

type AfterProps = { sf: Shortform; visual: ShortformVisual; editable: boolean; aiOn: boolean; busy: boolean; run: StepProps["run"] };

const hasAfter = (sf: Shortform, visual: ShortformVisual) =>
  !(isDoll(sf) || !visual.reveal || visual.asset_kind === "card" || visual.asset_kind.startsWith("upload"));

/** 속 그림의 버튼. 할 일이 남았으면(없거나 실패) 속 그림 옆에, 다 됐으면 [더보기] 안에 둔다(#205). */
function AfterButtons({ sf, visual, editable, aiOn, busy, run }: AfterProps) {
  const { after } = visual;
  const canMake = aiOn && visual.ready;
  if (!editable || !(after || canMake)) return null;
  return (
    <div className="actions" style={{ marginTop: 6 }}>
      {(after ? aiOn : canMake) && (
        <Button small grow={false} disabled={busy} onClick={() => run(() => shortformApi.scene.redrawAfter(sf, visual.n))}>
          {after ? "속 그림 다시" : "속 그림 만들기"}
        </Button>
      )}
      <ConfirmButton
        label="속 그림 빼기"
        what={`장면 ${visual.n}의 속 그림을 버려요. 앞 그림은 그대로 두고, 다시 그려도 속 그림은 만들지 않아요.`}
        disabled={busy}
        onConfirm={() => run(() => shortformApi.scene.removeAfter(sf, visual.n))}
      />
    </div>
  );
}

/** 속이 드러나는 장면의 두 번째 그림(#140): 작게 보여 주고, 그것만 다시 만들거나 뺄 수 있다. */
function AfterPicture({ onOpen, ...props }: AfterProps & { onOpen?: (src: string) => void }) {
  const { sf, visual } = props;
  const { after } = visual;
  if (!hasAfter(sf, visual)) return null;
  const src = after?.has_file ? afterSrc(sf, visual) : "";
  const state =
    after?.status === "done"
      ? after.error || "겉이 걷히며 보일 속 그림이에요."
      : after?.status === "failed"
        ? `속 그림을 만들지 못해 앞 그림만 써요. (${after.error})`
        : after?.status === "working"
          ? "속 그림 그리는 중"
          : after || !visual.ready
            ? "앞 그림을 다 그리면 속 그림도 만들어요."
            : "속 그림이 아직 없어요. 앞 그림은 그대로 두고 속 그림만 만들 수 있어요.";
  return (
    <div className={css.after}>
      {src && (
        <button type="button" className={thumbButtonClass} aria-label={`장면 ${visual.n} 속 그림 크게 보기`} onClick={() => onOpen?.(src)}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img className={css.afterMedia} src={afterSrc(sf, visual, true)} alt={`장면 ${visual.n} 속 그림`} loading="lazy" />
        </button>
      )}
      <div style={{ minWidth: 0 }}>
        <p className="muted small" style={{ margin: 0 }} role={after?.status === "working" ? "status" : undefined}>
          {state}
        </p>
        {after?.status !== "done" && <AfterButtons {...props} />}
      </div>
    </div>
  );
}

function Media({ sf, visual, asset, onOpen }: { sf: Shortform; visual: ShortformVisual; asset?: ShortformAsset; onOpen?: (src: string) => void }) {
  if (!visual.has_file) {
    const drawing = drawingLabel(sf, asset);
    return (
      <span className={css.visualEmpty} role={drawing ? "status" : undefined}>
        {drawing || (visual.asset_kind === "card" ? "카드 그리는 중" : "비어 있음")}
      </span>
    );
  }
  const src = shortformApi.scene.fileUrl(sf.id, visual.n, visual.file_v); // 크게 보기는 원본
  const video = visual.asset_kind === "upload_video";
  const media = video ? (
    <video className={css.visualMedia} src={src} muted playsInline preload="metadata" />
  ) : (
    // eslint-disable-next-line @next/next/no-img-element
    <img className={css.visualMedia} src={shortformApi.scene.fileUrl(sf.id, visual.n, visual.file_v, true)} alt={`장면 ${visual.n} 그림`} loading="lazy" />
  );
  if (!onOpen) return media;
  return (
    <button
      type="button"
      className={thumbButtonClass}
      aria-label={`장면 ${visual.n} ${video ? "영상 조각" : "그림"} 크게 보기`}
      onClick={() => onOpen(src)}
    >
      {media}
    </button>
  );
}

/** 올린 조각을 장면 길이에 맞춘 것을 사실대로: 만든 영상에 들어간 배속인지, 다시 만들어야 맞춰지는지(#145). */
function fitText(plan: NonNullable<ShortformVisual["video_plan"]>): string {
  if (plan.failed) return " · 맞추지 못해 원래 속도로 넣음";
  if (plan.unfitted) return " · 다시 만들면 맞춰져요";
  if (plan.speed === 1) return "";
  return plan.made ? ` · ${plan.speed.toFixed(2)}배로 맞춤` : ` · 만들 때 ${plan.speed.toFixed(2)}배로 맞춰요`;
}

function CardForm({ visual, main, sub, busy, onSave, onClose }: { visual: ShortformVisual; main: Draft; sub: Draft; busy: boolean; onSave: () => void; onClose: () => void }) {
  return (
    <>
      <label htmlFor={`card-main-${visual.n}`}>
        큰 글자 <span className="hint">숫자·연도·짧은 문구, 비우면 장면에서 골라요</span>
      </label>
      <input id={`card-main-${visual.n}`} type="text" {...main.input} />
      <DraftNotice draft={main} />
      <label htmlFor={`card-sub-${visual.n}`} style={{ marginTop: 8 }}>
        작은 글자 <span className="hint">선택</span>
      </label>
      <input id={`card-sub-${visual.n}`} type="text" {...sub.input} />
      <DraftNotice draft={sub} />
      <div className="actions" style={{ marginTop: 8 }}>
        <Button small disabled={busy} onClick={onSave}>
          글자 카드로
        </Button>
        <Button small disabled={busy} onClick={onClose}>
          닫기
        </Button>
        <DraftClear fields={[[main, visual.card?.main ?? ""], [sub, visual.card?.sub ?? ""]]} inputId={`card-main-${visual.n}`} disabled={busy} />
      </div>
    </>
  );
}

function SceneVisual({ sf, visual, text, scene, accentEditable, editable, aiOn, busy, run, onError, onOpen }: {
  sf: Shortform;
  visual: ShortformVisual;
  text: string;
  scene?: ShortformScene;
  /** 강조 색은 영상 확인에서도 바꿀 수 있다(바꾸면 영상을 다시 만든다) */
  accentEditable: boolean;
  editable: boolean;
  /** AI 그림을 만들 수 있으면 true(서버 usage.image_off가 빔) */
  aiOn: boolean;
  busy: boolean;
  run: StepProps["run"];
  onError: (message: string) => void;
  /** 그림을 누르면 크게 보기(그 그림 주소) */
  onOpen?: (src: string) => void;
}) {
  const videoInput = useRef<HTMLInputElement>(null);
  const imageInput = useRef<HTMLInputElement>(null);
  const [cardOpen, setCardOpen] = useState(false);
  const cardMain = useDraft(`${sf.id}:card-main:${text}`, visual.card?.main ?? "", SHORTFORM_LIMITS.cardMainMax);
  const cardSub = useDraft(`${sf.id}:card-sub:${text}`, visual.card?.sub ?? "", SHORTFORM_LIMITS.cardSubMax);
  const cardPanel = usePanelFocus<HTMLDivElement>(cardOpen, `card-open-${visual.n}`);
  const saveCard = async () => {
    if (!(await run(() => shortformApi.scene.card(sf, visual.n, cardMain.text.trim(), cardSub.text.trim())))) return;
    setCardOpen(false);
    cardMain.clear();
    cardSub.clear();
  };
  const [progress, setProgress] = useState<number | null>(null);
  const [fileError, setFileError] = useState(""); // 고른 파일을 못 받은 까닭(그 장면에 보인다)
  const [copied, setCopied] = useState(false);
  const canFix = sf.can_edit && (aiOn || isDoll(sf)); // 이 장면을 다시 그릴 수 있는 편인가(지금이 아니어도)
  const wanted = VISUAL_KIND_LABEL[visual.kind] ?? visual.kind;
  const current = visual.asset_kind ? (VISUAL_KIND_LABEL[visual.asset_kind] ?? visual.asset_kind) : "";
  const asset = visual.asset_id === null ? undefined : sf.assets.find((a) => a.id === visual.asset_id);
  const drawing = drawingLabel(sf, asset);
  const failed = asset?.status === "failed";
  const doll = isDoll(sf); // 인형 편(#179)은 그림을 그리지 않고 장면을 다시 짠다. 올리는 것은 된다(#216)
  const own = ownPicture(sf, visual.n);
  // 그림을 보고 고친 것(#186): 고치는 동안은 걸음의 알림, 끝난 뒤에는 그림 줄에 남은 것
  const looked = visual.looked || (drawing && doll ? sf.motion?.scenes.find((s) => s.n === visual.n && s.state === "working")?.note : ""); // 지난번에 실패한 까닭은 아니다
  const plan = sf.scenes.find((s) => s.n === visual.n)?.visual;
  // #114부터 글자 카드도 배경 그림의 샷이 있다
  const shot = shotLabel(plan?.shot);
  const isCard = visual.asset_kind === "card";
  // 카드 배경 그림을 못 그려 검은 바탕 카드로 넣은 경우(서버는 done + 까닭)
  const cardFallback = isCard && asset?.status === "done" && asset.error ? asset.error : "";
  // 이 장면의 안내가 [이름]으로 시키는 버튼은 접지 않는다(#205)
  const said = [failed ? asset?.error : "", cardFallback, ...visual.quality_warnings].join(" ");
  const byHand = !doll && !aiOn && !visual.ready; // AI 그림을 못 쓰는 편의 빈 장면: 직접 만들어 올리는 것이 할 일이다
  const hasCard = isCard || (visual.asset_id === null && visual.kind === "card");
  const accent = scene && hasAccent(sf, scene) && accentEditable;

  async function send(file: File | undefined) {
    if (!file) return;
    setProgress(0);
    setFileError("");
    await run(async () => {
      try {
        return await shortformApi.scene.upload(sf, visual.n, file, setProgress);
      } catch (e) {
        if (!(e instanceof ApiError) || ![400, 413, 415].includes(e.status)) throw e;
        setFileError(`${file.name}: ${e.message}`);
      }
    });
    setProgress(null);
  }

  async function copyPrompt() {
    try {
      await copyText(visual.full_prompt);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      onError("복사하지 못했어요. 글자를 길게 눌러 직접 복사해 주세요.");
    }
  }

  // 버튼: 장면마다 하나만 보이고 나머지는 [더보기] 안에 있다(#205)
  const cardDraft = cardMain.dropped || cardMain.unsaved ? cardMain : cardSub;
  const copyable = Boolean(visual.full_prompt) && !doll;
  const copyButton = copyable && (
    <Button small grow={false} onClick={copyPrompt}>
      {copied ? "복사했어요" : "영상 AI에 넣을 글 복사"}
    </Button>
  );
  const upload = editable && (
    <>
      <Button small grow={false} disabled={busy} onClick={() => videoInput.current?.click()}>
        영상 조각 올리기
      </Button>
      <Button small grow={false} disabled={busy} onClick={() => imageInput.current?.click()}>
        그림 올리기
      </Button>
    </>
  );
  const pictureOnlyNamed = said.includes("글자 빼고 그림만");
  const pictureOnly = editable && !doll && hasCard && (
    <ConfirmButton
      label="글자 빼고 그림만"
      tone="cancel"
      what={`장면 ${visual.n}의 카드 글자를 빼고 그림만 남겨요. 이미 배경 그림이 있으면 그대로 쓰고, 없으면 AI 그림을 새로 그려요.${sf.status === "final_review" ? " 영상을 다시 만들어야 해요." : ""} 되돌릴 수 없어요.`}
      disabled={busy}
      onConfirm={() => run(() => aiImageApi.pictureOnly(sf, visual.n))}
    />
  );
  const remove = (then: string) => (
    <ConfirmButton
      label="빼기"
      what={`장면 ${visual.n}의 ${current || "그림"}을 빼요. ${then}`}
      disabled={busy}
      onConfirm={() => run(() => shortformApi.scene.remove(sf, visual.n))}
    />
  );
  const folded = Boolean(accent || editable || copyable);

  return (
    <li id={`visual-row-${visual.n}`} tabIndex={-1} className={css.visual}>
      <Media sf={sf} visual={visual} asset={asset} onOpen={onOpen} />
      <div style={{ minWidth: 0 }}>
        <div className={css.sceneHead}>
          <strong>장면 {visual.n}</strong>
          <span>
            {sf.has_voice ? "목소리 " : ""}
            {secondsLabel(visual.scene_seconds)}
          </span>
          {shot && <span title={plan?.setting || undefined}>{shot}</span>}
          {visual.ready ? (
            <span className="badge approved">준비됨 · {current}</span>
          ) : (
            <span className="badge draft">{drawing || (failed ? `${current} 실패` : current ? `${current} 준비 중` : "비어 있음")}</span>
          )}
          {visual.kind !== visual.asset_kind && !doll && <span>대본은 {wanted}</span>}
        </div>
        <p className={css.sceneText} style={{ fontSize: 15 }}>
          {plainText(text)}
        </p>
        {looked && <Looked line={looked} more={visual.looked ? visual.looked_more : undefined} />}
        {visual.card && (
          <p className="muted small" style={{ margin: "4px 0" }}>
            카드: {visual.card.main}
            {visual.card.sub ? ` / ${visual.card.sub}` : ""}
          </p>
        )}
        {visual.video_plan && (
          <p className="muted small" style={{ margin: "4px 0" }}>
            조각 {secondsLabel(visual.clip_seconds)} → 장면 {secondsLabel(visual.video_plan.scene_seconds)}
            {fitText(visual.video_plan)}
          </p>
        )}
        <AfterPicture sf={sf} visual={visual} editable={editable} aiOn={aiOn} busy={busy} run={run} onOpen={onOpen} />
        {failed && asset?.error && !doll && (
          <p className="notice warn" style={{ margin: "6px 0" }}>
            {reasonText(sf, asset.error, canFix)}
            {canFix && <LoginHint text={asset.error} />}
          </p>
        )}
        {cardFallback && (
          <p className="notice warn" style={{ margin: "6px 0" }}>
            {asset?.ai_generated
              ? "배경 그림을 새로 그리지 못해 예전 그림 카드를 그대로 두었어요."
              : "배경 그림을 그리지 못해 검은 바탕 카드로 넣었어요."}{" "}
            ({reasonText(sf, cardFallback, canFix)})
            {canFix && <LoginHint text={cardFallback} />}
          </p>
        )}
        {visual.quality_warnings.map((w) => (
          <p key={w} className="notice warn" style={{ margin: "6px 0" }}>
            {reasonText(sf, w, canFix)}
          </p>
        ))}
        {progress !== null && (
          <p className="hint" role="status">
            올리는 중 {Math.round(progress * 100)}%
          </p>
        )}
        {fileError && (
          <p className="notice error" role="alert" style={{ margin: "6px 0" }}>
            {fileError}
          </p>
        )}
        {(editable || folded) && (
          <More
            what={`장면 ${visual.n}`}
            kept={editable && !doll && <DraftKept draft={cardDraft} />}
            shown={
              <>
                {editable && doll && !own && <RemakeScene sf={sf} n={visual.n} busy={busy} run={run} />}
                {editable && own && remove("빼면 이 장면도 인형 장면으로 짤 수 있어요.")}
                {editable && !doll && aiOn && (visual.asset_id === null || failed ? (
                  <Button small grow={false} disabled={busy} onClick={() => run(() => aiImageApi.redraw(sf, visual.n))}>
                    {failed ? "다시 그리기" : "AI 그림"}
                  </Button>
                ) : (
                  <ConfirmButton
                    label="다시 그리기"
                    tone="cancel"
                    what={`${isCard ? `장면 ${visual.n} 카드의 배경 그림을 새로 그려요. 카드 글자는 그대로예요. 못 그리면 지금 카드를 그대로 둬요.` : `장면 ${visual.n}의 ${current || "그림"}을 버리고 AI 그림으로 새로 그려요.`}${sf.status === "final_review" ? " 영상을 다시 만들어야 해요." : ""} 되돌릴 수 없어요.`}
                    disabled={busy}
                    onConfirm={() => run(() => aiImageApi.redraw(sf, visual.n))}
                  />
                ))}
                {byHand && upload}
                {byHand && copyButton}
                {pictureOnlyNamed && pictureOnly}
              </>
            }
          >
            {folded && (
              <>
                {accent && <AccentPicker sf={sf} scene={scene} editable busy={busy} run={run} />}
                {visual.after?.status === "done" && hasAfter(sf, visual) && <AfterButtons sf={sf} visual={visual} editable={editable} aiOn={aiOn} busy={busy} run={run} />}
                <div className="actions">
                  {!byHand && upload}
                  {editable && !doll && (
                    <>
                      <Button id={`card-open-${visual.n}`} small grow={false} disabled={busy} onClick={() => setCardOpen(true)}>
                        글자 카드
                      </Button>
                      {!cardOpen && <DraftKept draft={cardDraft} />}
                      {!pictureOnlyNamed && pictureOnly}
                      {visual.asset_id !== null && remove("빼면 다시 채워야 영상을 만들 수 있어요.")}
                    </>
                  )}
                  {!byHand && copyButton}
                </div>
                {editable && cardOpen && (
                  <div ref={cardPanel} className="confirm neutral" style={{ marginTop: 8 }}>
                    <CardForm
                      visual={visual}
                      main={cardMain}
                      sub={cardSub}
                      busy={busy}
                      onClose={() => setCardOpen(false)}
                      onSave={saveCard}
                    />
                  </div>
                )}
                {copyable && (
                  <details>
                    <summary className="small">자세히: 영상 AI에 넣을 글</summary>
                    <div className={css.prompt}>{visual.full_prompt}</div>
                  </details>
                )}
              </>
            )}
          </More>
        )}
        <input ref={videoInput} type="file" hidden accept={SHORTFORM_UPLOAD.videoAccept} onChange={(e) => { send(e.target.files?.[0]); e.target.value = ""; }} />
        <input ref={imageInput} type="file" hidden accept={SHORTFORM_UPLOAD.imageAccept} onChange={(e) => { send(e.target.files?.[0]); e.target.value = ""; }} />
      </div>
    </li>
  );
}

/** 화풍 직접 적기: 가끔만 쓰므로 접어 둔다(#205). 적던 글이 남아 있으면 접힌 채로도 알린다. */
function StyleCard({ sf, editable, busy, run }: { sf: Shortform; editable: boolean; busy: boolean; run: StepProps["run"] }) {
  const style = useDraft(`${sf.id}:style`, sf.visual_style, SHORTFORM_LIMITS.styleMax);
  return (
    <details className="card">
      <summary>
        <span id="style-heading">더보기: 화풍 직접 적기</span>
        {editable ? <DraftKept draft={style} /> : null}
      </summary>
      <p className="card-sub">직접 정하고 싶을 때만 적어요. 적으면 위에서 고른 그림 느낌보다 먼저 쓰고, 장면 그림에 모두 같이 들어가요. 예: 부드러운 수채 삽화, 따뜻한 색</p>
      <textarea rows={2} aria-labelledby="style-heading" readOnly={!editable} {...style.input} />
      {editable && <DraftNotice draft={style} />}
      {editable && (
        <div className="actions" style={{ marginTop: 8 }}>
          <Button
            small
            disabled={busy || style.text.trim() === sf.visual_style}
            onClick={async () => {
              if (await run(() => shortformApi.visualStyle(sf, style.text.trim()))) style.clear();
            }}
          >
            화풍 저장
          </Button>
        </div>
      )}
    </details>
  );
}

/** 목소리 재생기 아래 빠르기 결과 한 줄(#147). 빠르기는 고르지 않고 늘 보통이다(#153). */
function paceLine(sf: Shortform): string {
  const made = sf.voice_pace?.made;
  if (made?.failed) return "빠르기를 맞추지 못해 받은 그대로 썼어요.";
  if (!made || made.speed !== "normal") return "영상을 만들 때 보통 빠르기로 맞춰요.";
  const raw = `받은 소리 ${secondsLabel(made.raw_seconds)}`;
  if (made.note) return `${raw} · ${made.note}`;
  const limited = made.limited ? ` · 더 ${made.limited === "fast" ? "빠르게" : "느리게"} 하면 어색해 여기까지만 맞췄어요` : "";
  return `보통 빠르기로 맞췄어요 · ${raw}${limited}`;
}

/** [목소리 빼기]: 목소리 칸과, 들어 있는 목소리 때문에 영상을 만들 수 없다고 말하는 줄 옆에. 되돌릴 수 있든 없든 늘 같은 모양이다(#205). */
function RemoveVoice({ sf, busy, run }: Pick<StepProps, "sf" | "busy" | "run">) {
  return (
    <ConfirmButton
      label="목소리 빼기"
      tone="cancel"
      what={`${sf.options.voice?.muse_request_id ? "뮤즈에게 받은 목소리를 빼요." : "올린 목소리 파일을 빼요."}${sf.undo ? " 새 영상이 나오기 전에 [돌아가기 취소]를 하면 돌아와요." : " 되돌릴 수 없어요."}`}
      disabled={busy}
      onConfirm={() => run(() => shortformApi.voice.remove(sf))}
    />
  );
}

/** 목소리 한 칸(#153): 지금 들어간 목소리 → 넣는 방법 → 뮤즈에게 맡기기. 파일 올리기는 없고, 예전에 올린 파일은 듣기·빼기만. */
function VoiceCard(props: StepProps & { editable: boolean; received: boolean; mode: VoiceMode; setMode: (m: VoiceMode) => void }) {
  const { sf, busy, run, usage, editable, received, mode, setMode } = props;
  const voice = sf.options.voice ?? {};
  const pending = Boolean(voice.source);
  const present = sf.has_voice || pending;
  const ttsOn = usage ? !usage.tts_off : false;
  const muse = mode === "upload" || Boolean(sf.narration?.busy); // 서버의 방식 값 upload = 파일 목소리(뮤즈). 맡긴 것이 있으면 취소할 수 있게 보인다

  return (
    <section className="card" aria-labelledby="voice-heading">
      <h2 id="voice-heading" tabIndex={-1}>목소리</h2>
      <p className="card-sub">뮤즈가 대본을 읽어 주면 장면 길이와 자막을 그 목소리에 맞춰요. 그림을 그리는 동안 맡겨도 돼요.</p>
      {sf.has_voice && (
        <>
          <audio controls preload="none" src={shortformApi.voice.fileUrl(sf)} style={{ width: "100%" }} />
          <p className="hint" style={{ margin: "4px 0 0" }}>
            {voice.name ? `${voice.name} · ` : ""}
            {secondsLabel(sf.voice_seconds)}
            {voice.approx ? " · 낱말 시간을 못 찾아 글자 수로 나눴어요" : ""}
          </p>
        </>
      )}
      {pending && (
        <p className="hint">
          {voice.muse_request_id ? "받은 목소리" : "올린 목소리"}: {voice.name || "파일"} · 영상을 만들 때 대본에 맞춰요.
        </p>
      )}
      {present && sf.voice_pace && <p className="hint">{paceLine(sf)}</p>}
      {voice.note && <p className="hint">{voice.note}</p>}
      {voice.warning && sf.status === "voice_wait" && voice.warning !== sf.error && (
        <p className="notice warn" role="alert">
          {voice.warning}
        </p>
      )}
      {editable && present && (
        <div className="actions" style={{ marginTop: 8 }}>
          <RemoveVoice sf={sf} busy={busy} run={run} />
        </div>
      )}
      {!present && !received && !editable && <p className="card-sub">목소리가 없어요.</p>}
      {editable && (
        <div className={css.chips} role="radiogroup" aria-label="목소리 넣는 방법" style={{ marginTop: 12 }}>
          <button type="button" className="chip" role="radio" aria-checked={mode === "upload"} onClick={() => setMode("upload")}>
            뮤즈 목소리
          </button>
          {ttsOn && (
            <button type="button" className="chip" role="radio" aria-checked={mode === "ai"} onClick={() => setMode("ai")}>
              AI 음성
            </button>
          )}
          <button type="button" className="chip" role="radio" aria-checked={mode === "none"} onClick={() => setMode("none")}>
            목소리 없이
          </button>
        </div>
      )}
      {mode === "none" && editable && !present && (
        <p className="hint">{sf.finish ? "고화질 영상까지" : "목소리 없이 영상을"} 만든 뒤 영상 탭의 [뮤즈에게 목소리 입히기]로 뮤즈 목소리를 입힐 수 있어요.</p>
      )}
      {mode === "ai" && editable && <p className="hint">AI 음성은 돈이 들어요. 이번 달 남은 돈 안에서만 만들어요.</p>}
      {/* 영상 확인(읽기 전용)에서도 받아 둔 목소리 안내를 보이려고 원래 canEdit을 넘긴다 */}
      {/* 방법 칩을 바꿨다 돌아와도 고르던 목소리·메모가 남게, 지우지 않고 숨긴다 */}
      <div hidden={!muse}>
        <MuseNarration {...props} />
      </div>
    </section>
  );
}

/** 장면 번호들. 누르면 그 장면으로 간다(#205). */
function SceneLinks({ numbers }: { numbers: number[] }) {
  return (
    <>
      장면{" "}
      {numbers.map((n, i) => (
        <span key={n}>
          {i > 0 && ", "}
          <button type="button" className={`link-btn ${css.sceneLink}`} aria-label={`장면 ${n}${towardParticle(n)} 가기`} onClick={() => jumpTo(`visual-row-${n}`)}>
            {n}
          </button>
        </span>
      ))}
    </>
  );
}

/** 못 그린 인형 장면(#205): 까닭마다 한 번만. 다른 장면을 짜는 동안에도 보인다. 고칠 수 없는 편(그만둔 편, 다른 사람의 편)에는 할 일을 말하지 않는다. */
function FailedDolls({ sf }: { sf: Shortform }) {
  if (!isDoll(sf)) return null;
  const canFix = sf.can_edit && sf.status !== "cancelled";
  const reasons = new Map<string, number[]>();
  for (const { n, asset_id } of sf.visuals) {
    const asset = sf.assets.find((a) => a.id === asset_id);
    if (asset?.status !== "failed") continue;
    const why = canFix ? asset.error : "";
    reasons.set(why, [...(reasons.get(why) ?? []), n]);
  }
  return [...reasons].map(([why, numbers]) => (
    <p key={why} className="notice warn" role="note">
      <SceneLinks numbers={numbers} />
      {objectParticle(numbers[numbers.length - 1])} 그리지 못했어요. {why && reasonText(sf, why, true)}
    </p>
  ));
}

/** [전부 다시 그리기] 확인 문구: 몇 장·걸리는 시간·올린 것은 그대로·예전 편이면 찍는 방식부터. */
function redrawAllWhat(sf: Shortform, count: number, inside: number): string {
  if (sf.picture_look.look === "doll") {
    return `${count}장면을 모두 버리고 등장인물부터 다시 정해 움직이는 인형으로 새로 짜요. 올린 사진·영상 조각은 그대로 둬요.${sf.old_video ? " 예전 영상은 새 영상이 나올 때까지 있어요." : ""} 다 되면 [영상 만들기]를 다시 눌러 주세요.`;
  }
  const parts = [
    `AI 그림 ${count}장을 모두 버리고 새로 그려요.${inside ? ` 속 그림 ${inside}장도 다시 만들어요.` : ""} 한 장에 1분쯤, 모두 약 ${count + inside}분 걸려요.`,
    "글자 카드는 글자 그대로 배경 그림만 새로 그려요. 올린 사진·영상 조각은 그대로 둬요.",
  ];
  if (needsShotPlan(sf)) parts.push("예전 편이라 장면마다 어떻게 찍을지부터 정해요(대본 글은 그대로).");
  if (sf.old_video) parts.push("예전 영상은 새 영상이 나올 때까지 있어요.");
  parts.push("다 그리면 [영상 만들기]를 다시 눌러 주세요.");
  return parts.join(" ");
}

/** 그림·영상 조각·목소리(대본 승인 뒤): 지금 할 일([영상 만들기], #208), 목소리, 장면마다 [다시 그리기]와 [더보기], 화풍. */
export function VisualStep(props: StepProps) {
  const { sf, busy, run, onError, usage, dock, bulk } = props;
  // 영상 확인 상태에서는 읽기 전용으로 연다(그림 크게 보기만). 고치려면 위의 [여기로 돌아가서 고치기](StepBack, #145)
  const lookOnly = sf.status === "final_review";
  const canEdit = props.canEdit && !lookOnly;
  const received = sf.narration?.reuse === "received"; // 받아 두기만 한 목소리: [영상 만들기]를 누르면 서버가 꽂는다(#136)
  const savedMode: VoiceMode = received ? "upload" : (sf.options.voice?.mode ?? "upload");
  const [mode, setMode] = useState<VoiceMode>(savedMode);
  useEffect(() => setMode(savedMode), [savedMode]);
  const savedMotion = sf.motion?.on ?? true;
  const [moving, setMoving] = useState(savedMotion);
  useEffect(() => setMoving(savedMotion), [savedMotion]);
  const editable = canEdit && ASSET_EDIT.has(sf.status);
  const aiOn = usage ? !usage.image_off : false;
  const doll = isDoll(sf); // 움직이는 인형 편(#179)
  const canDraw = aiOn || sf.picture_look.look === "doll"; // 인형 장면은 그림 제공자 없이 노트북이 그린다
  const toDoll = sf.picture_look.look === "doll"; // 전체 다시: 지금 고른 느낌으로 새로 만든다
  const drawing = pendingImages(sf);
  const fillable = aiFillable(sf).length;
  const own = sf.options.own_pictures === true; // 대본을 "내가 올리기"로 승인한 편(#216)
  const picked = editable && (bulk.rows.some((row) => row.item) || Boolean(bulk.going));
  const redrawable = aiRedrawable(sf).length;
  const redrawInside = usage?.image_off ? 0 : withReveal(sf, aiRedrawable(sf));
  const texts = new Map(sf.scenes.map((s) => [s.n, s.text]));
  const scenesByN = new Map(sf.scenes.map((s) => [s.n, s]));
  const accentEditable = props.canEdit && ASSET_EDIT.has(sf.status);
  const items = viewerItems(sf);
  const [viewing, setViewing] = useState<string | null>(null); // 크게 보는 그림의 주소
  const viewIndex = viewing === null ? -1 : items.findIndex((item) => item.src === viewing);
  const openViewer = (src: string) => setViewing(src);
  const viewer =
    viewIndex >= 0 ? (
      <SceneViewer
        items={items}
        index={viewIndex}
        total={sf.visuals.length}
        onIndex={(i) => setViewing(items[i]?.src ?? null)}
        onClose={() => setViewing(null)}
      />
    ) : null;

  if (!sf.script_approved_at && sf.status !== "cancelled") {
    return (
      <>
        {sf.scenes.length > 0 && <LookCard sf={sf} editable={canEdit && !sf.working} busy={busy} run={run} />}
        <section className="card">
          <h2>그림·영상 조각·목소리</h2>
          <p className="card-sub">
            {sf.visuals.some((v) => v.has_file)
              ? "대본을 승인하면 다시 고칠 수 있어요. 화면 설명이 그대로인 장면은 지금 그림을 이어 써요."
              : "대본을 승인하면 열려요. 그 전에는 돈이 드는 일을 하지 않아요."}
          </p>
          {sf.visuals.some((v) => v.full_prompt && !v.has_file) && (
            <p className="hint">영상 조각을 미리 만들어 두려면 {aiOn ? "장면의 더보기에서" : "장면마다"} 글을 복사해 영상 AI에 넣어 주세요(승인한 뒤 올릴 수 있어요).</p>
          )}
          <ol className={css.sceneList}>
            {sf.visuals
              .filter((v) => v.full_prompt || v.has_file)
              .map((v) => (
                <SceneVisual key={v.n} sf={sf} visual={v} text={texts.get(v.n) ?? ""} scene={scenesByN.get(v.n)} accentEditable={accentEditable} editable={false} aiOn={aiOn} busy={busy} run={run} onError={onError} onOpen={openViewer} />
              ))}
          </ol>
          {viewer}
        </section>
      </>
    );
  }

  const voiceReady = mode !== "upload" || sf.has_voice || Boolean(sf.options.voice?.source) || received;
  const uploaded = Boolean(sf.options.voice?.source) || (sf.has_voice && (sf.options.voice?.mode !== "ai" || Boolean(sf.options.voice?.name)));
  // 올리거나 받은 목소리는 사람이 뺀 뒤에만 다른 방식으로(서버 api.request_render와 같다)
  const blocked = (mode === "none" && sf.has_voice) || (mode !== "upload" && uploaded);
  // 돌아와서 바꾼 것이 없으면 다시 만들 까닭이 없다: 예전 영상을 그대로 쓰거나, 그래도 만들지 고른다
  const same = Boolean(sf.undo?.unchanged) && mode === savedMode && (!sf.motion || moving === savedMotion);
  const render = (again?: boolean, keepVoice?: boolean) =>
    run(() => shortformApi.render(sf, mode, sf.motion ? moving : undefined, again, keepVoice)); // 영상 차례가 되면 화면이 영상 탭으로 따라간다
  const voiceChanged = mode === "upload" ? sf.voice_changed_scenes ?? [] : []; // 한 번 멈춰 묻는다(#152)
  const canRender = sf.status === "voice_wait" && canEdit;

  // 파일을 골랐거나 내가 올리기로 한 편에 빈 장면이 있으면, [영상 만들기]보다 그것이 먼저다(#216)
  const asking = own && fillable > 0 && drawing === 0;
  const filling = editable && (bulk.ready > 0 || Boolean(bulk.going) || asking);
  const askedAi = asking && !picked && canDraw && fillable < sf.visuals.length; // 맨 위에서 [빈 장면 N개는 AI가 만들기]를 이미 권한다

  const missing = sf.missing_pictures;
  const waitingPictures = missing.length > 0 && drawing > 0;
  const waitingVoice = !voiceReady && Boolean(sf.narration?.busy);
  // 사람이 풀 것(그림을 채우기, 목소리를 정하거나 빼기)과 기다리면 되는 것을 나눈다: 기다리는 중에는 할 일을 시키지 않는다(#205)
  const stops: Blocked[] = [];
  if (missing.length > 0 && !waitingPictures) {
    stops.push({
      why: [
        <span key="missing">
          <SceneLinks numbers={missing} />에 그림이 없어요. 모두 채우면 영상을 만들 수 있어요. 번호를 누르면 그 장면으로 가요.
        </span>,
      ],
      short: missing.length > 1 ? `그림이 없는 장면이 ${missing.length}개 있어요.` : `장면 ${missing[0]}에 그림이 없어요.`,
      way: { label: `장면 ${missing[0]}${towardParticle(missing[0])} 가기`, go: () => jumpTo(`visual-row-${missing[0]}`) },
    });
  }
  const toVoice = { label: "목소리 칸으로 가기", go: () => jumpTo("voice-heading") };
  if (!voiceReady && !waitingVoice) {
    stops.push({ why: ["뮤즈에게 목소리를 맡기거나 [목소리 없이]를 골라 주세요."], short: "목소리를 아직 안 정했어요.", way: toVoice });
  }
  if (blocked) {
    const line = `${mode === "ai" ? "AI 음성으로" : "목소리 없이"} 만들려면 지금 들어 있는 목소리를 먼저 빼 주세요.`;
    stops.push({ why: [line], short: line, way: toVoice });
  }
  const waits = [
    waitingPictures ? "지금 그리는 장면이 다 되면 만들 수 있어요." : "",
    waitingVoice ? "뮤즈 목소리를 기다리는 중이에요. 받으면 만들 수 있어요." : "",
  ].filter(Boolean);
  const stopped: Blocked | undefined = stops.length ? { ...stops[0], why: stops.flatMap((stop) => stop.why) } : undefined;
  const changedLine = voiceChanged.length ? `목소리를 받은 뒤 장면 ${voiceChanged.join(", ")}의 문장이 바뀌었어요. 목소리는 고치기 전 문장을 읽어요.` : "";
  const voiceBadge = mode === "none" ? "목소리 없이" : sf.has_voice ? `목소리 ${secondsLabel(sf.voice_seconds)}` : "목소리 받음";

  return (
    <>
      {canRender && filling && (
        <FillAction sf={sf} bulk={bulk} busy={busy} dock={dock} run={run} canDraw={canDraw} empty={<SceneLinks numbers={aiFillable(sf)} />}>
          {doll && <DollWaiting sf={sf} />}
        </FillAction>
      )}
      {canRender && !filling && (
        <StepAction
          busy={busy}
          dock={dock}
          todo={
            same
              ? "고칠 곳 고치기"
              : missing.length > 0 && !waitingPictures
                ? "빈 장면 채우기"
                : stopped
                  ? "목소리 정하기"
                  : waits.length
                    ? "지금은 기다리면 돼요"
                    : "그림 보고 영상 만들기"
          }
          starts={
            same
              ? "돌아와서 바꾼 것이 없어요. 고치지 않을 거면 다시 만들지 않고 예전 영상을 그대로 쓸 수 있어요."
              : waits.length
                ? waits.join(" ")
                : stopped
                  ? undefined
                  : `${sf.finish ? "누르면 저화질 초안을 먼저 만들어요. 보고 괜찮으면 영상 탭에서 고화질로 다시 만들어요." : "누르면 그림과 목소리를 합쳐 영상을 만들어요."}${
                      sf.undo ? " 예전 영상은 새 영상이 나올 때까지 그대로 있어요." : ""
                    }${sf.muse_voice?.result?.results.some((r) => r.variant === "with_voice") ? " 새 영상이 만들어지면 예전 목소리 판은 지워져요." : ""}`
          }
          blocked={same ? undefined : stopped}
          button={
            same
              ? { label: "예전 영상 그대로 쓰기", press: () => run(() => shortformApi.cancelBack(sf)) }
              : stopped || !waits.length
                ? {
                    label: "영상 만들기",
                    press: () => render(undefined, voiceChanged.length > 0 || undefined),
                    confirm: changedLine ? { what: changedLine, label: "그래도 만들기" } : undefined,
                  }
                : undefined
          }
        >
          {!same && (
            <p className={css.stepReady}>
              {missing.length === 0 && <span className="badge approved">✓ {doll && sf.visuals.every((v) => v.asset_kind === "doll") ? "인형 장면" : "장면 그림"} {sf.visuals.length}개</span>}
              {voiceReady && !blocked && <span className="badge approved">✓ {voiceBadge}</span>}
            </p>
          )}
          {blocked && (
            <div className="actions" style={{ marginTop: 8 }}>
              <RemoveVoice sf={sf} busy={busy} run={run} />
            </div>
          )}
          {sf.motion && !doll && <MotionChoice sf={sf} checked={moving} onChange={setMoving} disabled={busy} />}
          {doll && drawing === 0 && <DollWaiting sf={sf} />}
          {same && (
            <details className="fold">
              <summary>바꾼 것이 없어도 다시 만들고 싶을 때</summary>
              {[...(stopped?.why ?? []), ...waits].map((why, i) => (
                <p key={i} className="card-sub">
                  {why}
                </p>
              ))}
              <div className="actions" style={{ marginTop: 8 }}>
                <ConfirmButton
                  label="그래도 다시 만들기"
                  tone="cancel"
                  what={`${changedLine ? `${changedLine} ` : ""}같은 대본·그림·목소리로 영상을 새로 만들어요. 예전 영상은 새 영상이 다 만들어질 때까지 남아 있어요.`}
                  disabled={busy || Boolean(stopped) || waits.length > 0}
                  onConfirm={() => render(true, voiceChanged.length > 0 || undefined)}
                />
              </div>
            </details>
          )}
          {sf.undo && <ChangeFold sf={sf} step="visual" />}
        </StepAction>
      )}
      {picked && <BulkList sf={sf} bulk={bulk} busy={busy} />}
      <VoiceCard {...props} editable={canEdit && !sf.rewriting && !VOICE_LOCKED.has(sf.status)} received={received} mode={mode} setMode={setMode} />
      <section className="card" aria-labelledby="visuals-heading">
        <h2 id="visuals-heading">{doll ? "인형 장면" : "장면 그림·영상 조각"}</h2>
        <p className="card-sub">
          {own
            ? `장면마다 넣을 영상이나 그림을 올려요. 올리지 않은 장면은 ${canDraw ? "AI에게 맡길 수도 있어요." : "글자 카드로 채워도 돼요."}`
            : doll
            ? "대본을 승인하면 AI가 등장인물을 정하고 장면마다 무엇이 벌어지는지 짜요. 노트북이 첫 모습을 한 장씩 그려 보여 줘요."
            : aiOn
            ? `대본을 승인하면 비어 있는 장면을 AI 그림(0원)으로 한 장씩 채워요. 글자 카드도 그 장면 그림 위에 숫자를 크게 얹어요. 첫 AI 그림을 기준으로 화풍을 맞춰요. ${editable ? "마음에 안 들면 [다시 그리기]를 누르거나, 더보기에서 직접 만든 영상 조각·그림을 올리거나 글자 카드로 바꿔도 돼요." : sf.working ? "다 되면 장면마다 다시 그리거나 직접 올린 것으로 바꿀 수 있어요." : ""}`
            : "장면마다 글을 복사해 영상 AI에서 조각을 만들어 올려요. 첫 장면에서 만든 그림을 기준 그림으로 넣으면 화풍이 이어져요. 모자란 장면만 그림이나 글자 카드로."}
        </p>
        {doll && drawing > 0 && <DollWaiting sf={sf} />}
        {!doll && drawing > 0 && (
          <p className="notice" role="status">
            AI 그림 만드는 중이에요. {drawing}장 남았어요(한 장에 1분쯤). 다 되면 바로 고를 수 있어요.
          </p>
        )}
        <FailedDolls sf={sf} />
        {editable && (
          <div className={`actions ${css.toolRow}`}>
            {fillable > 0 && !picked && !asking && (
              <Button small grow={false} disabled={busy || drawing > 0} onClick={() => bulk.pick()}>
                올릴 파일 고르기
              </Button>
            )}
            {canDraw && fillable > 0 && !picked && !askedAi && (
              <Button small disabled={busy || drawing > 0} onClick={() => run(() => aiImageApi.missing(sf))}>
                빈 장면 {fillable}개 {doll ? "짜기" : "그리기"}
              </Button>
            )}
            {canDraw && redrawable > 0 && toDoll && (
              <RemakeAll sf={sf} what={redrawAllWhat(sf, redrawable, redrawInside)} count={redrawable} disabled={busy || drawing > 0} run={run} />
            )}
            {canDraw && redrawable > 0 && !toDoll && (
              <ConfirmButton
                label="전부 다시 그리기"
                tone="cancel"
                confirmLabel={`${redrawable}장 다시 그리기`}
                what={redrawAllWhat(sf, redrawable, redrawInside)}
                disabled={busy || drawing > 0}
                onConfirm={() => run(() => aiImageApi.redrawAll(sf))}
              />
            )}
            {!picked && <OrderEditor sf={sf} busy={busy} run={run} />}
          </div>
        )}
        {items.length > 0 && <p className="hint">그림을 누르면 크게 볼 수 있어요.</p>}
        <ol className={css.sceneList}>
          {sf.visuals.map((v) => (
            <SceneVisual key={v.n} sf={sf} visual={v} text={texts.get(v.n) ?? ""} scene={scenesByN.get(v.n)} accentEditable={accentEditable} editable={editable} aiOn={aiOn} busy={busy} run={run} onError={onError} onOpen={openViewer} />
          ))}
        </ol>
        {viewer}
      </section>
      <LookCard sf={sf} editable={canEdit && sf.status !== "cancelled"} busy={busy} run={run} />
      {!doll && <StyleCard sf={sf} editable={canEdit && sf.status !== "cancelled"} busy={busy} run={run} />}
    </>
  );
}
