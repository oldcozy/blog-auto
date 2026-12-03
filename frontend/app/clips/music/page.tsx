"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { clipApi, type ClipMusicList } from "@/lib/api";

import css from "../clips.module.css";

const sizeLabel = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(1)}MB`;

/** 클립 음악: 내 계정의 배경 음악 목록(올리기·듣기·지우기). 다른 사람 음악은 보이지 않는다. */
export default function ClipMusicPage() {
  const [data, setData] = useState<ClipMusicList | null>(null);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [title, setTitle] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [removing, setRemoving] = useState<number | null>(null);
  const input = useRef<HTMLInputElement>(null);

  async function load() {
    try {
      setData(await clipApi.music.list());
      setLoadError("");
    } catch (e) {
      setLoadError((e as Error).message);
    }
  }

  useEffect(() => {
    load();
  }, []);

  async function send() {
    if (!file) return;
    if (data && file.size > data.max_mb * 1024 * 1024) {
      setError(`음악 파일은 ${data.max_mb}MB까지 올릴 수 있어요.`);
      return;
    }
    setError("");
    setProgress(0);
    try {
      await clipApi.music.upload(file, title.trim(), setProgress);
      setTitle("");
      setFile(null);
      if (input.current) input.current.value = "";
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setProgress(null);
    }
  }

  async function remove(id: number) {
    setRemoving(id);
    setError("");
    try {
      await clipApi.music.remove(id);
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRemoving(null);
    }
  }

  const full = Boolean(data && data.items.length >= data.max_files);
  const uploading = progress !== null;

  return (
    <main>
      <Link href="/clips" className="back">
        클립
      </Link>
      <div className="page-head" style={{ paddingTop: 4 }}>
        <h1>클립 음악</h1>
        <p className="page-lead">
          클립에 넣을 배경 음악이에요. 내가 쓸 권리가 있는 음악만 올려 주세요(앱에는 음악이 들어 있지 않아요). 인스타·유튜브·네이버 앱에서 올릴 때
          앱 안의 음악을 고르는 방법도 있어요.
        </p>
      </div>

      {loadError && <p className="notice error">{loadError}</p>}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      <section className="card" aria-labelledby="upload-heading">
        <h2 id="upload-heading">음악 올리기</h2>
        <p className="card-sub">
          mp3, m4a, wav · 파일 하나 {data?.max_mb ?? 15}MB까지 · {data?.max_files ?? 20}개까지
          {data ? ` (지금 ${data.items.length}개)` : ""}
        </p>
        <label htmlFor="music-file" style={{ marginTop: 0 }}>
          파일
        </label>
        <input
          id="music-file"
          ref={input}
          type="file"
          accept=".mp3,.m4a,.wav,audio/mpeg,audio/mp4,audio/wav"
          disabled={uploading || full}
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
        <label htmlFor="music-title">
          이름 <span className="hint">비우면 파일 이름을 써요.</span>
        </label>
        <input
          id="music-title"
          type="text"
          maxLength={200}
          value={title}
          disabled={uploading || full}
          placeholder="예: 잔잔한 피아노"
          onChange={(e) => setTitle(e.target.value)}
        />
        <div className="actions">
          <button type="button" className="btn primary grow" disabled={!file || uploading || full} onClick={send}>
            {uploading ? `올리는 중… ${Math.round((progress ?? 0) * 100)}%` : full ? "더 올릴 수 없어요" : "올리기"}
          </button>
        </div>
      </section>

      <section className="card" aria-labelledby="list-heading">
        <h2 id="list-heading">내 음악</h2>
        {data === null && !loadError && <p className="muted">불러오는 중…</p>}
        {data?.items.length === 0 && <p className="card-sub">아직 올린 음악이 없어요.</p>}
        {data?.items.map((track) => (
          <div key={track.id} className={css.musicRow}>
            <strong>{track.title}</strong>
            <span className="muted small">
              {track.original_name} · {sizeLabel(track.size_bytes)}
            </span>
            <audio src={track.url} controls preload="none" />
            <div className="actions">
              <button type="button" className="btn small danger" disabled={removing === track.id} onClick={() => remove(track.id)}>
                {removing === track.id ? "지우는 중…" : "지우기"}
              </button>
            </div>
          </div>
        ))}
        {data && data.items.length > 0 && <p className="hint">지운 음악을 고른 클립은 &apos;음악 없음&apos;이 돼요. 이미 만든 영상은 그대로예요.</p>}
      </section>
    </main>
  );
}
