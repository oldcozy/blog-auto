"use client";

import Link from "next/link";

import { InstaBrandSettings } from "@/components/InstaBrandSettings";

// 카드뉴스 설정(2026-11-17, 예전 '내 문체' 화면에서 분리). 카드 기본 스타일 같은 카드뉴스 공통 설정이 늘면 여기에 섹션으로 더한다.
export default function CollectionSettingsPage() {
  return (
    <main>
      <Link href="/collections" className="back">
        카드뉴스
      </Link>
      <div className="page-head" style={{ paddingTop: 4 }}>
        <h1>카드뉴스 설정</h1>
        <p className="page-lead">모든 카드뉴스에 같이 쓰는 인스타 계정 이름, 강조색, 기본 스타일, 회차 번호, 고정 해시태그를 정해요.</p>
      </div>

      <InstaBrandSettings />
    </main>
  );
}
