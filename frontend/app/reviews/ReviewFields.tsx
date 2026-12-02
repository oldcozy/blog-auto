"use client";

import type { ReviewAnswers, ReviewField, ReviewPlatform, ReviewRules, ReviewSurveyItem } from "@/lib/api";

import styles from "./Reviews.module.css";

/** 새 후기·후기 편집이 같이 쓰는 입력 값(상품 정보 제외). */
export type ReviewFieldsValue = {
  rating: number | null;
  answers: ReviewAnswers;
  draft: string;
};

export const DRAFT_MAX = 5000;

const QUICK_CHECKS: Record<ReviewPlatform, string[]> = {
  coupang: ["품질이 좋아요", "가성비 좋아요", "설명과 같아요", "재구매할래요", "선물용으로 좋아요", "생각보다 작아요", "생각보다 커요"],
  musinsa: ["색감이 사진과 같아요", "재질이 좋아요", "마감이 좋아요", "재구매할래요", "세탁 후에도 괜찮아요"],
};
const SIZE_FIT = ["작아요", "딱 맞아요", "커요"];

// 글자 수·필수 여부·보이는 칸은 서버 규칙(rules)에서 온다. 아래 표는 쇼핑몰별 보기·질문·안내 글이다
const DRAFT_HINT: Record<ReviewPlatform, string> = {
  coupang: "상품을 써 보고 느낀 점을 편하게 적어요. 좋은 점, 아쉬운 점 위주로. AI는 맞춤법과 문장만 다듬고 없는 내용을 지어내지 않아요.",
  musinsa: "사이즈, 착용감, 색감을 편하게 적어요. AI는 맞춤법과 문장만 다듬고 없는 내용을 지어내지 않아요.",
};
const DRAFT_PLACEHOLDER: Record<ReviewPlatform, string> = {
  coupang: "예: 한 달 신었는데 발바닥이 덜 아파요. 275 샀는데 살짝 커서 잘라 썼어요.",
  musinsa: "예: 평소 M 입는데 M 샀고 어깨가 딱 맞아요.",
};
const TRIAL_QUESTIONS = ["어디에 입고(써) 봤나요?", "가장 좋았던 점은요?", "사이즈는 어땠나요?", "아쉬운 점은요?", "세탁해 봤나요?"];
const BASE_QUESTIONS: Record<ReviewPlatform, string[]> = {
  coupang: ["어디서 어떻게 썼나요?", "전에 쓰던 것과 비교하면요?", "아쉬운 점은요?", "크기·두께는 어땠나요?", "처음 받았을 때 느낌은요?"],
  musinsa: ["어디에 입고 나갔나요?", "전에 입던 것과 비교하면요?", "아쉬운 점은요?", "세탁해 봤나요?", "처음 받았을 때 느낌은요?"],
};
const USAGE_PERIODS = ["며칠", "1주", "2주", "한 달", "몇 달"];

/** 별점·빠른 체크·(쿠팡) 판매자 만족도·(무신사) 사이즈 체감·초안. 적은 것만 첨삭에 쓰인다.
 *  rules: 이 쇼핑몰·종류의 서버 규칙. 보이는 칸(fields), 글자 수, 필수 여부를 여기서 읽는다.
 *  무신사 체험단 틀(form musinsa_trial)은 작성 화면 순서(별점 → 만족도 → 빠른 체크 → 나만의 팁 → 메모). */
export function ReviewFields({
  rules,
  value,
  onChange,
  disabled,
  idPrefix = "review",
  topics = [],
}: {
  rules: ReviewRules;
  /** 다른 구매자 리뷰에 자주 나오는 항목(서버 style_ref.topics). 짧은 초안 질문에 쓴다 */
  topics?: string[];
  value: ReviewFieldsValue;
  onChange: (value: ReviewFieldsValue) => void;
  disabled?: boolean;
  idPrefix?: string;
}) {
  const platform = rules.platform;
  const musinsaTrial = rules.form === "musinsa_trial";
  const has = (field: ReviewField) => rules.fields.includes(field);
  const answers = value.answers;
  const setAnswers = (next: ReviewAnswers) => onChange({ ...value, answers: next });
  const toggleCheck = (label: string) => {
    const checks = answers.checks ?? [];
    setAnswers({ ...answers, checks: checks.includes(label) ? checks.filter((c) => c !== label) : [...checks, label] });
  };
  const appendQuestion = (question: string) => {
    const base = value.draft.replace(/\s+$/, "");
    onChange({ ...value, draft: `${base}${base ? "\n" : ""}${question} ` });
    // 이어서 바로 답을 적을 수 있게 초안 칸 끝으로
    requestAnimationFrame(() => {
      const box = document.getElementById(`${idPrefix}-draft`) as HTMLTextAreaElement | null;
      if (!box) return;
      box.focus();
      box.setSelectionRange(box.value.length, box.value.length);
    });
  };
  const setStep = (index: number, step: number) => {
    const survey = (answers.survey ?? []).map((item, i) =>
      i === index ? (item.step === step ? { ...item, step: undefined } : { ...item, step }) : item,
    );
    setAnswers({ ...answers, survey });
  };
  const helpChars = rules.draft_help_chars;
  const baseQuestions = musinsaTrial ? TRIAL_QUESTIONS : BASE_QUESTIONS[platform];
  const questions = [...topics.map((topic) => `${topic}은(는) 어땠나요?`), ...baseQuestions].filter(
    (q) => !value.draft.includes(q),
  );
  const toggleAnswer = <K extends "seller" | "size_fit" | "usage_period">(key: K, next: ReviewAnswers[K]) =>
    setAnswers({ ...answers, [key]: answers[key] === next ? undefined : next });

  return (
    <>
      <span className="label" id={`${idPrefix}-rating-label`} style={{ marginTop: 0 }}>
        별점
        <span className="hint">
          {rules.rating_required
            ? `상품 품질에 얼마나 만족하는지(${rules.platform_name} 필수 항목)`
            : musinsaTrial
              ? `${rules.platform_name} 필수 항목`
              : "상품 만족도"}
        </span>
      </span>
      <div className="chips" role="radiogroup" aria-labelledby={`${idPrefix}-rating-label`}>
        {[1, 2, 3, 4, 5].map((n) => (
          <button
            key={n}
            type="button"
            className="chip"
            role="radio"
            aria-checked={value.rating === n}
            aria-label={`별 ${n}개`}
            disabled={disabled}
            onClick={() => onChange({ ...value, rating: value.rating === n ? null : n })}
          >
            {"★".repeat(n)}
          </button>
        ))}
      </div>

      {has("seller") && (
        <>
          <span className="label" id={`${idPrefix}-seller-label`}>
            판매자 만족도
            <span className="hint">상품 정보·문의 응대·가격 등(선택). 고르지 않으면 쿠팡에서도 비워 둬요. 배송·포장 이야기는 여기로.</span>
          </span>
          <div className="chips" role="radiogroup" aria-labelledby={`${idPrefix}-seller-label`}>
            {(
              [
                ["up", "좋아요"],
                ["down", "싫어요"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                className="chip"
                role="radio"
                aria-checked={answers.seller === key}
                disabled={disabled}
                onClick={() => toggleAnswer("seller", key)}
              >
                {label}
              </button>
            ))}
          </div>
        </>
      )}

      {has("survey") && (
        <>
          <span className="label" style={{ marginBottom: 0 }}>
            만족도
            <span className="hint">무신사 필수 항목. 무신사 화면과 같은 순서예요(왼쪽 끝 ~ 오른쪽 끝).</span>
          </span>
          {(answers.survey ?? []).map((item, index) => (
            <SurveyRow
              key={item.key}
              item={item}
              id={`${idPrefix}-survey-${item.key}`}
              disabled={disabled}
              onPick={(step) => setStep(index, step)}
            />
          ))}
        </>
      )}

      {has("size_fit") && (
        <>
          <span className="label" id={`${idPrefix}-size-label`}>
            사이즈 체감
          </span>
          <div className="chips" role="radiogroup" aria-labelledby={`${idPrefix}-size-label`}>
            {SIZE_FIT.map((label) => (
              <button
                key={label}
                type="button"
                className="chip"
                role="radio"
                aria-checked={answers.size_fit === label}
                disabled={disabled}
                onClick={() => toggleAnswer("size_fit", label)}
              >
                {label}
              </button>
            ))}
          </div>
        </>
      )}

      {has("usage_period") && (
        <>
          <span className="label" id={`${idPrefix}-period-label`}>
            써 본 기간
          </span>
          <div className="chips" role="radiogroup" aria-labelledby={`${idPrefix}-period-label`}>
            {USAGE_PERIODS.map((label) => (
              <button
                key={label}
                type="button"
                className="chip"
                role="radio"
                aria-checked={answers.usage_period === label}
                disabled={disabled}
                onClick={() => toggleAnswer("usage_period", label)}
              >
                {label}
              </button>
            ))}
          </div>
        </>
      )}

      <span className="label" id={`${idPrefix}-checks-label`}>
        빠른 체크
        <span className="hint">맞는 것만 눌러요. 누른 것만 글에 반영돼요.</span>
      </span>
      <div className="chips" role="group" aria-labelledby={`${idPrefix}-checks-label`}>
        {QUICK_CHECKS[platform].map((label) => (
          <button
            key={label}
            type="button"
            className="chip"
            aria-pressed={(answers.checks ?? []).includes(label)}
            disabled={disabled}
            onClick={() => toggleCheck(label)}
          >
            {label}
          </button>
        ))}
      </div>

      {has("tip") && (
        <>
          <label htmlFor={`${idPrefix}-tip`}>
            나만의 팁
            <span className="hint">체험단 필수 미션이에요. 예: 한 치수 크게 사면 겹쳐 입기 좋아요</span>
          </label>
          <textarea
            id={`${idPrefix}-tip`}
            rows={2}
            maxLength={rules.tip_max}
            value={answers.tip ?? ""}
            disabled={disabled}
            onChange={(e) => setAnswers({ ...answers, tip: e.target.value })}
          />
          {!(answers.tip ?? "").trim() && !disabled && <p className="hint warn-text">팁이 없으면 미션을 못 채울 수 있어요.</p>}
        </>
      )}

      <label htmlFor={`${idPrefix}-recommend`}>
        추천하고 싶은 사람
        <span className="hint">선택. 예: 오래 서서 일하는 분</span>
      </label>
      <input
        id={`${idPrefix}-recommend`}
        type="text"
        maxLength={200}
        value={answers.recommend_for ?? ""}
        disabled={disabled}
        onChange={(e) => setAnswers({ ...answers, recommend_for: e.target.value })}
      />

      <label htmlFor={`${idPrefix}-draft`}>
        {musinsaTrial ? "메모" : "내 초안"}
        <span className="hint">
          {musinsaTrial
            ? `입어(써) 보고 좋았던 점, 아쉬운 점을 편하게 적어요. AI가 ${rules.platform_name} 칸(${rules.text_min}~${rules.text_max}자)에 맞게 다듬고 없는 내용은 지어내지 않아요.`
            : DRAFT_HINT[platform]}
        </span>
      </label>
      <textarea
        id={`${idPrefix}-draft`}
        rows={7}
        maxLength={DRAFT_MAX}
        placeholder={DRAFT_PLACEHOLDER[platform]}
        value={value.draft}
        disabled={disabled}
        onChange={(e) => onChange({ ...value, draft: e.target.value })}
      />
      <p className="muted small" style={{ margin: "4px 0 0", textAlign: "right" }}>
        {value.draft.trim().length}자
      </p>
      {value.draft.trim().length < helpChars && !disabled && (
        <div className="notice" role="note">
          <p>
            <strong>조금만 더 적어 주시면 좋아요.</strong> AI는 적은 사실만으로 {rules.text_min}자 넘는 후기를 써요.
            질문을 누르면 초안 끝에 붙으니 이어서 답을 적어 주세요.
            {topics.length > 0 && ` 다른 분들은 ${topics.join("·")}을(를) 많이 이야기해요. 어떠셨어요?`}
          </p>
          <div className="chips">
            {questions.map((question) => (
              <button key={question} type="button" className="chip" onClick={() => appendQuestion(question)}>
                {question}
              </button>
            ))}
          </div>
        </div>
      )}
    </>
  );
}

/** 빈 칸을 뺀 answers(서버에 보낼 모양). */
export function cleanAnswers(answers: ReviewAnswers): ReviewAnswers {
  const out: ReviewAnswers = {};
  if (answers.seller) out.seller = answers.seller;
  if (answers.usage_period?.trim()) out.usage_period = answers.usage_period.trim();
  if (answers.size_fit?.trim()) out.size_fit = answers.size_fit.trim();
  if (answers.recommend_for?.trim()) out.recommend_for = answers.recommend_for.trim();
  if (answers.checks?.length) out.checks = answers.checks;
  if (answers.deadline?.trim()) out.deadline = answers.deadline.trim(); // 가져오기가 채운 기한은 그대로 둔다
  // 무신사 체험단 만족도(고르지 않은 질문도 그대로 둔다)와 나만의 팁
  if (answers.survey?.length)
    out.survey = answers.survey.map(({ key, question, left, right, step }) =>
      step ? { key, question, left, right, step } : { key, question, left, right },
    );
  if (answers.tip?.trim()) out.tip = answers.tip.trim();
  return out;
}

/** 만족도 한 줄: 질문, 동그라미 5개(양 끝에만 이름). step 1 = 왼쪽 끝 ~ 5 = 오른쪽 끝. */
function SurveyRow({
  item,
  id,
  disabled,
  onPick,
}: {
  item: ReviewSurveyItem;
  id: string;
  disabled?: boolean;
  onPick: (step: number) => void;
}) {
  return (
    <div className={styles.survey}>
      <span className="small" id={id}>
        {item.question}
      </span>
      <div className={styles.surveyScale} role="radiogroup" aria-labelledby={id}>
        <span className="small muted">{item.left}</span>
        {[1, 2, 3, 4, 5].map((step) => (
          <button
            key={step}
            type="button"
            className="chip"
            role="radio"
            aria-checked={item.step === step}
            aria-label={`왼쪽에서 ${step}번째${step === 1 ? `(${item.left})` : step === 5 ? `(${item.right})` : ""}`}
            disabled={disabled}
            onClick={() => onPick(step)}
          >
            {item.step === step ? "●" : "○"}
          </button>
        ))}
        <span className="small muted">{item.right}</span>
      </div>
    </div>
  );
}

/** 만족도 고른 칸을 무신사 화면 기준 말로: '왼쪽에서 2번째(매우 편함 쪽)'. */
export function surveyStepText(item: ReviewSurveyItem): string {
  if (!item.step) return "아직 안 골랐어요";
  const where =
    item.step === 1 ? item.left : item.step === 5 ? item.right : item.step === 3 ? "가운데" : `${item.step < 3 ? item.left : item.right} 쪽`;
  return `왼쪽에서 ${item.step}번째(${where})`;
}
