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
  // 하루 한 번 자동 가져오기. undefined면 예전 서버(설정 칸을 보이지 않고 보내지도 않는다)
  const [autoSync, setAutoSync] = useState<boolean | undefined>(undefined);
  const [dailyHour, setDailyHour] = useState(10); // 자동 가져오기 시각(서버 값, 예전 서버면 기본 10시)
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
        setAutoSync(s.auto_sync);
        if (s.daily_sync_hour) setDailyHour(s.daily_sync_hour);
        setLoaded(true);
      })
      .catch((e) => setMessage({ text: (e as Error).message, error: true }));
  }, []);

  async function save(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setMessage(null);
    try {
      await reviewApi.saveSettings({
        height_cm: toNumber(height),
        weight_kg: toNumber(weight),
        usual_size: usualSize.trim(),
        ...(autoSync === undefined ? {} : { auto_sync: autoSync }),
      });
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
        <p className="page-lead">쿠팡 가져오기와 무신사 후기에 쓰는 내 설정이에요. 다른 사람에게는 보이지 않아요.</p>
      </div>

      <form className="card" onSubmit={save}>
        {autoSync !== undefined && (
          <>
            <h2>쿠팡 가져오기</h2>
            <label className="check-row">
              <input type="checkbox" checked={autoSync} disabled={!loaded || saving} onChange={(e) => setAutoSync(e.target.checked)} />
              쿠팡 리뷰 상품 하루 한 번 자동 가져오기
              <span className="hint">
                오전 {dailyHour}시 이후, PC 연결기가 켜져 있을 때 리뷰 쓸 수 있는 상품을 읽어 와요. [쿠팡에서 가져오기]를 한 번 해 본 뒤부터 돌아요.
              </span>
            </label>
          </>
        )}
        <h2 style={autoSync !== undefined ? { marginTop: 24 } : undefined}>체형 정보</h2>
        <p className="muted small" style={{ marginTop: 0 }}>무신사 후기의 사이즈 문항과 첨삭에 써요. 적은 것만 써요.</p>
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
