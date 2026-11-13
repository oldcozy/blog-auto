"use client";

import { useEffect, useState, type FormEvent } from "react";

import { ReferenceManager } from "@/components/ReferenceManager";
import { api, type StyleSample } from "@/lib/api";

const MAX_SAMPLES = 5;
const MIN_CHARS = 100;
// 한 편에서 실제로 AI에게 전달되는 글자 수 (backend/app/ai/base.py 의 STYLE_SAMPLE_MAX_CHARS)
const USED_CHARS = 2000;

export default function StylePage() {
  const [samples, setSamples] = useState<StyleSample[] | null>(null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .listStyleSamples()
      .then(setSamples)
      .catch((e: Error) => setError(e.message));
  }, []);

  const length = body.trim().length;
  const full = (samples?.length ?? 0) >= MAX_SAMPLES;

  async function add(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const created = await api.createStyleSample({ title, body });
      setSamples((current) => [...(current ?? []), created]);
      setTitle("");
      setBody("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: number) {
    setBusy(true);
    setError("");
    try {
      await api.deleteStyleSample(id);
      setSamples((current) => (current ?? []).filter((sample) => sample.id !== id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <h1>내 문체</h1>
      <p className="muted">
        직접 쓴 블로그 글을 두세 편 넣어 두면 AI가 그 말투를 따라 초안을 씁니다. 내용은 가져오지 않고 말투만 참고합니다. 저장한
        뒤에 만드는 초안부터 반영됩니다.
      </p>
      {error && <p className="notice error">{error}</p>}
      {!error && samples === null && <p className="muted">불러오는 중…</p>}

      {samples?.map((sample) => (
        <div key={sample.id} className="card">
          <strong>{sample.title || `샘플 #${sample.id}`}</strong>{" "}
          <span className="muted">{sample.body.length.toLocaleString("ko-KR")}자</span>
          <p className="sample-body">{sample.body.slice(0, 300)}</p>
          <div className="actions">
            <button className="btn danger" disabled={busy} onClick={() => remove(sample.id)}>
              삭제
            </button>
          </div>
        </div>
      ))}

      {samples !== null &&
        (full ? (
          <p className="notice">샘플은 {MAX_SAMPLES}편까지 저장할 수 있습니다. 새로 넣으려면 하나를 지우세요.</p>
        ) : (
          <form onSubmit={add} className="card">
            <h2 style={{ marginTop: 0 }}>샘플 추가</h2>
            <label htmlFor="sample-title">
              이름 <span className="hint">(구분용, 비워도 됩니다)</span>
            </label>
            <input id="sample-title" type="text" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
            <label htmlFor="sample-body">
              글 본문 <span className="hint">(블로그 글을 그대로 붙여넣으세요)</span>
            </label>
            <textarea id="sample-body" rows={10} maxLength={20000} value={body} onChange={(e) => setBody(e.target.value)} />
            <p className="muted">
              {length.toLocaleString("ko-KR")}자
              {length > USED_CHARS && ` · 앞의 ${USED_CHARS.toLocaleString("ko-KR")}자까지만 참고합니다`}
              {length > 0 && length < MIN_CHARS && ` · ${MIN_CHARS}자 이상 넣어 주세요`}
            </p>
            <div className="actions">
              <button type="submit" className="btn primary grow" disabled={busy || length < MIN_CHARS}>
                저장
              </button>
            </div>
          </form>
        ))}

      <ReferenceManager />
    </main>
  );
}
