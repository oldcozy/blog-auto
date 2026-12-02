"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";

import { WorkerNotice } from "@/components/WorkerNotice";
import {
  api,
  isNotFound,
  isRedirectingToLogin,
  MUSINSA_TRIAL_HISTORY_APP_URL,
  MUSINSA_TRIAL_HISTORY_URL,
  loginsApi,
  isReviewVanished,
  REVIEW_MISSING_NOTE,
  REVIEW_BADGE,
  REVIEW_EDITABLE,
  REVIEW_MAX_PHOTOS,
  REVIEW_MIN_DRAFT,
  REVIEW_POLISHABLE,
  REVIEW_STATUS_LABEL,
  reviewLength,
  reviewApi,
  reviewDeadline,
  type Review,
  type WorkerStatus,
} from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { shrinkPhotos } from "@/lib/photoPrep";
import { startPolling } from "@/lib/poll";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import { PhotoGrid } from "../PhotoGrid";
import { cleanAnswers, ReviewFields, surveyStepText, type ReviewFieldsValue } from "../ReviewFields";
import styles from "../Reviews.module.css";

const REFRESH_MS = 3000;
const FINAL_MAX = 3000;

const dateTime = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

// 무신사 체험단 후기에 만족도 질문이 없으면(예전에 만든 후기) 기본 질문(의류)을 채운다
const fieldsOf = (r: Review): ReviewFieldsValue => ({
  rating: r.rating,
  answers:
    r.rules.fields.includes("survey") && !r.answers?.survey?.length
      ? { ...(r.answers ?? {}), survey: r.rules.survey_default }
      : (r.answers ?? {}),
  draft: r.draft,
});
const productOf = (r: Review) => ({ product_url: r.product_url, product_name: r.product_name, option_text: r.option_text });
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** 손가락으로 누르는 기기(휴대폰·태블릿)인지. 무신사를 앱 주소로 열지 정한다(사용자 에이전트는 보지 않는다). */
function useTouchDevice() {
  const [touch, setTouch] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const query = window.matchMedia("(pointer: coarse)");
    const update = () => setTouch(query.matches);
    update();
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);
  return touch;
}

/** 체험단 후기 마감 D-day(연결된 체험단의 review_due 기준). */
function trialDueText(daysLeft: number): { text: string; urgent: boolean } {
  if (daysLeft < 0) return { text: "마감 지남", urgent: true };
  if (daysLeft === 0) return { text: "D-day", urgent: true };
  return { text: `D-${daysLeft}`, urgent: daysLeft <= 3 };
}

export default function ReviewPage() {
  const id = Number(useParams<{ id: string }>().id);
  const router = useRouter();
  const [review, setReview] = useState<Review | null>(null);
  const [missing, setMissing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [fields, setFields] = useState<ReviewFieldsValue>({ rating: null, answers: {}, draft: "" });
  const [product, setProduct] = useState({ product_url: "", product_name: "", option_text: "" });
  const [finalText, setFinalText] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [peerNote, setPeerNote] = useState("");
  const [pollKey, setPollKey] = useState(0);
  const [copied, setCopied] = useState("");
  // 로그인이 풀린 쇼핑몰(service_logins). 풀린 동안 앱이 대신 올리는 등록 대기 후기는 '로그인 기다림'(login-state.md 후기 2)
  const [lostLogins, setLostLogins] = useState<string[]>([]);
  const touch = useTouchDevice();

  useEffect(() => {
    let cancelled = false;
    loginsApi.list().then(
      (data) => !cancelled && setLostLogins(data.lost),
      () => {},
    );
    return () => {
      cancelled = true;
    };
  }, [pollKey]);
  const baseline = useRef<Review | null>(null);

  /** 서버 값으로 화면 입력을 맞춘다(고치는 중이 아닌 칸만 덮지 않도록 저장·상태 변경 때만 부른다). */
  const adopt = useCallback((next: Review) => {
    baseline.current = next;
    setReview(next);
    setFields(fieldsOf(next));
    setProduct(productOf(next));
    setFinalText(next.final_text || next.polished);
    setTitle(next.title);
  }, []);

  useEffect(() => {
    let cancelled = false;
    let first = true;
    const stop = startPolling(async () => {
      let data: Review;
      try {
        data = await reviewApi.get(id);
      } catch (e) {
        if (cancelled) return false;
        if (isNotFound(e)) {
          setMissing(true);
          return false;
        }
        setLoadError((e as Error).message);
        throw e;
      }
      if (cancelled) return false;
      setLoadError("");
      const prev = baseline.current;
      if (first || !prev || prev.status !== data.status || prev.updated_at !== data.updated_at) {
        // 상태가 바뀌었을 때만 입력 칸을 새로 채운다(첨삭 끝남 등). 고치는 중에는 상태가 바뀌지 않는다.
        if (first || !prev || prev.status !== data.status) adopt(data);
        else setReview(data);
      }
      first = false;
      const working = data.status === "polishing" || data.status === "approved" || data.status === "posting";
      setWorker(data.status === "polishing" ? await api.workerStatus() : null);
      return working;
    }, REFRESH_MS);
    return () => {
      cancelled = true;
      stop();
    };
  }, [id, adopt, pollKey]);

  const editable = !!review && REVIEW_EDITABLE.includes(review.status);
  const inputsDirty = !!review && (!same(fields, fieldsOf(review)) || !same(product, productOf(review)));
  const finalDirty = !!review && (finalText !== (review.final_text || review.polished) || title !== review.title);
  useLeaveGuard(editable && (inputsDirty || finalDirty), "고친 내용이 아직 저장되지 않았어요. 나갈까요?");

  async function run(label: string, action: () => Promise<Review | void>) {
    setBusy(label);
    setError("");
    try {
      const next = await action();
      if (next) adopt(next);
      setPollKey((k) => k + 1);
    } catch (e) {
      if (!isRedirectingToLogin()) setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  /** 초안·상품 칸을 저장한다(바뀐 것이 있을 때만). */
  async function saveInputs(): Promise<Review> {
    if (!review) throw new Error("후기를 불러오지 못했어요.");
    if (!inputsDirty) return review;
    return reviewApi.update(review.id, {
      ...product,
      answers: cleanAnswers(fields.answers),
      draft: fields.draft,
      ...(fields.rating ? { rating: fields.rating } : { clear_rating: true }),
    });
  }

  const save = () => run("저장하는 중", saveInputs);
  const polish = () =>
    run("첨삭 요청하는 중", async () => {
      const saved = await saveInputs();
      adopt(saved);
      return reviewApi.polish(saved.id);
    });
  const saveFinal = () => run("저장하는 중", () => reviewApi.update(id, { final_text: finalText, title }));
  const approve = () =>
    run("등록 요청하는 중", async () => {
      if (inputsDirty) await saveInputs();
      return reviewApi.approve(id, finalText, title);
    });
  // 무신사처럼 앱이 올리지 못하는 쇼핑몰: 복사해 직접 올린 뒤 [직접 등록했어요](BACKLOG R2)
  const manualPosted = () =>
    run("등록됨으로 바꾸는 중", async () => {
      if (inputsDirty) await saveInputs();
      return reviewApi.manualPosted(id, finalText, title);
    });
  const copy = (label: string, text: string) =>
    run(`${label} 복사하는 중`, async () => {
      await copyText(text);
      setCopied(label);
    });
  const cancel = () => run("취소하는 중", () => reviewApi.cancel(id));
  const refreshPeers = () =>
    run("다른 구매자 리뷰 요청하는 중", async () => {
      const result = await reviewApi.refreshPeers(id);
      setPeerNote(result.message);
      setReview(result.review); // 입력 칸은 그대로
      baseline.current = result.review;
    });
  const resolve = (posted: boolean) => run("정리하는 중", () => reviewApi.resolve(id, posted));
  const remove = () =>
    run("지우는 중", async () => {
      await reviewApi.remove(id);
      router.replace("/reviews");
    });

  async function addPhotos(e: ChangeEvent<HTMLInputElement>) {
    const picked = Array.from(e.target.files ?? []);
    e.target.value = "";
    if (!picked.length) return;
    await run("사진 올리는 중", async () => {
      const files = await shrinkPhotos(picked);
      const form = new FormData();
      files.forEach((file) => {
        form.append("photos", file);
        form.append("photo_blur", "0");
      });
      const next = await reviewApi.addPhotos(id, form);
      setReview(next); // 입력 칸은 그대로 두고 사진만 새로
      baseline.current = next;
    });
  }

  const photoAction = (action: () => Promise<Review>) =>
    run("사진 고치는 중", async () => {
      const next = await action();
      setReview(next);
      baseline.current = next;
    });

  const grid = useMemo(
    () => (review?.photos ?? []).map((p) => ({ key: p.id, src: p.url, blurFaces: p.blur_faces, name: p.original_name })),
    [review?.photos],
  );

  if (missing) {
    return (
      <main>
        <Link href="/reviews" className="back">
          후기
        </Link>
        <p className="notice warn">후기를 찾을 수 없어요. 지워졌거나 다른 사람의 후기예요.</p>
      </main>
    );
  }
  if (!review) {
    return (
      <main>
        <Link href="/reviews" className="back">
          후기
        </Link>
        {loadError ? <p className="notice error">{loadError} 다시 연결하는 중…</p> : <p className="muted">불러오는 중…</p>}
      </main>
    );
  }

  const status = review.status;
  // 쇼핑몰·종류별 규칙(서버 app/reviews/rules.py). 글자 수·필수 여부·분기는 이 값으로만 정한다
  const rules = review.rules;
  const platformName = rules.platform_name;
  const hasPolished = Boolean(review.polished.trim());
  const showCompare = hasPolished && (status === "polished" || status === "failed" || status === "needs_review");
  const draftShort = fields.draft.trim().length < REVIEW_MIN_DRAFT;
  const hasTitle = rules.title_max > 0;
  const titleTooLong = hasTitle && title.trim().length > rules.title_max;
  // 앱(PC의 Aside)이 대신 올리지 않는 쇼핑몰(지금은 무신사)은 복사해 직접 올린다(BACKLOG R2)
  const byHand = !rules.agent_post;
  const loginLost = !byHand && lostLogins.includes(review.platform);
  // 대신 올리는 쇼핑몰(쿠팡)은 별점이 있어야 등록할 수 있다(저장 전 입력 칸 값으로 본다, BACKLOG R3)
  const needsRating = rules.rating_required && !fields.rating;
  const disabled = Boolean(busy);
  const vanished = isReviewVanished(review);
  const polishedLength = reviewLength(review.polished, rules);
  const polishedShort = hasPolished && polishedLength < rules.text_min;
  const ref = review.style_ref;
  const styleRefText = !ref
    ? ""
    : ref.source === "peers"
      ? `다른 구매자 리뷰 ${ref.count}개를 참고했어요(말투·흐름만, 내용은 내 경험만).`
      : rules.peers
        ? `다른 구매자 리뷰는 [${platformName}에서 가져오기] 때 읽어 와요.${ref.source === "blog" ? ` 지금은 내 블로그 글 ${ref.count}편의 말투를 참고했어요.` : ""}`
        : ref.source === "blog"
          ? `내 블로그 글 ${ref.count}편의 말투를 참고했어요.`
          : "";
  const deadline = status === "posted" || vanished ? null : reviewDeadline(review.answers?.deadline);
  // 무신사 체험단 후기: 500자 칸, 한줄 요약 없음, 사진·동의는 무신사에서 직접(docs/tasks/musinsa-trial-review.md)
  const trialMode = rules.form === "musinsa_trial";
  // 칸이 정해진 후기(fixed_box)는 등록할 글이 text_min~text_max 안인지 본다(문구 포함)
  const finalLength = finalText.trim().length;
  const finalLengthBad = rules.fixed_box && (finalLength < rules.text_min || finalLength > rules.text_max);
  const trialDue =
    trialMode && status !== "posted" && review.trial?.review_days_left != null
      ? trialDueText(review.trial.review_days_left)
      : null;
  const musinsaUrl = touch ? MUSINSA_TRIAL_HISTORY_APP_URL : MUSINSA_TRIAL_HISTORY_URL;

  return (
    <main>
      <Link href="/reviews" className="back">
        후기
      </Link>
      <div className="page-head" style={{ paddingTop: 4 }}>
        <div className={styles.product}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          {review.image_url && <img src={review.image_url} alt="" referrerPolicy="no-referrer" />}
          <div className={styles.productInfo}>
            <h1 className={styles.productName}>{review.product_name || `${platformName} 후기 #${review.id}`}</h1>
            <p className="muted small" style={{ margin: "4px 0 0" }}>
              <span className={`badge ${REVIEW_BADGE[status]}`}>{vanished ? "기간 지남" : REVIEW_STATUS_LABEL[status]}</span> {platformName}
              {review.option_text && ` · ${review.option_text}`}
              {review.delivered_at && ` · 배송 ${new Date(review.delivered_at).toLocaleDateString("ko-KR")}`}
              {trialDue && (
                <>
                  {" · "}
                  <span className={trialDue.urgent ? "warn-text" : undefined}>
                    <strong>
                      후기 마감 {trialDue.text}
                      {review.trial?.review_due && ` (${review.trial.review_due.slice(5).replace("-", ".")})`}
                    </strong>
                  </span>
                </>
              )}
              {deadline && (
                <>
                  {" · "}
                  <span className={deadline.urgent ? "warn-text" : undefined}>
                    {deadline.urgent ? <strong>작성 기한 {deadline.text}</strong> : `작성 기한 ${deadline.text}`}
                  </span>
                </>
              )}
            </p>
          </div>
        </div>
      </div>

      <WorkerNotice worker={worker} />
      {loadError && <p className="notice error">{loadError} 다시 연결하는 중…</p>}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      {/* ───── 상태 안내 ───── */}
      {status === "todo" && !trialMode && (
        <p className="notice">{platformName}에서 가져온 &apos;작성할 상품&apos;이에요. 아래에 별점과 초안을 적고 사진을 넣은 뒤 [첨삭 받기]를 눌러요.</p>
      )}
      {status === "todo" && trialMode && (
        <p className="notice">
          {platformName} 체험단 후기예요. 아래에 별점·만족도·나만의 팁·메모를 적고 [첨삭 받기]를 누르면 {platformName} 칸(
          {rules.text_min}~{rules.text_max}자)에 맞는 글이 나와요.
        </p>
      )}
      {status === "polishing" && (
        <div className="notice" role="status">
          <p>{review.error ? `잠시 멈춤: ${review.error}` : "AI가 문장을 다듬고 있어요. 보통 1분 안에 끝나요."}</p>
          <div className="actions">
            <button type="button" className="btn small" disabled={disabled} onClick={cancel}>
              첨삭 취소
            </button>
          </div>
        </div>
      )}
      {status === "approved" && (
        <div className="notice" role="status">
          <p>
            {byHand
              ? `${platformName} 후기는 앱이 대신 올리지 못해요. [등록 취소]를 누른 뒤 등록할 글을 복사해 직접 올리고 [직접 등록했어요]를 눌러요.`
              : loginLost
                ? `${platformName} 로그인을 기다려요. ${platformName} 로그인이 풀려 등록을 멈췄어요. 다시 로그인한 뒤 후기 목록의 [다시 로그인했어요]를 누르면 이어서 등록해요.`
                : `등록 대기 중이에요. PC의 Aside가 차례대로 ${platformName}에 올려요. 고치려면 먼저 등록을 취소해요.`}
          </p>
          {!byHand && loginLost && (
            <p className="small" style={{ marginTop: 6 }}>
              <Link href="/reviews">후기 목록으로 가기 ›</Link>
            </p>
          )}
          <div className="actions">
            <button type="button" className="btn small" disabled={disabled} onClick={cancel}>
              등록 취소
            </button>
          </div>
        </div>
      )}
      {status === "posting" && (
        <p className="notice" role="status">
          지금 {platformName}에 등록하는 중이에요. 끝날 때까지 고치거나 지울 수 없어요.
        </p>
      )}
      {status === "posted" && (
        <div className="notice ok">
          <p>
            {platformName}에 등록했어요{review.posted_at ? ` (${dateTime(review.posted_at)})` : ""}.
          </p>
          {review.post_detail && <p className="small" style={{ marginTop: 6, whiteSpace: "pre-wrap" }}>{review.post_detail}</p>}
        </div>
      )}
      {vanished && (
        <p className="notice warn">
          {REVIEW_MISSING_NOTE} 필요 없으면 아래에서 지워요. 다음 가져오기에서 다시 나타나면 원래 자리로 돌아가요.
        </p>
      )}
      {status === "failed" && !vanished && (
        <div className="notice error">
          <p>{review.error || "실패했어요."}</p>
          {review.post_detail && <p className="small" style={{ marginTop: 6, whiteSpace: "pre-wrap" }}>{review.post_detail}</p>}
          <p className="small" style={{ marginTop: 6 }}>
            {hasPolished ? "아래에서 고친 뒤 다시 첨삭하거나 [이대로 등록]을 눌러요." : "초안을 확인하고 다시 [첨삭 받기]를 눌러요."}
          </p>
        </div>
      )}
      {status === "needs_review" && (
        <div className="notice warn">
          <p>
            등록 결과를 확인하지 못했어요. 중복 등록을 막으려고 다시 누르지 않았어요. {platformName} 리뷰관리에서 직접 보고 알려 주세요.
          </p>
          {review.post_detail && <p className="small" style={{ marginTop: 6, whiteSpace: "pre-wrap" }}>{review.post_detail}</p>}
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={disabled} onClick={() => resolve(true)}>
              등록돼 있어요
            </button>
            <button type="button" className="btn grow" disabled={disabled} onClick={() => resolve(false)}>
              등록 안 됐어요
            </button>
          </div>
        </div>
      )}

      {/* ───── 첨삭 전/후 ───── */}
      {showCompare && (
        <section className="card" aria-labelledby="compare-heading">
          <h2 id="compare-heading">첨삭 확인</h2>
          <p className="card-sub">
            왼쪽이 내 초안, 오른쪽이 AI가 다듬은 글이에요. 아래 &apos;등록할 글&apos;을 고친 뒤 {byHand ? "복사해 직접 올리고 [직접 등록했어요]를" : "[이대로 등록]을"} 눌러요.
          </p>
          {styleRefText && <p className="hint">{styleRefText}</p>}
          {rules.fixed_box && polishedShort && (
            <p className="notice warn">
              첨삭본이 {polishedLength}자예요({platformName}는 {rules.text_min}자 이상). 아래 &apos;내 경험&apos;의 메모를 몇 줄
              더 적고 [다시 첨삭 받기]를 눌러 보세요.
            </p>
          )}
          {!rules.fixed_box && polishedShort && (
            <p className="notice warn">
              첨삭본이 {polishedLength}자예요({rules.text_min}자 목표). 초안을 조금 더 적으면 길어져요. 아래 &apos;내
              경험&apos;의 질문을 눌러 몇 줄 더 적고 [다시 첨삭 받기]를 눌러 보세요.
            </p>
          )}
          <div className={styles.compare}>
            <div>
              <span className="label">내 초안</span>
              <p className={styles.compareText}>{review.draft}</p>
            </div>
            <div>
              <span className="label">첨삭본</span>
              <p className={styles.compareText}>{review.polished}</p>
            </div>
          </div>

          {trialMode && <MusinsaTrialSteps review={review} fields={fields} />}
          {hasTitle && (
            <>
              <div className={styles.titleRow}>
                <label htmlFor="title">한줄 요약</label>
                <span className={`small ${titleTooLong ? "warn-text" : "muted"}`}>
                  {title.trim().length}/{rules.title_max}자
                </span>
              </div>
              <input id="title" type="text" value={title} maxLength={rules.title_max} disabled={!editable || disabled} onChange={(e) => setTitle(e.target.value)} />
            </>
          )}

          <div className={styles.titleRow}>
            <label htmlFor="final_text">{trialMode ? "3. 어떤 점이 좋았나요? (본문)" : "등록할 글"}</label>
            {rules.fixed_box ? (
              <span className={`small ${finalLengthBad ? "warn-text" : "muted"}`}>
                {finalLength}/{rules.text_max}
              </span>
            ) : (
              <span className="small muted">{finalLength}자</span>
            )}
          </div>
          <textarea
            id="final_text"
            rows={10}
            maxLength={FINAL_MAX}
            value={finalText}
            disabled={!editable || disabled}
            onChange={(e) => setFinalText(e.target.value)}
          />
          {rules.notice && <p className="hint">체험단 상품이라 무상 제공 문구가 끝에 붙어 있어요. 지우지 마세요.</p>}
          {finalLengthBad && (
            <p className="hint warn-text">
              {platformName} 본문은 {rules.text_min}자 이상 {rules.text_max}자까지예요(무상 제공 문구 포함).
            </p>
          )}
          {trialMode && (
            <ol className="small" style={{ margin: "12px 0 0", paddingLeft: 20, lineHeight: 1.7 }} start={4}>
              <li>사진 첨부: 사진 5장 이상 · 착용(사용) 사진 1장 포함 · 직접 찍은 사진만(AI 편집 금지)</li>
              <li>동의 체크 1개(홍보 콘텐츠 사용 동의) → [등록하기]</li>
            </ol>
          )}
          {editable && trialMode && (
            <>
              <p className="hint" style={{ marginTop: 12 }}>
                앱은 무신사에 대신 올리지 않아요. 본문을 복사해 무신사 당첨 탭의 [체험단 후기 작성]에 붙이고, 별점·만족도·사진·동의는 직접
                고른 뒤 등록하고 [직접 등록했어요]를 눌러요.
              </p>
              <div className="actions" style={{ marginTop: 8 }}>
                <button type="button" className="btn grow" disabled={disabled || !finalText.trim()} onClick={() => copy("본문", finalText.trim())}>
                  {copied === "본문" ? "본문 복사됨" : "본문 복사"}
                </button>
                <a className="btn grow" href={musinsaUrl} target="_blank" rel="noopener noreferrer">
                  무신사에서 열기
                </a>
              </div>
              <div className="actions" style={{ marginTop: 8 }}>
                <button type="button" className="btn grow" disabled={disabled || !finalDirty} onClick={saveFinal}>
                  본문 저장
                </button>
                <button type="button" className="btn primary grow" disabled={disabled || !finalText.trim()} onClick={manualPosted}>
                  {busy === "등록됨으로 바꾸는 중" ? busy : "직접 등록했어요"}
                </button>
              </div>
            </>
          )}
          {editable && byHand && !trialMode && (
            <>
              <p className="hint" style={{ marginTop: 12 }}>
                {platformName} 후기는 앱이 대신 올리지 못해요. 한줄 요약과 등록할 글을 복사해 {platformName}에 직접 올린 뒤 [직접 등록했어요]를 눌러요.
              </p>
              <div className="actions" style={{ marginTop: 8 }}>
                <button type="button" className="btn grow" disabled={disabled || !title.trim()} onClick={() => copy("한줄 요약", title.trim())}>
                  {copied === "한줄 요약" ? "한줄 요약 복사됨" : "한줄 요약 복사"}
                </button>
                <button type="button" className="btn grow" disabled={disabled || !finalText.trim()} onClick={() => copy("등록할 글", finalText.trim())}>
                  {copied === "등록할 글" ? "등록할 글 복사됨" : "등록할 글 복사"}
                </button>
              </div>
              <div className="actions" style={{ marginTop: 8 }}>
                <button type="button" className="btn grow" disabled={disabled || !finalDirty} onClick={saveFinal}>
                  등록할 글 저장
                </button>
                <button
                  type="button"
                  className="btn primary grow"
                  disabled={disabled || !finalText.trim() || titleTooLong}
                  onClick={manualPosted}
                >
                  {busy === "등록됨으로 바꾸는 중" ? busy : "직접 등록했어요"}
                </button>
              </div>
            </>
          )}
          {editable && !byHand && (
            <>
              {needsRating && (
                <p className="hint warn-text" style={{ marginTop: 12 }}>
                  별점을 골라야 등록할 수 있어요. 아래 &apos;내 경험&apos;에서 별점을 고르고 저장해 주세요.
                </p>
              )}
              <div className="actions" style={{ marginTop: 12 }}>
                <button type="button" className="btn grow" disabled={disabled || !finalDirty} onClick={saveFinal}>
                  등록할 글 저장
                </button>
                <button
                  type="button"
                  className="btn primary grow"
                  disabled={disabled || !finalText.trim() || titleTooLong || needsRating}
                  title={needsRating ? "별점을 골라야 등록할 수 있어요" : undefined}
                  onClick={approve}
                >
                  {busy === "등록 요청하는 중" ? busy : "이대로 등록"}
                </button>
              </div>
            </>
          )}
        </section>
      )}

      {(status === "approved" || status === "posting" || status === "posted") && review.final_text && (
        <section className="card" aria-labelledby="final-heading">
          <h2 id="final-heading">등록할 글</h2>
          {review.title && <p style={{ fontWeight: 800, margin: "0 0 8px" }}>{review.title}</p>}
          <p className={styles.compareText}>{review.final_text}</p>
        </section>
      )}

      {/* ───── 내 경험(초안) ───── */}
      <section className="card" aria-labelledby="draft-heading">
        <h2 id="draft-heading">내 경험</h2>
        {rules.peers && ["todo", "draft", "polished"].includes(status) && (
          <>
          <div className="notice-row" style={{ marginBottom: 12 }}>
            <p className="small muted">
              {ref?.peer_count
                ? `다른 구매자 리뷰 ${ref.peer_count}개를 읽어 뒀어요${ref.topics?.length ? `(자주 나오는 것: ${ref.topics.join("·")})` : ""}. 첨삭은 말투·흐름만 참고해요.`
                : ref?.peer_read_at
                  ? "이 상품에서 읽을 다른 구매자 리뷰가 없었어요."
                  : `다른 구매자 리뷰는 [${platformName}에서 가져오기] 때 읽어 와요(상품 링크가 있어야 해요).`}
              {peerNote && <><br />{peerNote}</>}
            </p>
            <button type="button" className="btn small" disabled={disabled} onClick={refreshPeers}>
              {busy === "다른 구매자 리뷰 요청하는 중" ? "요청하는 중…" : "상품 정보·리뷰 다시 읽기"}
            </button>
          </div>
          {/* 상품 페이지에서 읽어 온 판매자 설명 요약(첨삭이 상품을 바르게 부르는 데만 씀) */}
          {ref?.product_info ? (
            <details className="fold" style={{ marginTop: 0, marginBottom: 12 }}>
              <summary>읽어 온 상품 정보</summary>
              <p className={styles.compareText}>{ref.product_info}</p>
              <p className="small muted" style={{ margin: "6px 0 0" }}>
                첨삭은 상품을 바르게 부르고 내 경험과 이어 줄 때만 이 설명을 써요. 겪지 않은 효과는 쓰지 않아요.
              </p>
            </details>
          ) : (
            <p className="small muted" style={{ margin: "0 0 12px" }}>
              {ref?.peer_read_at
                ? "상품 페이지에서 읽을 수 있는 상품 정보가 없었어요(설명이 이미지로만 되어 있을 수 있어요)."
                : `상품 정보는 [${platformName}에서 가져오기] 때 읽어 와요.`}
            </p>
          )}
          </>
        )}
        {editable ? (
          <ReviewFields
            rules={rules}
            value={fields}
            onChange={setFields}
            disabled={disabled}
            idPrefix="edit"
            topics={review.style_ref?.topics ?? []}
          />
        ) : (
          <p className={styles.compareText}>{review.draft || "초안 없음"}</p>
        )}
      </section>

      {/* ───── 상품 ───── */}
      <details className="card" open={editable && !review.source_key && !review.product_name}>
        <summary>
          <strong>상품 정보</strong>
        </summary>
        <label htmlFor="product_name">상품명</label>
        <input
          id="product_name"
          type="text"
          maxLength={300}
          value={product.product_name}
          disabled={!editable || disabled}
          onChange={(e) => setProduct({ ...product, product_name: e.target.value })}
        />
        <label htmlFor="option_text">옵션</label>
        <input
          id="option_text"
          type="text"
          maxLength={300}
          value={product.option_text}
          disabled={!editable || disabled}
          onChange={(e) => setProduct({ ...product, option_text: e.target.value })}
        />
        <label htmlFor="product_url">
          상품 링크
          <span className="hint">선택. 앱은 이 페이지를 읽지 않아요.</span>
        </label>
        <input
          id="product_url"
          type="url"
          maxLength={1000}
          value={product.product_url}
          disabled={!editable || disabled}
          onChange={(e) => setProduct({ ...product, product_url: e.target.value })}
        />
        {review.review_url && <p className="hint">리뷰 작성 화면 주소가 있어 Aside가 그 화면으로 바로 가서 등록해요.</p>}
      </details>

      {/* ───── 사진(무신사 체험단은 무신사에 직접 붙이므로 숨긴다) ───── */}
      {trialMode ? (
        <p className="notice" role="note">
          사진은 무신사 후기 화면에 직접 붙여요: 사진 5장 이상 · 착용(사용) 사진 1장 포함 · 직접 찍은 사진만(AI로 만들거나 편집한
          사진은 적립금 회수).
        </p>
      ) : (
      <section className="card" aria-labelledby="photos-heading">
        <div className="card-head">
          <h2 id="photos-heading">사진</h2>
          <span className="muted small">
            {review.photos.length}/{REVIEW_MAX_PHOTOS}장
          </span>
        </div>
        <p className="card-sub">이 순서대로 {platformName}에 붙어요. 얼굴이 나온 사진은 &quot;얼굴 가리기&quot;를 켜요.</p>
        {editable && review.photos.length < REVIEW_MAX_PHOTOS && (
          <>
            <label htmlFor="add-photos" className="sr-only">
              사진 더하기
            </label>
            <input id="add-photos" type="file" accept="image/*,.heic,.heif" multiple disabled={disabled} onChange={addPhotos} />
          </>
        )}
        <PhotoGrid
          photos={grid}
          disabled={!editable || disabled}
          onMove={(index, offset) => {
            const ids = review.photos.map((p) => p.id);
            const target = index + offset;
            [ids[index], ids[target]] = [ids[target], ids[index]];
            photoAction(() => reviewApi.reorderPhotos(id, ids));
          }}
          onRemove={(index) => photoAction(() => reviewApi.removePhoto(id, review.photos[index].id))}
          onBlur={(index, blur) => photoAction(() => reviewApi.setPhotoBlur(id, review.photos[index].id, blur))}
        />
        {review.photos.length === 0 && <p className="muted small">사진이 없어요.</p>}
      </section>
      )}

      {/* ───── 지우기 ───── */}
      {status !== "posting" && (
        <div className="actions" style={{ margin: "16px 0" }}>
          {confirmingDelete ? (
            <>
              <p className="small" style={{ flexBasis: "100%", margin: 0 }}>
                {status === "posted"
                  ? `우리 앱 기록만 지워요. ${platformName}에 올린 후기는 그대로예요.`
                  : review.source_key
                    ? `지우면 다음에 ${platformName}에서 가져올 때 다시 나타날 수 있어요.`
                    : "후기와 사진을 지울까요?"}
              </p>
              <button type="button" className="btn danger grow" disabled={disabled} onClick={remove}>
                지우기
              </button>
              <button type="button" className="btn grow" disabled={disabled} onClick={() => setConfirmingDelete(false)}>
                그대로 두기
              </button>
            </>
          ) : (
            <button type="button" className="link-btn" disabled={disabled} onClick={() => setConfirmingDelete(true)}>
              이 후기 지우기
            </button>
          )}
        </div>
      )}

      {/* ───── 아래 고정 버튼(초안 단계) ───── */}
      {editable && REVIEW_POLISHABLE.includes(status) && (
        <div className="dock">
          <button type="button" className="btn" disabled={disabled || !inputsDirty} onClick={save}>
            {busy === "저장하는 중" ? busy : "저장"}
          </button>
          <button type="button" className="btn primary" disabled={disabled || draftShort} onClick={polish}>
            {busy === "첨삭 요청하는 중"
              ? busy
              : draftShort
                ? `초안을 ${REVIEW_MIN_DRAFT}자 이상 적어요`
                : hasPolished
                  ? "다시 첨삭 받기"
                  : "첨삭 받기"}
          </button>
        </div>
      )}
      {editable && status === "needs_review" && inputsDirty && (
        <div className="dock">
          <button type="button" className="btn primary" disabled={disabled} onClick={save}>
            저장
          </button>
        </div>
      )}
    </main>
  );
}

/** 무신사 '체험단 후기 작성' 화면 순서: 1. 별점 2. 만족도(질문마다 고른 칸). 3~5(본문·사진·동의)는 아래에 이어진다. */
function MusinsaTrialSteps({ review, fields }: { review: Review; fields: ReviewFieldsValue }) {
  const survey = fields.answers.survey ?? [];
  return (
    <>
      <ol className="small" style={{ margin: "12px 0 0", paddingLeft: 20, lineHeight: 1.7 }}>
        <li>
          별점:{" "}
          {fields.rating ? <strong>{"★".repeat(fields.rating)}</strong> : <span className="warn-text">아래 &apos;내 경험&apos;에서 골라요</span>}
        </li>
        <li>
          만족도
          <ul style={{ margin: 0, paddingLeft: 16 }}>
            {survey.map((item) => (
              <li key={item.key}>
                {item.question} → <strong className={item.step ? undefined : "warn-text"}>{surveyStepText(item)}</strong>
              </li>
            ))}
          </ul>
        </li>
      </ol>
      {!review.answers?.tip && (
        <p className="hint warn-text">나만의 팁이 없어요. 체험단 필수 미션이라 아래 &apos;내 경험&apos;에 적고 다시 첨삭하면 좋아요.</p>
      )}
    </>
  );
}
