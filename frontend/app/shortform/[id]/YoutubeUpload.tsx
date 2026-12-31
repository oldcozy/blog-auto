"use client";

import { tagCount, uploadProblems, type Upload } from "@/lib/api/social";

import type { StepProps } from "./common";
import { UploadCard, type UploadPlace } from "./UploadCard";

const NOT_PUBLIC: Record<string, string> = {
  private: "올라갔지만 유튜브가 비공개로 두었어요. 다른 사람은 볼 수 없어요. 유튜브 스튜디오에서 공개로 바꿔 주세요.",
  unlisted: "올라갔지만 일부 공개예요. 주소를 아는 사람만 볼 수 있어요. 유튜브 스튜디오에서 공개로 바꿔 주세요.",
  rejected: "유튜브가 이 영상을 처리하지 못했거나 받아 주지 않았어요. 유튜브 스튜디오에서 까닭을 봐 주세요.",
  missing: "올렸는데 지금 유튜브에서 이 영상이 보이지 않아요. 유튜브 스튜디오에서 확인해 주세요.",
};

/** 비공개로 '잠긴' 영상(유튜브 도움말 7300965, 2026-12-31 확인): 항소가 받아들여지기 전에는 공개로 못 바꾸고, 항소할 수 없으면 직접 다시 올려야 한다. */
const LOCKED_STEPS = [
  "유튜브가 보낸 이메일이나 유튜브 스튜디오에서 잠근 까닭을 봐 주세요.",
  "스튜디오에서 '항소'(다시 봐 달라는 요청)를 해 주세요. 받아들여지면 그때 직접 공개로 바꾸면 돼요.",
  "항소할 수 없다고 나오면 아래에서 영상을 내려받아 유튜브 앱에서 직접 올려 주세요.",
];

function Done({ upload }: { upload: Upload }) {
  return (
    <>
      {upload.visibility === "public" ? (
        <p className="notice ok">공개로 올라갔어요. 누구나 볼 수 있어요.</p>
      ) : NOT_PUBLIC[upload.visibility] ? (
        <div className="notice warn" role="alert">
          <p style={{ margin: 0 }}>{NOT_PUBLIC[upload.visibility]}</p>
          {upload.visibility === "private" && (
            <>
              <p style={{ margin: "10px 0 0" }}>공개로 바꿀 수 없으면 유튜브가 잠근 영상이에요. 이렇게 해 주세요.</p>
              <ol style={{ margin: "4px 0 0", paddingLeft: 20 }}>
                {LOCKED_STEPS.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </>
          )}
        </div>
      ) : (
        <p className="notice" role="status">
          {upload.verifying ? "공개로 되었는지 유튜브에서 확인하고 있어요." : "올라갔어요. 공개로 되었는지는 확인하지 못했어요. 유튜브에서 직접 봐 주세요."}
        </p>
      )}
    </>
  );
}

const YOUTUBE: UploadPlace = {
  key: "youtube",
  heading: "유튜브 쇼츠",
  name: "유튜브",
  account: "채널",
  aiHint: "유튜브의 '변경되거나 합성된 콘텐츠'를 켜요",
  problems: uploadProblems,
  tagCount,
  done: (upload) => <Done upload={upload} />,
  settled: ["public"],
};

/** 유튜브 쇼츠에 공개로 올리기(#226) */
export const YoutubeUpload = ({ sf }: Pick<StepProps, "sf">) => <UploadCard sf={sf} place={YOUTUBE} />;
