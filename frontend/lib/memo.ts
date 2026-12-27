import { readJson, writeJson } from "@/lib/storage";

/** 메모 글자 칸. 새 글 화면, 임시 저장(draftStore), "메모 고쳐서 다시 쓰기"(api의 Memo = MemoText + 꾸미기)가 함께 쓴다. */
export type MemoText = {
  place: string;
  impression: string;
  highlights: string;
  visit: string; // 방문 시간·인원
  downside: string; // 아쉬운 점
  parking: string; // 주차 메모(가게 정보 상자의 store_parking과 따로)
  payment: Payment;
  direction: string;
  extra_request: string;
};

/** 결제: 선택 안 함 | 내돈내산 | 협찬. 백엔드 models.PAYMENT_*와 같다. */
export type Payment = "" | "own" | "sponsored";

export const PAYMENTS: { key: Payment; label: string }[] = [
  { key: "", label: "선택 안 함" },
  { key: "own", label: "내돈내산" },
  { key: "sponsored", label: "협찬" },
];

export const EMPTY_MEMO: MemoText = {
  place: "",
  impression: "",
  highlights: "",
  visit: "",
  downside: "",
  parking: "",
  payment: "",
  direction: "",
  extra_request: "",
};

const PAYMENT_KEY = "blog-auto:new-payment";

/** 새 글 화면에서 마지막으로 고른 결제(이 기기). 없거나 모르는 값이면 선택 안 함. */
export function lastPayment(): Payment {
  const saved = readJson<Payment>(PAYMENT_KEY);
  return PAYMENTS.find((item) => item.key === saved)?.key ?? "";
}

export const rememberPayment = (payment: Payment) => writeJson(PAYMENT_KEY, payment);

/** 메모 칸 안내. 칸은 components/MemoFields.tsx 한 곳에서 그린다. */
export const MEMO_HINTS = {
  place: { hint: "어디인지 한 줄로. 예: 양평 한옥 카페" },
  impression: {
    hint: "직접 느낀 점, 누구와 갔는지",
    placeholder: "예: 친구랑 점심. 국물이 진했는데 좀 짰어요",
  },
  highlights: {
    hint: "꼭 들어갈 내용",
    placeholder: "예: 메뉴별 맛, 가격, 웨이팅, 다음에 시킬 것",
  },
  visit: { hint: "선택 · 언제, 몇 명이 갔는지", placeholder: "예: 평일 12시, 2명" },
  downside: { hint: "선택 · 글에 한 줄로 들어가요", placeholder: "예: 자리가 좁고 물이 셀프예요" },
  parking: { hint: "선택 · 직접 겪은 주차", placeholder: "예: 건물 지하 1시간 무료, 점심엔 만차" },
  payment: { hint: "선택 · 내돈내산은 '직접 결제한 후기예요', 협찬은 제공받았다는 문구가 글에 들어가요. 원고료를 받은 글은 끝 문구를 직접 고쳐 주세요" },
  direction: { hint: "길이나 분위기 요청. 예: 분위기 위주로 짧게" },
  extra_request: {
    hint: "선택 · 분량, 강조할 것, 말투처럼 AI에게 따로 부탁할 것",
    placeholder: "예: 사진 속 메뉴 이름 강조해줘, 조금 더 짧게",
  },
};

/** 감상+강조 메모가 이보다 짧고 사진이 이만큼 이상이면 짧은 메모 안내를 띄운다(제출은 막지 않는다). */
export const SHORT_MEMO_CHARS = 60;
export const MANY_PHOTOS = 4;
