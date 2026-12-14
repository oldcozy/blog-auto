"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { DecorFields, StoreInputs, storeCount } from "@/components/DecorFields";
import { MemoFields } from "@/components/MemoFields";
import { PhotoPicker, type PickedPhoto } from "@/components/PhotoPicker";
import { api, ApiError, EMPTY_DECOR, isRedirectingToLogin, refIds, trialApi, type Decor, type Trial } from "@/lib/api";
import {
  clearDraft,
  loadPhotos,
  prunePhotos,
  readDraft,
  savePhotos,
  writeDraft,
  type NewDraft,
} from "@/lib/draftStore";
import { EMPTY_MEMO, MANY_PHOTOS, SHORT_MEMO_CHARS, type MemoText } from "@/lib/memo";
import { shrinkPhotos } from "@/lib/photoPrep";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

const MAX_PHOTOS = 20;
const SAVE_DELAY_MS = 500;

type Progress = { kind: "prep"; done: number; total: number } | { kind: "upload"; ratio: number };

/** 적은 것이 하나라도 있는지(빈 화면은 임시 저장하지 않는다). */
function hasContent(memo: MemoText, decor: Decor, photoCount: number): boolean {
  if (photoCount > 0) return true;
  if (Object.values(memo).some((value) => value.trim())) return true;
  return (Object.keys(EMPTY_DECOR) as (keyof Decor)[]).some((key) => {
    const value = decor[key];
    return typeof value === "string" ? value.trim() !== String(EMPTY_DECOR[key]).trim() : value !== EMPTY_DECOR[key];
  });
}

/**
 * 임시 저장에서 되살린 꾸미기 값. 예전 저장에 남은 칸(별점 등)은 버리고, 새로 고를 수 없게 된 컨셉
 * (네이버 감성·맛집 리뷰형·참고 글 돌아가며)은 담백하게로 바꾼다(2026-12-14).
 */
function restoredDecor(saved: Partial<Decor> | undefined): Decor {
  const decor = Object.fromEntries(
    (Object.keys(EMPTY_DECOR) as (keyof Decor)[]).map((key) => [key, String(saved?.[key] ?? EMPTY_DECOR[key])]),
  ) as Decor;
  return refIds(decor.decor_style).length ? decor : { ...decor, decor_style: "plain" };
}

/** 가게 이름 칸은 따로 그리므로 접힌 '가게 정보 직접 적기'에 적은 칸 수는 이름을 뺀다. */
const otherStoreCount = (decor: Decor) => storeCount(decor) - (decor.store_name.trim() ? 1 : 0);

/** 체험단으로 장소/주제 칸 채울 문구: 브랜드가 제목에 없으면 앞에 붙인다. */
function trialPlace(trial: Trial): string {
  const title = trial.title.trim();
  const brand = trial.brand.trim();
  return brand && !title.includes(brand) ? `${brand} ${title}` : title;
}

/** 주소의 ?trial=<id>. 없거나 이상하면 null. */
function trialIdFromUrl(): number | null {
  const value = new URLSearchParams(window.location.search).get("trial");
  const id = value && /^[0-9]+$/.test(value) ? Number(value) : NaN;
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

const savedAtLabel = (time: number) =>
  new Date(time).toLocaleString("ko-KR", { month: "numeric", day: "numeric", hour: "numeric", minute: "2-digit" });

export default function NewPost() {
  const router = useRouter();
  // checking: 남은 임시 저장 확인 중, offer: 이어서 쓸지 묻는 중, editing: 입력 화면
  const [phase, setPhase] = useState<"checking" | "offer" | "editing">("checking");
  const [offer, setOffer] = useState<NewDraft | null>(null);
  const [restoring, setRestoring] = useState(false);
  const [restoreNote, setRestoreNote] = useState("");
  const [photoStoreFailed, setPhotoStoreFailed] = useState(false);

  const [memo, setMemo] = useState<MemoText>(EMPTY_MEMO);
  const [photos, setPhotos] = useState<PickedPhoto[]>([]);
  const [decor, setDecor] = useState<Decor>(EMPTY_DECOR);
  const decorTouched = useRef(false); // 사용자가 꾸미기를 직접 고르거나 임시 저장을 불러왔으면 기본값으로 덮지 않는다
  const [submitting, setSubmitting] = useState(false);
  // 선택 영역(꾸미기·가게 정보)은 접어 둔다. 닫는 건 사용자만(휴대폰 한글 입력 중 접히지 않게, 2026-11-29)
  const [decorOpen, setDecorOpen] = useState(false);
  const [storeOpen, setStoreOpen] = useState(false);
  const [progress, setProgress] = useState<Progress | null>(null);
  const [error, setError] = useState("");
  const [errorIsNetwork, setErrorIsNetwork] = useState(false); // 연결 문제(다시 해 보면 될 수 있음)
  // 체험단 후기 글(체험단 화면의 [블로그 글 쓰기]로 들어옴): 위에 띠를 보이고 글 만들기 요청에 trial_id를 보낸다
  const [trialId, setTrialId] = useState<number | null>(null);
  const [trial, setTrial] = useState<Trial | null>(null);
  const [trialNote, setTrialNote] = useState("");
  const placeFilledFor = useRef<number | null>(null);
  const nextKey = useRef(1);
  const done = useRef(false); // 올리기에 성공하면 더 저장하지 않는다

  useLeaveGuard(submitting, "사진을 올리는 중이에요. 지금 나가면 올리기가 멈춰요. 적은 내용은 이 기기에 임시 저장돼 있어요.");

  // ───────── 임시 저장 ─────────

  const latest = useRef({ phase, memo, decor, photos, trialId });
  useEffect(() => {
    latest.current = { phase, memo, decor, photos, trialId };
  });

  /** 지금 입력을 바로 저장한다(입력 지연 저장, 화면 숨김, 로그인 풀림, 올리기 직전에 부른다). */
  const saveNow = useCallback(() => {
    const { phase, memo, decor, photos, trialId } = latest.current;
    if (phase !== "editing" || done.current) return;
    if (!hasContent(memo, decor, photos.length)) {
      void clearDraft();
      return;
    }
    writeDraft({
      v: 1,
      saved_at: Date.now(),
      memo,
      decor,
      photos: photos.map((photo) => ({ key: photo.key, note: photo.note, name: photo.file.name, blur_faces: photo.blurFaces })),
      trial_id: trialId,
    });
    void prunePhotos(photos.map((photo) => photo.key));
  }, []);

  // 처음 들어오면 남은 임시 저장이 있는지 본다
  useEffect(() => {
    setTrialId(trialIdFromUrl());
    const draft = readDraft();
    if (draft && hasContent({ ...EMPTY_MEMO, ...draft.memo }, restoredDecor(draft.decor), draft.photos.length)) {
      setOffer(draft);
      setPhase("offer");
    } else {
      void clearDraft(); // 지난번에 지우다 남은 사진이 있으면 정리
      setPhase("editing");
    }
  }, []);

  // 입력이 멈추면 잠시 뒤 저장
  useEffect(() => {
    if (phase !== "editing") return;
    const timer = window.setTimeout(saveNow, SAVE_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [phase, memo, decor, photos, saveNow]);

  // 화면을 떠나거나(휴대폰에서 다른 앱으로) 로그인이 풀리면 바로 저장
  useEffect(() => {
    const onHide = () => {
      if (document.visibilityState === "hidden") saveNow();
    };
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("pagehide", saveNow);
    window.addEventListener("blog-auto:logged-out", saveNow);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      window.removeEventListener("pagehide", saveNow);
      window.removeEventListener("blog-auto:logged-out", saveNow);
    };
  }, [saveNow]);

  // 꾸미기 기본값: 지난번에 고른 꾸미기(처음이면 담백하게). 고르기 전에만 채운다(2026-12-14, 이슈 #46)
  useEffect(() => {
    if (phase !== "editing") return;
    let stopped = false;
    api.getDecorDefault().then(
      ({ decor_style }) => {
        if (stopped || decorTouched.current || refIds(decor_style).length === 0) return;
        setDecor((current) => (current.decor_style === "plain" ? { ...current, decor_style } : current));
      },
      () => {}, // 못 불러오면 담백하게로 둔다
    );
    return () => {
      stopped = true;
    };
  }, [phase]);

  async function continueDraft() {
    if (!offer) return;
    decorTouched.current = true;
    setRestoring(true);
    const files = await loadPhotos(offer.photos.map((photo) => photo.key));
    const restored = offer.photos
      .filter((photo) => files.has(photo.key))
      .map((photo) => ({ key: photo.key, file: files.get(photo.key)!, note: photo.note ?? "", blurFaces: photo.blur_faces === true }));
    nextKey.current = Math.max(0, ...offer.photos.map((photo) => photo.key)) + 1;
    // 주소로 체험단을 고르지 않았으면 임시 저장에 남은 체험단 연결을 이어 간다
    if (offer.trial_id && !trialIdFromUrl()) setTrialId(offer.trial_id);
    setMemo({ ...EMPTY_MEMO, ...offer.memo });
    const decor = restoredDecor(offer.decor);
    setDecor(decor);
    if (otherStoreCount(decor) > 0) setStoreOpen(true);
    if (decor.decor_style !== "plain") setDecorOpen(true);
    setPhotos(restored);
    const missing = offer.photos.length - restored.length;
    setRestoreNote(missing > 0 ? `사진 ${missing}장은 불러오지 못했어요. 그 사진은 다시 골라 주세요.` : "");
    setOffer(null);
    setRestoring(false);
    setPhase("editing");
  }

  async function discardDraft() {
    setRestoring(true);
    await clearDraft();
    setOffer(null);
    setRestoring(false);
    setPhase("editing");
  }

  // ───────── 체험단 연결 ─────────

  useEffect(() => {
    if (trialId === null) {
      setTrial(null);
      return;
    }
    let stopped = false;
    trialApi.listTrials().then(
      (list) => {
        if (stopped) return;
        const found = list.find((t) => t.id === trialId) ?? null;
        setTrial(found);
        if (!found) {
          setTrialNote("연결할 체험단을 찾지 못했어요. 체험단 연결 없이 글을 써요.");
          setTrialId(null);
        }
      },
      () => {
        if (!stopped) setTrialNote("체험단 정보를 불러오지 못했어요. 글은 그대로 이 체험단과 연결돼요.");
      },
    );
    return () => {
      stopped = true;
    };
  }, [trialId]);

  // 입력 화면이 열리면 장소/주제 칸이 비어 있을 때만 체험단 이름으로 채운다(체험단마다 한 번)
  useEffect(() => {
    if (phase !== "editing" || !trial || placeFilledFor.current === trial.id) return;
    placeFilledFor.current = trial.id;
    setMemo((current) => (current.place.trim() ? current : { ...current, place: trialPlace(trial) }));
  }, [phase, trial]);

  function removeTrial() {
    setTrialId(null);
    setTrial(null);
    setTrialNote("");
    // 새로 고쳐도 다시 붙지 않게 주소에서도 뺀다
    if (trialIdFromUrl() !== null) window.history.replaceState(null, "", "/new");
  }

  // ───────── 입력 ─────────


  const tooMany = photos.length > MAX_PHOTOS;
  // 사진이 많은데 메모가 짧고 사진별 메모도 거의 없으면 부드럽게 안내만 한다(제출은 막지 않는다)
  const notedPhotos = photos.filter((photo) => photo.note.trim()).length;
  const memoTooShort =
    photos.length >= MANY_PHOTOS &&
    memo.impression.trim().length + memo.highlights.trim().length < SHORT_MEMO_CHARS &&
    notedPhotos < 2;

  /** 고른 사진을 목록 끝에 붙인다. 여러 번 나눠 골라도 된다. */
  function addFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = ""; // 같은 사진을 뺐다가 다시 고를 수 있게 비운다
    if (files.length === 0) return;
    const added = files.map((file) => ({ key: nextKey.current++, file, note: "", blurFaces: false }));
    setPhotos((current) => [...current, ...added]);
    void savePhotos(added).then((ok) => {
      if (!ok) setPhotoStoreFailed(true);
    });
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (photos.length === 0 || tooMany || submitting) return;
    saveNow(); // 실패하거나 화면이 꺼져도 이어서 쓸 수 있게 먼저 저장

    setSubmitting(true);
    setError("");
    try {
      // 큰 사진은 브라우저에서 줄여서 보낸다(못 여는 형식은 원본 그대로)
      const files = await shrinkPhotos(
        photos.map((photo) => photo.file),
        (count, total) => setProgress({ kind: "prep", done: count, total }),
      );
      const form = new FormData();
      Object.entries(memo).forEach(([field, value]) => form.append(field, value));
      // 사진과 사진별 메모는 목록 순서대로 같은 개수만큼 넣는다
      photos.forEach((photo, index) => {
        form.append("photos", files[index]);
        form.append("notes", photo.note.trim());
        form.append("blur_faces", photo.blurFaces ? "1" : "0");
      });
      Object.entries(decor).forEach(([field, value]) => form.append(field, String(value).trim()));
      if (trialId !== null) form.append("trial_id", String(trialId));

      setProgress({ kind: "upload", ratio: 0 });
      const post = await api.createPost(form, (ratio) => setProgress({ kind: "upload", ratio }));
      done.current = true;
      await clearDraft();
      router.push(`/posts/${post.id}`);
    } catch (e) {
      if (isRedirectingToLogin()) return; // 로그인 화면으로 넘어가는 중. 입력은 임시 저장돼 있다
      setError((e as Error).message || "알 수 없는 오류가 났어요.");
      setErrorIsNetwork(!(e instanceof ApiError) || e.status === 0 || e.status >= 500);
      setSubmitting(false);
      setProgress(null);
    }
  }

  const busyLabel =
    progress?.kind === "prep"
      ? `사진 준비 중 ${Math.min(progress.done + 1, progress.total)}/${progress.total}`
      : progress?.kind === "upload"
        ? progress.ratio < 1
          ? `올리는 중 ${Math.round(progress.ratio * 100)}%`
          : "초안 요청 중…"
        : "올리는 중…";
  const barRatio =
    progress?.kind === "prep" ? progress.done / Math.max(1, progress.total) : progress?.kind === "upload" ? progress.ratio : 0;

  return (
    <main>
      <div className="page-head">
        <h1>새 글</h1>
        <p className="page-lead">사진과 메모만 있으면 AI가 초안을 써요. 메모를 자세히 쓸수록 내 경험에 가까운 글이 나와요.</p>
      </div>

      {phase === "offer" && offer && (
        <div className="notice warn" role="status">
          <p>
            작성 중이던 내용이 있어요(사진 {offer.photos.length}장, {savedAtLabel(offer.saved_at)} 저장).
            {offer.memo?.place?.trim() ? ` 장소: ${offer.memo.place.trim()}` : ""}
          </p>
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={restoring} onClick={continueDraft}>
              {restoring ? "불러오는 중…" : "이어서 쓰기"}
            </button>
            <button
              type="button"
              className="btn grow"
              disabled={restoring}
              onClick={() => {
                if (window.confirm("작성 중이던 내용과 사진을 지울까요?")) void discardDraft();
              }}
            >
              버리기
            </button>
          </div>
        </div>
      )}

      {phase === "editing" && (
        <form onSubmit={submit}>
          {trialId !== null && (
            <div className="notice notice-row" role="status">
              <p>
                체험단: <strong>{trial ? trial.title || trial.url : `#${trialId}`}</strong>
                <br />
                <span className="small muted">이 글을 만들면 체험단 카드에 연결돼요. 네이버에 올리면 체험단이 &apos;후기 씀&apos;으로 바뀌어요.</span>
              </p>
              <button type="button" className="notice-close" disabled={submitting} onClick={removeTrial}>
                빼기
              </button>
            </div>
          )}
          {trialNote && (
            <div className="notice warn notice-row" role="status">
              <p>{trialNote}</p>
              <button type="button" className="notice-close" onClick={() => setTrialNote("")}>
                닫기
              </button>
            </div>
          )}
          {restoreNote && (
            <div className="notice warn notice-row" role="status">
              <p>{restoreNote}</p>
              <button type="button" className="notice-close" onClick={() => setRestoreNote("")}>
                닫기
              </button>
            </div>
          )}

          <section className="card" aria-labelledby="photos-heading">
            <div className="card-head">
              <h2 id="photos-heading">사진</h2>
              <span className="muted small">
                {photos.length}/{MAX_PHOTOS}장
              </span>
            </div>
            <p className="card-sub">목록 순서대로 글에 들어가요. 사진 옆 메모는 그 사진 부분의 글 내용이 돼요. 사람 얼굴이 나온 사진은 &quot;얼굴 가리기&quot;를 켜면 얼굴만 살짝 모자이크해요.</p>
            <label htmlFor="photos" className="sr-only">
              사진 고르기
            </label>
            <input
              id="photos"
              type="file"
              accept="image/*,.heic,.heif"
              multiple
              disabled={submitting}
              onChange={addFiles}
            />
            {photos.length > 0 && (
              <p className="muted small" style={{ margin: "8px 0 0" }}>
                더 고르면 뒤에 붙어요. 위치 정보는 저장할 때 지워져요.
              </p>
            )}
            {tooMany && (
              <p className="notice error">
                사진은 {MAX_PHOTOS}장까지 올릴 수 있어요. 지금 {photos.length}장이니 {photos.length - MAX_PHOTOS}장을 빼 주세요.
              </p>
            )}
            {photos.length > 0 && <PhotoPicker photos={photos} onChange={setPhotos} disabled={submitting} />}
          </section>

          <section className="card" aria-labelledby="memo-heading">
            <h2 id="memo-heading">메모</h2>
            <p className="card-sub">짧아도 괜찮아요. 내가 직접 느낀 것을 적으면 AI가 지어내지 않아요.</p>

            <MemoFields value={memo} onChange={setMemo} disabled={submitting} />

            {memoTooShort && (
              <p className="notice" role="status">
                메모가 짧으면 글도 짧게 나와요. 사진별 메모를 몇 개 적으면 더 자연스러워요.
              </p>
            )}
          </section>

          <section className="card" aria-labelledby="store-name-heading">
            <h2 id="store-name-heading">가게 이름</h2>
            <p className="card-sub">선택이에요. 비워 두면 메모의 장소로 가게를 찾아요. 정확히 고르고 싶으면 적어 주세요. 초안을 만들 때 AI가 주소·영업시간·주차 등을 찾아 빈 칸에만 채워요(직접 적은 칸은 그대로).</p>
            <label htmlFor="new-store_name" className="sr-only">
              가게 이름
            </label>
            <input
              id="new-store_name"
              type="text"
              maxLength={200}
              value={decor.store_name}
              onChange={(e) => setDecor((current) => ({ ...current, store_name: e.target.value }))}
              disabled={submitting}
              placeholder="예: 수원 행궁동 ○○카페"
            />
          </section>

          <section className="card" aria-labelledby="options-heading">
            <h2 id="options-heading">더 정하기</h2>
            <p className="card-sub">안 정해도 초안을 만들 수 있어요. 꾸미기는 지난번에 고른 것으로 시작하고, 가게 정보는 초안이 나온 뒤 글 화면에서 고쳐도 돼요.</p>
            <details className="fold" open={decorOpen} onToggle={(e) => setDecorOpen(e.currentTarget.open)}>
              <summary>
                꾸미기
                <span className="hint">
                  {refIds(decor.decor_style).length ? `참고 블로그 ${refIds(decor.decor_style).length}개 · 지난번처럼` : "선택 · 안 고르면 담백하게"}
                </span>
              </summary>
              <div style={{ padding: "4px 0 12px" }}>
                <DecorFields
                  value={decor}
                  onChange={(style) => {
                    decorTouched.current = true;
                    setDecor((current) => ({ ...current, decor_style: style }));
                  }}
                  disabled={submitting}
                />
              </div>
            </details>
            <details className="fold" open={storeOpen} onToggle={(e) => setStoreOpen(e.currentTarget.open)}>
              <summary>
                가게 정보 직접 적기
                <span className="hint">{otherStoreCount(decor) ? `${otherStoreCount(decor)}칸 적음` : "선택 · 비워 두면 AI가 찾아요"}</span>
              </summary>
              <div style={{ padding: "4px 0 12px" }}>
                <StoreInputs
                  value={decor}
                  onChange={(store) => setDecor((current) => ({ ...current, ...store }))}
                  disabled={submitting}
                  hideName
                  onMenus={(lines) => setMemo((current) => ({ ...current, highlights: current.highlights.trim() ? `${current.highlights.trim()}\n${lines}` : lines }))}
                />
              </div>
            </details>
          </section>

          {error && (
            <div className="notice error" role="alert">
              <p>올리지 못했어요. {error}</p>
              <p className="small" style={{ marginTop: 6 }}>
                적은 내용과 사진은 그대로 있어요.
                {errorIsNetwork ? " 인터넷 연결을 확인하고 다시 올려 주세요." : " 내용을 고친 뒤 다시 올려 주세요."}
              </p>
            </div>
          )}

          {submitting ? (
            <div className="upload-progress" role="status" aria-live="polite">
              <div className="progress-bar" aria-hidden="true">
                <span style={{ width: `${Math.round(barRatio * 100)}%` }} />
              </div>
              <p className="muted small">
                {busyLabel}. 다 올라갈 때까지 화면을 켜 두세요.
              </p>
            </div>
          ) : (
            <p className="muted small" style={{ margin: "12px 0" }}>
              {photoStoreFailed
                ? "이 기기에 사진을 임시 저장하지 못했어요. 글자만 임시 저장돼요."
                : "적은 내용과 사진은 이 기기에 임시 저장돼요(7일). 올리다 실패해도 이어서 쓸 수 있어요."}
            </p>
          )}

          {/* 주 버튼은 하나(docs/ui-rules.md: 만들기는 아래 고정 바가 아니라 그 일을 하는 자리에) */}
          <div className="actions" style={{ marginTop: 0 }}>
            <button type="submit" className="btn primary grow" disabled={photos.length === 0 || tooMany || submitting}>
              {submitting ? busyLabel : photos.length === 0 ? "사진을 먼저 골라 주세요" : error ? "다시 초안 만들기" : "초안 만들기"}
            </button>
          </div>
        </form>
      )}
    </main>
  );
}
