"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState, type FormEvent } from "react";

import { api } from "@/lib/api";

const MAX_PHOTOS = 20;

export default function NewPost() {
  const router = useRouter();
  const [files, setFiles] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  // 고른 사진의 미리보기 주소. 화면을 떠나거나 사진을 바꾸면 해제한다.
  const previews = useMemo(() => files.map((file) => URL.createObjectURL(file)), [files]);
  useEffect(() => () => previews.forEach((url) => URL.revokeObjectURL(url)), [previews]);

  const tooMany = files.length > MAX_PHOTOS;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (files.length === 0 || tooMany) return;
    const form = new FormData(event.currentTarget);
    form.delete("photos");
    files.forEach((file) => form.append("photos", file));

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
          사진 <span className="hint">(최대 {MAX_PHOTOS}장, 고른 순서대로 글에 들어갑니다)</span>
        </label>
        <input
          id="photos"
          name="photos"
          type="file"
          accept="image/*,.heic,.heif"
          multiple
          onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
        />
        {tooMany && <p className="notice error">사진은 {MAX_PHOTOS}장까지 올릴 수 있습니다. 지금 {files.length}장을 골랐습니다.</p>}
        {files.length > 0 && (
          <div className="thumbs">
            {previews.map((url, index) => (
              <div key={url} className="thumb">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={url} alt={files[index].name} />
                <span className="order">{index + 1}</span>
              </div>
            ))}
          </div>
        )}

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

        <p className="muted" style={{ marginTop: 16 }}>
          사진의 위치 정보는 저장할 때 지워집니다. 메모를 자세히 쓸수록 글이 내 경험에 가까워집니다.
        </p>
        {error && <p className="notice error">{error}</p>}
        <div className="actions">
          <button type="submit" className="btn primary grow" disabled={files.length === 0 || tooMany || submitting}>
            {submitting ? "올리는 중…" : "올리고 초안 만들기"}
          </button>
        </div>
      </form>
    </main>
  );
}
