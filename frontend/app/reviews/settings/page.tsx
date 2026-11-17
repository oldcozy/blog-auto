"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";

import { reviewApi, type ReviewSettings } from "@/lib/api";

const toNumber = (text: string) => (text.trim() ? Number(text) : null);

/** 후기 설정: 무신사 후기 사이즈 문항·첨삭에 쓰는 내 체형 정보(선택, 계정별). */
export default function ReviewSettingsPage() {
  const [height, setHeight] = useState("");
  const [weight, setWeight] = useState("");
  const [usualSize, setUsualSize] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);

  useEffect(() => {
    reviewApi
      .settings()
      .then((s: ReviewSettings) => {
        setHeight(s.height_cm ? String(s.height_cm) : "");
        setWeight(s.weight_kg ? String(s.weight_kg) : "");
        setUsualSize(s.usual_size);
        setLoaded(true);
      })
      .catch((e) => setMessage({ text: (e as Error).message, error: true }));
  }, []);

  async function save(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setMessage(null);
    try {
      await reviewApi.saveSettings({ height_cm: toNumber(height), weight_kg: toNumber(weight), usual_size: usualSize.trim() });
      setMessage({ text: "저장했어요.", error: false });
    } catch (err) {
      setMessage({ text: (err as Error).message, error: true });
    } finally {
      setSaving(false);
    }
  }

  return (
    <main>
      <Link href="/reviews" className="back">
        후기
      </Link>
      <div className="page-head" style={{ paddingTop: 4 }}>
        <h1>후기 설정</h1>
        <p className="page-lead">무신사 후기의 사이즈 문항과 첨삭에 쓰는 내 체형 정보예요. 적은 것만 쓰고, 다른 사람에게는 보이지 않아요.</p>
      </div>

      <form className="card" onSubmit={save}>
        <h2>체형 정보</h2>
        <label htmlFor="height" style={{ marginTop: 0 }}>
          키(cm)
        </label>
        <input id="height" type="number" inputMode="numeric" min={100} max={230} value={height} disabled={!loaded || saving} onChange={(e) => setHeight(e.target.value)} />
        <label htmlFor="weight">몸무게(kg)</label>
        <input id="weight" type="number" inputMode="numeric" min={25} max={200} value={weight} disabled={!loaded || saving} onChange={(e) => setWeight(e.target.value)} />
        <label htmlFor="usual_size">
          평소 사이즈
          <span className="hint">예: 상의 M, 하의 30, 신발 270</span>
        </label>
        <input id="usual_size" type="text" maxLength={200} value={usualSize} disabled={!loaded || saving} onChange={(e) => setUsualSize(e.target.value)} />
        {message && <p className={`notice ${message.error ? "error" : "ok"}`}>{message.text}</p>}
        <div className="actions" style={{ marginTop: 16 }}>
          <button type="submit" className="btn primary" disabled={!loaded || saving}>
            {saving ? "저장하는 중…" : "저장"}
          </button>
        </div>
      </form>
    </main>
  );
}
