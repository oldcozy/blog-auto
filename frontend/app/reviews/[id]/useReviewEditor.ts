"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";

import { api, ApiError, isNotFound, isRedirectingToLogin, loginsApi, reviewApi, type Review, type WorkerStatus } from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { shrinkPhotos } from "@/lib/photoPrep";
import { startPolling } from "@/lib/poll";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import { cleanAnswers, type ReviewFieldsValue } from "../ReviewFields";

const REFRESH_MS = 3000;

type Product = { product_url: string; product_name: string; option_text: string };
type ReviewChanges = Parameters<typeof reviewApi.update>[1];

// 무신사 체험단 후기에 만족도 질문이 없으면(예전에 만든 후기) 기본 질문(의류)을 채운다
export const fieldsOf = (r: Review): ReviewFieldsValue => ({
  rating: r.rating,
  answers:
    r.rules.fields.includes("survey") && !r.answers?.survey?.length
      ? { ...(r.answers ?? {}), survey: r.rules.survey_default }
      : (r.answers ?? {}),
  draft: r.draft,
});
const productOf = (r: Review): Product => ({ product_url: r.product_url, product_name: r.product_name, option_text: r.option_text });
const finalOf = (r: Review) => r.final_text || r.polished;
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** 서버 값(review)과 비교해 고친 칸만 모은다. answers는 통째로(서버가 통째로 바꾼다), 서버만 쓰는 칸은 빼고 보낸다. */
function changedInputs(review: Review, fields: ReviewFieldsValue, product: Product): ReviewChanges {
  const base = fieldsOf(review);
  const changes: ReviewChanges = {};
  const baseProduct = productOf(review);
  for (const key of Object.keys(product) as (keyof Product)[]) {
    if (product[key] !== baseProduct[key]) changes[key] = product[key];
  }
  if (!same(fields.answers, base.answers)) changes.answers = cleanAnswers(fields.answers);
  if (fields.draft !== base.draft) changes.draft = fields.draft;
  if (fields.rating !== base.rating) {
    if (fields.rating) changes.rating = fields.rating;
    else changes.clear_rating = true;
  }
  return changes;
}

/** 후기 한 편 편집 상태: 서버 값(review) + 화면에서 고친 값(fields·product·finalText·title)과 요청들.
 *  서버 값은 receive 한 곳으로만 들어온다. 입력 칸은 상태가 바뀌었거나(첨삭 끝남 등) 내 요청의 결과일 때만 새로 채운다. */
export function useReviewEditor(id: number) {
  const router = useRouter();
  const [review, setReview] = useState<Review | null>(null);
  const [missing, setMissing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [fields, setFields] = useState<ReviewFieldsValue>({ rating: null, answers: {}, draft: "" });
  const [product, setProduct] = useState<Product>({ product_url: "", product_name: "", option_text: "" });
  const [finalText, setFinalText] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [photoError, setPhotoError] = useState("");
  const [peerNote, setPeerNote] = useState("");
  const [copied, setCopied] = useState("");
  const [pollKey, setPollKey] = useState(0);
  // 로그인이 풀린 쇼핑몰(service_logins). 풀린 동안 앱이 대신 올리는 등록 대기 후기는 '로그인 기다림'(login-state.md 후기 2)
  const [lostLogins, setLostLogins] = useState<string[]>([]);
  const baseline = useRef<Review | null>(null);

  /** 서버 값을 받는다. withInputs면 입력 칸도 서버 값으로 맞춘다(아니면 고치던 칸은 그대로). */
  const receive = useCallback((next: Review, withInputs: boolean) => {
    baseline.current = next;
    setReview(next);
    if (!withInputs) return;
    setFields(fieldsOf(next));
    setProduct(productOf(next));
    setFinalText(finalOf(next));
    setTitle(next.title);
  }, []);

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

  useEffect(() => {
    let cancelled = false;
    // 처음 열 때만 '처음'이다. 요청 뒤 다시 시작하는 폴링(pollKey)은 고치던 칸을 덮지 않는다(사진 고치기·다시 읽기 뒤)
    let first = !baseline.current || baseline.current.id !== id;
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
      // 상태가 바뀌었을 때만 입력 칸을 새로 채운다(첨삭 끝남 등). 고치는 중에는 상태가 바뀌지 않는다.
      if (first || !prev || prev.status !== data.status) receive(data, true);
      else if (prev.updated_at !== data.updated_at) receive(data, false);
      first = false;
      const working = data.status === "polishing" || data.status === "approved" || data.status === "posting";
      setWorker(data.status === "polishing" ? await api.workerStatus() : null);
      return working;
    }, REFRESH_MS);
    return () => {
      cancelled = true;
      stop();
    };
  }, [id, receive, pollKey]);

  const editable = !!review && review.can_edit;
  const inputsDirty = !!review && (!same(fields, fieldsOf(review)) || !same(product, productOf(review)));
  const finalDirty = !!review && (finalText !== finalOf(review) || title !== review.title);
  useLeaveGuard(editable && (inputsDirty || finalDirty), "고친 내용이 아직 저장되지 않았어요. 나갈까요?");

  /** 요청 하나. 돌려받은 후기가 있으면 입력 칸까지 그 값으로 맞춘다. */
  async function run(label: string, action: () => Promise<Review | void>) {
    setBusy(label);
    setError("");
    try {
      const next = await action();
      if (next) receive(next, true);
      setPollKey((k) => k + 1);
    } catch (e) {
      if (!isRedirectingToLogin()) setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  /** 초안·상품 칸 중 바뀐 칸만 저장한다(바뀐 것이 없으면 요청하지 않음). */
  async function saveInputs(): Promise<Review> {
    if (!review) throw new Error("후기를 불러오지 못했어요.");
    const changes = changedInputs(review, fields, product);
    if (!Object.keys(changes).length) return review;
    return reviewApi.update(review.id, changes);
  }

  /** 입력 칸은 그대로 두고 서버 값(사진·다른 구매자 리뷰)만 새로 받는 요청. */
  const refresh = (label: string, action: () => Promise<Review>) =>
    run(label, async () => {
      receive(await action(), false);
    });

  const actions = {
    save: () => run("저장하는 중", saveInputs),
    polish: () =>
      run("첨삭 요청하는 중", async () => {
        const saved = await saveInputs();
        receive(saved, true);
        return reviewApi.polish(saved.id);
      }),
    saveFinal: () => run("저장하는 중", () => reviewApi.update(id, { final_text: finalText, title })),
    approve: () =>
      run("등록 요청하는 중", async () => {
        await saveInputs();
        return reviewApi.approve(id, finalText, title);
      }),
    // 무신사처럼 앱이 올리지 못하는 쇼핑몰: 복사해 직접 올린 뒤 [직접 등록했어요](BACKLOG R2)
    manualPosted: () =>
      run("등록됨으로 바꾸는 중", async () => {
        await saveInputs();
        return reviewApi.manualPosted(id, finalText, title);
      }),
    copy: (label: string, text: string) =>
      run(`${label} 복사하는 중`, async () => {
        await copyText(text);
        setCopied(label);
      }),
    cancel: () => run("취소하는 중", () => reviewApi.cancel(id)),
    refreshPeers: () =>
      refresh("다른 구매자 리뷰 요청하는 중", async () => {
        const result = await reviewApi.refreshPeers(id);
        setPeerNote(result.message);
        return result.review;
      }),
    resolve: (posted: boolean) => run("정리하는 중", () => reviewApi.resolve(id, posted)),
    remove: () =>
      run("지우는 중", async () => {
        await reviewApi.remove(id);
        router.replace("/reviews");
      }),
    addPhotos: async (e: ChangeEvent<HTMLInputElement>) => {
      const picked = Array.from(e.target.files ?? []);
      e.target.value = "";
      if (!picked.length) return;
      setPhotoError("");
      await run("사진 올리는 중", async () => {
        const files = await shrinkPhotos(picked);
        const form = new FormData();
        files.forEach((file) => {
          form.append("photos", file);
          form.append("photo_blur", "0");
        });
        try {
          receive(await reviewApi.addPhotos(id, form), false);
        } catch (err) {
          // 사진 때문에 못 받은 까닭은 고르기 칸 옆에 보인다(#246)
          if (!(err instanceof ApiError) || ![400, 413, 422].includes(err.status)) throw err;
          setPhotoError(picked.length > 1 ? `${err.message} (이번에 고른 사진은 모두 안 들어갔어요. 그 사진을 빼고 다시 골라 주세요.)` : err.message);
        }
      });
    },
    reorderPhotos: (ids: number[]) => refresh("사진 고치는 중", () => reviewApi.reorderPhotos(id, ids)),
    removePhoto: (photoId: number) => refresh("사진 고치는 중", () => reviewApi.removePhoto(id, photoId)),
    setPhotoBlur: (photoId: number, blur: boolean) => refresh("사진 고치는 중", () => reviewApi.setPhotoBlur(id, photoId, blur)),
  };

  return {
    review,
    missing,
    loadError,
    worker,
    lostLogins,
    editable,
    fields,
    setFields,
    product,
    setProduct,
    finalText,
    setFinalText,
    title,
    setTitle,
    busy,
    error,
    photoError,
    peerNote,
    copied,
    inputsDirty,
    finalDirty,
    actions,
  };
}

export type ReviewEditor = ReturnType<typeof useReviewEditor>;
