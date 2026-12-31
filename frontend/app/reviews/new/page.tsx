"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState, type ChangeEvent, type FormEvent } from "react";

import {
  ApiError,
  isRedirectingToLogin,
  REVIEW_PLATFORM_LABEL,
  reviewApi,
  type ReviewPlatform,
  type ReviewRules,
} from "@/lib/api";
import { shrinkPhotos } from "@/lib/photoPrep";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import { PhotoGrid, useObjectUrls } from "../PhotoGrid";
import { cleanAnswers, ReviewFields, type ReviewFieldsValue } from "../ReviewFields";

type Picked = { key: number; file: File; blurFaces: boolean };

let nextKey = 1;

// 쇼핑몰별 안내 글(규칙이 아니라 보기 글). 대신 등록 여부에 따라 달라지는 상품명 안내는 서버 규칙(agent_post)으로 고른다
const URL_PLACEHOLDER: Record<ReviewPlatform, string> = {
  coupang: "https://www.coupang.com/vp/products/…",
  musinsa: "https://www.musinsa.com/products/…",
};

export default function NewReviewPage() {
  const router = useRouter();
  const [platform, setPlatform] = useState<ReviewPlatform>("coupang");
  const [productUrl, setProductUrl] = useState("");
  const [productName, setProductName] = useState("");
  const [optionText, setOptionText] = useState("");
  const [fields, setFields] = useState<ReviewFieldsValue>({ rating: null, answers: {}, draft: "" });
  const [photos, setPhotos] = useState<Picked[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const urls = useObjectUrls(photos);
  // 쇼핑몰·종류별 규칙 표(서버 app/reviews/rules.py). 새 후기는 항상 구매 후기
  const [table, setTable] = useState<ReviewRules[] | null>(null);
  const [tableError, setTableError] = useState(false);
  useEffect(() => {
    let cancelled = false;
    reviewApi.rules().then(
      (data) => !cancelled && setTable(data),
      () => !cancelled && !isRedirectingToLogin() && setTableError(true),
    );
    return () => {
      cancelled = true;
    };
  }, []);
  const rules = table?.find((r) => r.platform === platform && r.kind === "purchase") ?? null;

  const dirty = Boolean(fields.draft.trim() || photos.length || productName.trim() || productUrl.trim());
  useLeaveGuard(dirty && !submitting, "적은 후기가 아직 저장되지 않았어요. 나갈까요?");

  // 사진 수·첨삭 최소 초안 한도는 서버 규칙으로. 규칙을 아직 못 받았으면 입력 칸도 없으니 첨삭은 막아 둔다(검사는 서버가 다시 한다)
  const maxPhotos = rules?.max_photos ?? null;
  const tooMany = maxPhotos !== null && photos.length > maxPhotos;
  const draftShort = !rules || fields.draft.trim().length < rules.draft_min;
  const grid = useMemo(
    () => photos.map((p) => ({ key: p.key, src: urls[p.key] ?? "", blurFaces: p.blurFaces, name: p.file.name })),
    [photos, urls],
  );

  function addFiles(e: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(e.target.files ?? []);
    e.target.value = "";
    setPhotos((prev) => [...prev, ...files.map((file) => ({ key: nextKey++, file, blurFaces: false }))]);
  }

  function move(index: number, offset: -1 | 1) {
    setPhotos((prev) => {
      const next = [...prev];
      const target = index + offset;
      if (target < 0 || target >= next.length) return prev;
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
  }

  async function submit(e: FormEvent, polishAfter: boolean) {
    e.preventDefault();
    if (submitting || tooMany) return;
    setSubmitting(true);
    setError("");
    try {
      setProgress("사진 준비 중");
      const files = await shrinkPhotos(
        photos.map((p) => p.file),
        (done, total) => setProgress(`사진 준비 중 ${done}/${total}`),
      );
      const form = new FormData();
      form.append("platform", platform);
      form.append("kind", "purchase");
      form.append("product_url", productUrl.trim());
      form.append("product_name", productName.trim());
      form.append("option_text", optionText.trim());
      if (fields.rating) form.append("rating", String(fields.rating));
      form.append("answers", JSON.stringify(cleanAnswers(fields.answers)));
      form.append("draft", fields.draft.trim());
      files.forEach((file, i) => {
        form.append("photos", file);
        form.append("photo_blur", photos[i].blurFaces ? "1" : "0");
      });
      const review = await reviewApi.create(form, (ratio) => setProgress(`올리는 중 ${Math.round(ratio * 100)}%`));
      if (polishAfter) {
        try {
          await reviewApi.polish(review.id);
        } catch {
          // 첨삭 요청이 실패해도 후기는 만들어졌다. 편집 화면에서 다시 누를 수 있다.
        }
      }
      router.replace(`/reviews/${review.id}`);
    } catch (err) {
      if (isRedirectingToLogin()) return;
      const message = err instanceof ApiError ? err.message : "올리지 못했어요.";
      // 고른 칸에는 번호만 보이므로 몇 번 사진인지도 알려 준다
      const bad = photos.findIndex((p) => message.startsWith(`${p.file.name.replace(/\.[^.]+$/, "")}.`));
      setError(bad < 0 ? message : `사진 ${bad + 1} · ${message}`);
      setSubmitting(false);
      setProgress("");
    }
  }

  return (
    <main>
      <Link href="/reviews" className="back">
        후기
      </Link>
      <div className="page-head" style={{ paddingTop: 4 }}>
        <h1>새 후기</h1>
        <p className="page-lead">초안과 사진을 올리면 AI가 맞춤법과 문장만 다듬어요. 등록 전에 꼭 확인해요.</p>
      </div>

      <form onSubmit={(e) => submit(e, true)}>
        <section className="card" aria-labelledby="product-heading">
          <h2 id="product-heading">상품</h2>
          <span className="label" id="platform-label" style={{ marginTop: 0 }}>
            쇼핑몰
          </span>
          <div className="chips" role="radiogroup" aria-labelledby="platform-label">
            {(["coupang", "musinsa"] as const).map((p) => (
              <button
                key={p}
                type="button"
                className="chip"
                role="radio"
                aria-checked={platform === p}
                disabled={submitting}
                onClick={() => setPlatform(p)}
              >
                {REVIEW_PLATFORM_LABEL[p]}
              </button>
            ))}
          </div>

          <label htmlFor="product_url">
            상품 링크
            <span className="hint">선택. {REVIEW_PLATFORM_LABEL[platform]} 앱·사이트에서 공유한 상품 주소. 앱은 이 페이지를 읽지 않아요.</span>
          </label>
          <input
            id="product_url"
            type="url"
            inputMode="url"
            maxLength={1000}
            placeholder={URL_PLACEHOLDER[platform]}
            value={productUrl}
            disabled={submitting}
            onChange={(e) => setProductUrl(e.target.value)}
          />

          <label htmlFor="product_name">
            상품명
            <span className="hint">
              {!rules
                ? "선택."
                : rules.agent_post
                  ? `선택. 비워 두면 등록할 때 ${rules.platform_name} 화면의 이름으로 채워요.`
                  : `선택. ${rules.platform_name} 후기는 직접 올리니 내가 알아볼 이름을 적어 두면 좋아요. 첨삭에도 이 이름을 써요.`}
            </span>
          </label>
          <input id="product_name" type="text" maxLength={300} value={productName} disabled={submitting} onChange={(e) => setProductName(e.target.value)} />

          <label htmlFor="option_text">
            옵션
            <span className="hint">선택. 예: 옐로우, 275-280</span>
          </label>
          <input id="option_text" type="text" maxLength={300} value={optionText} disabled={submitting} onChange={(e) => setOptionText(e.target.value)} />
        </section>

        <section className="card" aria-labelledby="draft-heading">
          <h2 id="draft-heading">내 경험</h2>
          {rules ? (
            <ReviewFields rules={rules} value={fields} onChange={setFields} disabled={submitting} idPrefix="new" />
          ) : (
            <p className={tableError ? "notice error" : "muted small"} role={tableError ? "alert" : "status"}>
              {tableError ? "입력 칸을 불러오지 못했어요. 화면을 새로 고쳐 주세요." : "입력 칸을 불러오는 중이에요."}
            </p>
          )}
        </section>

        <section className="card" aria-labelledby="photos-heading">
          <div className="card-head">
            <h2 id="photos-heading">사진</h2>
            <span className="muted small">
              {maxPhotos === null ? `${photos.length}장` : `${photos.length}/${maxPhotos}장`}
            </span>
          </div>
          <p className="card-sub">이 순서대로 쇼핑몰에 붙어요. 얼굴이 나온 사진은 &quot;얼굴 가리기&quot;를 켜요. 위치 정보는 저장할 때 지워져요.</p>
          <label htmlFor="photos" className="sr-only">
            사진 고르기
          </label>
          <input id="photos" type="file" accept="image/*,.heic,.heif" multiple disabled={submitting} onChange={addFiles} />
          {tooMany && maxPhotos !== null && (
            <p className="notice error">
              사진은 {maxPhotos}장까지예요. {photos.length - maxPhotos}장을 빼 주세요.
            </p>
          )}
          <PhotoGrid
            photos={grid}
            disabled={submitting}
            onMove={move}
            onRemove={(index) => setPhotos((prev) => prev.filter((_, i) => i !== index))}
            onBlur={(index, blur) => setPhotos((prev) => prev.map((p, i) => (i === index ? { ...p, blurFaces: blur } : p)))}
          />
        </section>

        {error && (
          <div className="notice error" role="alert">
            <p>올리지 못했어요. {error}</p>
            <p className="small" style={{ marginTop: 6 }}>
              적은 내용과 사진은 그대로 있어요.
            </p>
          </div>
        )}
        {submitting && (
          <p className="muted small" role="status" aria-live="polite">
            {progress}. 다 올라갈 때까지 화면을 켜 두세요.
          </p>
        )}

        <div className="dock">
          <button type="button" className="btn" disabled={submitting || tooMany} onClick={(e) => submit(e, false)}>
            저장만
          </button>
          <button type="submit" className="btn primary" disabled={submitting || tooMany || draftShort}>
            {submitting ? progress || "올리는 중" : draftShort && rules ? `초안을 ${rules.draft_min}자 이상 적어요` : "올리고 첨삭 받기"}
          </button>
        </div>
      </form>
    </main>
  );
}
