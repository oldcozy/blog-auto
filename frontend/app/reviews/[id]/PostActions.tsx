"use client";

import { MUSINSA_TRIAL_HISTORY_APP_URL, MUSINSA_TRIAL_HISTORY_URL, type Review } from "@/lib/api";

import { surveyStepText, type ReviewFieldsValue } from "../ReviewFields";
import type { ReviewEditor } from "./useReviewEditor";

/** 첨삭 확인 카드 아래 등록 영역. 규칙(서버 rules·can_*)으로 셋 중 하나를 고른다:
 *  무신사 체험단(form musinsa_trial) / 직접 등록(앱이 대신 올리지 않는 쇼핑몰, agent_post 아님) / 앱이 대신 등록(쿠팡). */
export function PostActions({ editor, touch }: { editor: ReviewEditor; touch: boolean }) {
  const { review, editable } = editor;
  if (!review || !editable) return null;
  if (review.rules.form === "musinsa_trial") return <TrialPostActions editor={editor} review={review} touch={touch} />;
  if (!review.rules.agent_post) return <ManualPostActions editor={editor} review={review} />;
  return <AgentPostActions editor={editor} review={review} />;
}

type ModeProps = { editor: ReviewEditor; review: Review };

const titleTooLong = (review: Review, title: string) => review.rules.title_max > 0 && title.trim().length > review.rules.title_max;

/** [저장] 버튼(본문·한줄 요약만 저장). */
function SaveFinalButton({ editor, label }: { editor: ReviewEditor; label: string }) {
  return (
    <button type="button" className="btn grow" disabled={Boolean(editor.busy) || !editor.finalDirty} onClick={editor.actions.saveFinal}>
      {label}
    </button>
  );
}

/** [직접 등록했어요] 버튼. */
function ManualPostedButton({ editor, blocked }: { editor: ReviewEditor; blocked: boolean }) {
  const { busy, finalText, review } = editor;
  return (
    <button
      type="button"
      className="btn primary grow"
      disabled={Boolean(busy) || !finalText.trim() || blocked || !review?.can_approve}
      onClick={editor.actions.manualPosted}
    >
      {busy === "등록됨으로 바꾸는 중" ? busy : "직접 등록했어요"}
    </button>
  );
}

function CopyButton({ editor, label, text }: { editor: ReviewEditor; label: string; text: string }) {
  return (
    <button type="button" className="btn grow" disabled={Boolean(editor.busy) || !text.trim()} onClick={() => editor.actions.copy(label, text.trim())}>
      {editor.copied === label ? `${label} 복사됨` : `${label} 복사`}
    </button>
  );
}

/** 무신사 체험단: 본문만 복사해 무신사 앱(휴대폰)·웹에 붙이고, 별점·만족도·사진·동의는 직접 고른다. */
function TrialPostActions({ editor, touch }: ModeProps & { touch: boolean }) {
  const musinsaUrl = touch ? MUSINSA_TRIAL_HISTORY_APP_URL : MUSINSA_TRIAL_HISTORY_URL;
  return (
    <>
      <p className="hint" style={{ marginTop: 12 }}>
        앱은 무신사에 대신 올리지 않아요. 본문을 복사해 무신사 당첨 탭의 [체험단 후기 작성]에 붙이고, 별점·만족도·사진·동의는 직접
        고른 뒤 등록하고 [직접 등록했어요]를 눌러요.
      </p>
      <div className="actions" style={{ marginTop: 8 }}>
        <CopyButton editor={editor} label="본문" text={editor.finalText} />
        <a className="btn grow" href={musinsaUrl} target="_blank" rel="noopener noreferrer">
          무신사에서 열기
        </a>
      </div>
      <div className="actions" style={{ marginTop: 8 }}>
        <SaveFinalButton editor={editor} label="본문 저장" />
        <ManualPostedButton editor={editor} blocked={false} />
      </div>
    </>
  );
}

/** 앱이 대신 올리지 않는 쇼핑몰(무신사 구매 후기): 한줄 요약·등록할 글을 복사해 직접 올린다(BACKLOG R2). */
function ManualPostActions({ editor, review }: ModeProps) {
  const platformName = review.rules.platform_name;
  return (
    <>
      <p className="hint" style={{ marginTop: 12 }}>
        {platformName} 후기는 앱이 대신 올리지 못해요. 한줄 요약과 등록할 글을 복사해 {platformName}에 직접 올린 뒤 [직접 등록했어요]를 눌러요.
      </p>
      <div className="actions" style={{ marginTop: 8 }}>
        <CopyButton editor={editor} label="한줄 요약" text={editor.title} />
        <CopyButton editor={editor} label="등록할 글" text={editor.finalText} />
      </div>
      <div className="actions" style={{ marginTop: 8 }}>
        <SaveFinalButton editor={editor} label="등록할 글 저장" />
        <ManualPostedButton editor={editor} blocked={titleTooLong(review, editor.title)} />
      </div>
    </>
  );
}

/** 앱(PC의 Aside)이 대신 올리는 쇼핑몰(쿠팡): [이대로 등록]. 별점이 필수면 저장 전 입력 칸 값으로 본다(BACKLOG R3). */
function AgentPostActions({ editor, review }: ModeProps) {
  const { busy, finalText, title, fields } = editor;
  const needsRating = review.rules.rating_required && !fields.rating;
  return (
    <>
      {needsRating && (
        <p className="hint warn-text" style={{ marginTop: 12 }}>
          별점을 골라야 등록할 수 있어요. 아래 &apos;내 경험&apos;에서 별점을 고르고 저장해 주세요.
        </p>
      )}
      <div className="actions" style={{ marginTop: 12 }}>
        <SaveFinalButton editor={editor} label="등록할 글 저장" />
        <button
          type="button"
          className="btn primary grow"
          disabled={Boolean(busy) || !finalText.trim() || titleTooLong(review, title) || needsRating || !review.can_approve}
          title={needsRating ? "별점을 골라야 등록할 수 있어요" : undefined}
          onClick={editor.actions.approve}
        >
          {busy === "등록 요청하는 중" ? busy : "이대로 등록"}
        </button>
      </div>
    </>
  );
}

/** 무신사 '체험단 후기 작성' 화면 순서: 1. 별점 2. 만족도(질문마다 고른 칸). 3~5(본문·사진·동의)는 아래에 이어진다. */
export function MusinsaTrialSteps({ review, fields }: { review: Review; fields: ReviewFieldsValue }) {
  const survey = fields.answers.survey ?? [];
  return (
    <>
      <ol className="small" style={{ margin: "12px 0 0", paddingLeft: 20, lineHeight: 1.7 }}>
        <li>
          별점:{" "}
          {fields.rating ? <strong>{"★".repeat(fields.rating)}</strong> : <span className="warn-text">아래 &apos;내 경험&apos;에서 골라요</span>}
        </li>
        <li>
          만족도
          <ul style={{ margin: 0, paddingLeft: 16 }}>
            {survey.map((item) => (
              <li key={item.key}>
                {item.question} → <strong className={item.step ? undefined : "warn-text"}>{surveyStepText(item)}</strong>
              </li>
            ))}
          </ul>
        </li>
      </ol>
      {!review.answers?.tip && (
        <p className="hint warn-text">나만의 팁이 없어요. 체험단 필수 미션이라 아래 &apos;내 경험&apos;에 적고 다시 첨삭하면 좋아요.</p>
      )}
    </>
  );
}
