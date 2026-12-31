"use client";

import Link from "next/link";

import { buttonClass } from "@/components/ui/Button";
import { dayLabel, instagramProblems, instagramTagCount, type Upload } from "@/lib/api/social";

import type { StepProps } from "./common";
import { UploadCard, type UploadPlace } from "./UploadCard";

/** 끝나는 날이 이만큼 남으면 미리 알린다(계정 관리의 인스타 연결 카드와 같다) */
const SOON_MS = 7 * 24 * 60 * 60 * 1000;
/** 인스타가 권하는 해시태그 수(막지는 않는다) */
const TAGS_ADVICE = 5;

const RESULTS: Record<string, string> = {
  no_caption: "올라갔지만 설명이 빠졌어요. 인스타 앱에서 설명을 넣어 주세요.",
  no_ai_label: "올라갔지만 AI 표시가 붙지 않았어요. 인스타 앱에서 켜 주세요.",
  no_both: "올라갔지만 설명과 AI 표시가 빠졌어요. 인스타 앱에서 설명을 넣고 AI 표시를 켜 주세요.",
  missing: "올렸는데 지금 인스타에서 이 릴스가 보이지 않아요. 인스타 앱에서 내 릴스를 봐 주세요.",
  earlier: "지난번에 누른 것이 이미 올라가 있어서 새로 올리지 않았어요. 그 뒤에 고친 글이나 영상은 들어가지 않았으니 인스타 앱에서 봐 주세요.",
};

function Done({ upload }: { upload: Upload }) {
  const wrong = RESULTS[upload.visibility];
  return (
    <>
      {wrong ? (
        <p className="notice warn" role="alert">
          {wrong}
        </p>
      ) : (
        <p className="notice ok" role="status">
          공개로 올라갔어요.
          {upload.visibility === "public_ai" && " AI 표시도 붙었어요."}
          {upload.visibility === "public" && upload.synthetic && " AI 표시가 붙었는지는 읽지 못했어요. 인스타에서 봐 주세요."}
          {!upload.url &&
            (upload.verifying ? " 릴스 주소를 읽고 있어요." : " 릴스 주소는 읽지 못했어요. 인스타 앱에서 내 릴스를 봐 주세요.")}
        </p>
      )}
      {upload.first && (
        <div className="notice">
          <p style={{ margin: 0 }}>이 계정에 앱으로 처음 올린 편이에요. 한 번만 확인해 주세요.</p>
          <ul style={{ margin: "4px 0 0", paddingLeft: 20 }}>
            <li>다른 사람에게도 보이는지(로그아웃한 브라우저로 열기)</li>
            <li>내 프로필 격자에도 보이는지</li>
            <li>AI 표시가 붙었는지</li>
          </ul>
        </div>
      )}
    </>
  );
}

function Notice({ upload }: { upload: Upload }) {
  const { state, expires_at: end } = upload.connection;
  if (state !== "connected") return null;
  const ending = end && new Date(end).getTime() - Date.now() < SOON_MS;
  const refused = upload.status === "failed" && upload.action === "reconnect";
  if (!ending && !refused) return null;
  return (
    <>
      {ending && <p className="notice warn">{dayLabel(end)}에 인스타 연결이 끝나요. 미리 다시 연결해 주세요.</p>}
      <div className="actions">
        <Link className={buttonClass("secondary", { small: true })} href="/account#instagram">
          인스타 다시 연결
        </Link>
      </div>
    </>
  );
}

const INSTAGRAM: UploadPlace = {
  key: "instagram",
  heading: "인스타 릴스",
  name: "인스타",
  account: "계정",
  noTitle: "인스타에는 제목 칸이 없어요. 설명 첫 줄이 먼저 보여요.",
  aiHint: "인스타의 'AI 정보' 표시를 붙여요",
  problems: instagramProblems,
  tagCount: instagramTagCount,
  advice: (text, field) =>
    field === "description" && !text.description.trim()
      ? "설명 없이 올라가요"
      : field === "hashtags" && instagramTagCount(text) > TAGS_ADVICE
        ? `인스타는 ${TAGS_ADVICE}개 안쪽을 권해요`
        : "",
  notice: (upload) => <Notice upload={upload} />,
  done: (upload) => <Done upload={upload} />,
  settled: ["public", "public_ai", "earlier"],
};

/** 인스타 릴스로 공개로 올리기(#266) */
export const InstagramUpload = ({ sf }: Pick<StepProps, "sf">) => <UploadCard sf={sf} place={INSTAGRAM} />;
