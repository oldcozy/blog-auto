"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { DecorFields } from "@/components/DecorFields";
import { PhotoPicker, type PickedPhoto } from "@/components/PhotoPicker";
import { api, EMPTY_DECOR, type Decor } from "@/lib/api";
import { MANY_PHOTOS, MEMO_HINTS, SHORT_MEMO_CHARS } from "@/lib/memo";

const MAX_PHOTOS = 20;

export default function NewPost() {
  const router = useRouter();
  const [photos, setPhotos] = useState<PickedPhoto[]>([]);
  const [decor, setDecor] = useState<Decor>(EMPTY_DECOR);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const nextKey = useRef(1);
  // 짧은 메모 안내용 글자 수(감상 + 강조할 점)
  const [memoChars, setMemoChars] = useState({ impression: 0, highlights: 0 });
  const countMemo = (field: "impression" | "highlights") => (e: ChangeEvent<HTMLTextAreaElement>) =>
    setMemoChars((current) => ({ ...current, [field]: e.target.value.trim().length }));

  const tooMany = photos.length > MAX_PHOTOS;
  // 사진이 많은데 메모가 짧고 사진별 메모도 거의 없으면 부드럽게 안내만 한다(제출은 막지 않는다)
  const notedPhotos = photos.filter((photo) => photo.note.trim()).length;
  const memoTooShort =
    photos.length >= MANY_PHOTOS && memoChars.impression + memoChars.highlights < SHORT_MEMO_CHARS && notedPhotos < 2;

  /** 고른 사진을 목록 끝에 붙인다. 여러 번 나눠 골라도 된다. */
  function addFiles(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = ""; // 같은 사진을 뺐다가 다시 고를 수 있게 비운다
    if (files.length === 0) return;
    const added = files.map((file) => ({ key: nextKey.current++, file, note: "" }));
    setPhotos((current) => [...current, ...added]);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (photos.length === 0 || tooMany) return;
    // 장소 등 메모 칸은 폼에서, 사진과 사진별 메모는 목록 순서대로 같은 개수만큼 넣는다
    const form = new FormData(event.currentTarget);
    photos.forEach((photo) => {
      form.append("photos", photo.file);
      form.append("notes", photo.note.trim());
    });
    Object.entries(decor).forEach(([field, value]) => form.append(field, String(value).trim()));

    setSubmitting(true);
    setError("");
    try {
      const post = await api.createPost(form);
      router.push(`/posts/${post.id}`);
    } catch (e) {
      setError((e as Error).message);
      setSubmitting(false);
    }
  }

  return (
    <main>
      <div className="page-head">
        <h1>새 글</h1>
        <p className="page-lead">사진과 메모를 올리면 AI가 초안을 써요. 메모를 자세히 쓸수록 내 경험에 가까운 글이 나와요.</p>
      </div>
      <form onSubmit={submit}>
        <section className="card" aria-labelledby="photos-heading">
          <div className="card-head">
            <h2 id="photos-heading">사진</h2>
            <span className="muted small">
              {photos.length}/{MAX_PHOTOS}장
            </span>
          </div>
          <p className="card-sub">목록 순서대로 글에 들어가요. 사진 옆 메모는 그 사진 부분의 글 내용이 돼요.</p>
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

          <label htmlFor="place" style={{ marginTop: 0 }}>
            장소 / 주제
            <span className="hint">어디인지 한 줄로. 예: 양평 한옥 카페</span>
          </label>
          <input id="place" name="place" type="text" maxLength={200} />

          <label htmlFor="impression">
            한 줄 감상
            <span className="hint">{MEMO_HINTS.impression.hint}</span>
          </label>
          <textarea
            id="impression"
            name="impression"
            rows={2}
            placeholder={MEMO_HINTS.impression.placeholder}
            onChange={countMemo("impression")}
          />

          <label htmlFor="highlights">
            강조할 점
            <span className="hint">{MEMO_HINTS.highlights.hint}</span>
          </label>
          <textarea
            id="highlights"
            name="highlights"
            rows={3}
            placeholder={MEMO_HINTS.highlights.placeholder}
            onChange={countMemo("highlights")}
          />

          <label htmlFor="direction">
            글 방향
            <span className="hint">길이나 분위기 요청. 예: 분위기 위주로 짧게</span>
          </label>
          <input id="direction" name="direction" type="text" />

          {memoTooShort && (
            <p className="notice" role="status">
              메모가 짧으면 글도 짧게 나와요. 사진별 메모를 몇 개 적으면 더 자연스러워요.
            </p>
          )}
        </section>

        <section className="card" aria-labelledby="decor-heading">
          <h2 id="decor-heading">꾸미기</h2>
          <p className="card-sub">글 모양과, 정보 블록에 들어갈 가게 정보예요. 적은 것만 들어가요.</p>
          <DecorFields value={decor} onChange={setDecor} disabled={submitting} />
        </section>

        {error && <p className="notice error">{error}</p>}
        <div className="dock">
          <button type="submit" className="btn primary" disabled={photos.length === 0 || tooMany || submitting}>
            {submitting ? "올리는 중…" : photos.length === 0 ? "사진을 먼저 골라 주세요" : "올리고 초안 만들기"}
          </button>
        </div>
      </form>
    </main>
  );
}
