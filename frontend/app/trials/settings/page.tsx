"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { TrialDelayForm, TrialSettingsForm } from "@/components/TrialTools";
import { isNotFound, trialApi, type TrialSettings } from "@/lib/api";

// 체험단 설정(2026-11-17, 예전 '에이전트가 신청' 카드의 '신청 설정'을 옮김). 블로그·카드뉴스 설정과 같은 모양.
export default function TrialSettingsPage() {
  const [settings, setSettings] = useState<TrialSettings | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    trialApi.getTrialSettings().then(setSettings, (e) =>
      setError(isNotFound(e) ? "서버가 아직 체험단 설정을 지원하지 않아요." : (e as Error).message),
    );
  }, []);

  return (
    <main>
      <Link href="/trials" className="back">
        체험단
      </Link>
      <div className="page-head" style={{ paddingTop: 4 }}>
        <h1>체험단 설정</h1>
        <p className="page-lead">AI가 고를 때와 Aside가 신청할 때 쓰는 기준이에요. 내 계정에만 적용돼요.</p>
      </div>

      <section className="card" aria-labelledby="trial-settings-title">
        <h2 id="trial-settings-title">고르기·신청</h2>
        {settings ? (
          <TrialSettingsForm settings={settings} onSaved={setSettings} />
        ) : error ? (
          <p className="notice error">{error}</p>
        ) : (
          <p className="muted" role="status">
            설정을 불러오는 중…
          </p>
        )}
      </section>

      <section className="card" aria-labelledby="trial-delay-title">
        <h2 id="trial-delay-title">상품 사이 대기 시간</h2>
        <TrialDelayForm />
      </section>
    </main>
  );
}
