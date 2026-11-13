"use client";

import { useRouter } from "next/navigation";
import { useRef, useState, type ChangeEvent, type FormEvent } from "react";

import { DecorFields } from "@/components/DecorFields";
import { PhotoPicker, type PickedPhoto } from "@/components/PhotoPicker";
import { api, EMPTY_DECOR, type Decor } from "@/lib/api";

const MAX_PHOTOS = 20;

export default function NewPost() {
  const router = useRouter();
  const [photos, setPhotos] = useState<PickedPhoto[]>([]);
  const [decor, setDecor] = useState<Decor>(EMPTY_DECOR);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const nextKey = useRef(1);

  const tooMany = photos.length > MAX_PHOTOS;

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
      <h1>새 글</h1>
      <form onSubmit={submit} className="card">
        <label htmlFor="photos" style={{ marginTop: 0 }}>
          사진 <span className="hint">(최대 {MAX_PHOTOS}장, 목록 순서대로 글에 들어갑니다)</span>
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
          <p className="muted" style={{ margin: "8px 0 0" }}>
            {photos.length}장 · 더 고르면 뒤에 붙습니다. ↑↓로 순서를 바꾸고, 사진마다 한 줄 메모를 남길 수 있습니다.
          </p>
        )}
        {tooMany && (
          <p className="notice error">
            사진은 {MAX_PHOTOS}장까지 올릴 수 있습니다. 지금 {photos.length}장이니 {photos.length - MAX_PHOTOS}장을 빼 주세요.
          </p>
        )}
        {photos.length > 0 && <PhotoPicker photos={photos} onChange={setPhotos} disabled={submitting} />}

        <label htmlFor="place">
          장소 / 주제 <span className="hint">(예: 양평 한옥 카페)</span>
        </label>
        <input id="place" name="place" type="text" maxLength={200} />

        <label htmlFor="impression">
          한 줄 감상 <span className="hint">(무엇이 좋았는지, 누구와 갔는지)</span>
        </label>
        <textarea id="impression" name="impression" rows={2} />

        <label htmlFor="highlights">
          강조할 점 <span className="hint">(꼭 들어가야 할 내용)</span>
        </label>
        <textarea id="highlights" name="highlights" rows={2} />

        <label htmlFor="direction">
          글 방향 <span className="hint">(예: 분위기 위주로 짧게)</span>
        </label>
        <input id="direction" name="direction" type="text" />

        <DecorFields value={decor} onChange={setDecor} disabled={submitting} />

        <p className="muted" style={{ marginTop: 16 }}>
          사진의 위치 정보는 저장할 때 지워집니다. 메모를 자세히 쓸수록 글이 내 경험에 가까워집니다.
        </p>
        {error && <p className="notice error">{error}</p>}
        <div className="actions">
          <button type="submit" className="btn primary grow" disabled={photos.length === 0 || tooMany || submitting}>
            {submitting ? "올리는 중…" : "올리고 초안 만들기"}
          </button>
        </div>
      </form>
    </main>
  );
}
