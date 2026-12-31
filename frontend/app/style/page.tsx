"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";

import { CodexLoginPanel } from "@/components/CodexLoginPanel";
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
  const [confirming, setConfirming] = useState<number | null>(null);

  useEffect(() => {
    api
      .listStyleSamples()
      .then(setSamples)
      .catch((e: Error) => setError(e.message));
  }, []);

  const length = body.trim().length;
  const count = samples?.length ?? 0;
  const full = count >= MAX_SAMPLES;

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
      setConfirming(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <Link href="/blog" className="back">
        블로그
      </Link>
      <div className="page-head">
        <h1>블로그 설정</h1>
        <p className="page-lead">AI가 블로그 초안을 쓸 때 따를 내 말투(말투 샘플)와 따라 하고 싶은 블로그의 꾸밈(참고 블로그)을 정해 두는 곳이에요.</p>
      </div>

      <section className="card" aria-labelledby="samples-heading">
        <div className="card-head">
          <h2 id="samples-heading">말투 샘플</h2>
          <span className="muted small">
            {count}/{MAX_SAMPLES}편
          </span>
        </div>
        <p className="card-sub">
          직접 쓴 블로그 글을 두세 편 넣어 두면 AI가 그 말투를 따라 써요. 내용은 가져오지 않고 말투만 참고해요. 저장한 뒤에 만드는
          초안부터 반영돼요. 네이버에 올린 내 글은 글 화면에서 [이 글을 말투 샘플로]를 눌러 넣을 수도 있어요.
        </p>
        {error && <p className="notice error">{error}</p>}
        {!error && samples === null && <p className="muted">불러오는 중…</p>}

        {samples && samples.length > 0 && (
          <ul className="item-list">
            {samples.map((sample) => (
              <li key={sample.id}>
                <div className="item-head">
                  <strong>{sample.title || `샘플 #${sample.id}`}</strong>
                  <span className="muted small" style={{ flex: "none" }}>
                    {sample.body.length.toLocaleString("ko-KR")}자
                  </span>
                </div>
                <p className="sample-body">{sample.body.slice(0, 300)}</p>
                {confirming === sample.id ? (
                  <div className="confirm" role="alert">
                    <p>이 샘플을 뺄까요? 다음 초안부터 이 글의 말투는 참고하지 않아요.</p>
                    <div className="actions">
                      <button className="btn danger solid grow" disabled={busy} onClick={() => remove(sample.id)}>
                        빼기
                      </button>
                      <button className="btn grow" disabled={busy} onClick={() => setConfirming(null)}>
                        그만두기
                      </button>
                    </div>
                  </div>
                ) : (
                  <button type="button" className="link-btn danger" disabled={busy} onClick={() => setConfirming(sample.id)}>
                    빼기
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}

        {samples !== null &&
          (full ? (
            <p className="notice">샘플은 {MAX_SAMPLES}편까지 저장할 수 있어요. 새로 넣으려면 하나를 빼세요.</p>
          ) : (
            <form onSubmit={add}>
              <hr className="divide" />
              <h3>샘플 추가</h3>
              <label htmlFor="sample-title">
                이름
                <span className="hint">구분용이에요. 비워도 돼요</span>
              </label>
              <input id="sample-title" type="text" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />
              <label htmlFor="sample-body">
                글 본문
                <span className="hint">내가 쓴 블로그 글을 그대로 붙여넣으세요. 평소 말투가 잘 드러난 글일수록 좋아요</span>
              </label>
              <textarea id="sample-body" rows={10} maxLength={20000} value={body} onChange={(e) => setBody(e.target.value)} />
              <p className="muted small" style={{ margin: "6px 0 0" }}>
                {length.toLocaleString("ko-KR")}자
                {length > USED_CHARS && ` · 앞의 ${USED_CHARS.toLocaleString("ko-KR")}자까지만 참고해요`}
                {length > 0 && length < MIN_CHARS && ` · ${MIN_CHARS}자 이상 넣어 주세요`}
              </p>
              <div className="actions">
                <button type="submit" className="btn primary grow" disabled={busy || length < MIN_CHARS}>
                  샘플 저장
                </button>
              </div>
            </form>
          ))}
      </section>

      <ReferenceManager />
      <CodexLoginPanel mode="settings" />
    </main>
  );
}
