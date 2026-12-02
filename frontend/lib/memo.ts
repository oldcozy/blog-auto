/** 메모 글자 칸. 새 글 화면, 임시 저장(draftStore), "메모 고쳐서 다시 쓰기"(api의 Memo = MemoText + 꾸미기)가 함께 쓴다. */
export type MemoText = { place: string; impression: string; highlights: string; direction: string; extra_request: string };

export const EMPTY_MEMO: MemoText = { place: "", impression: "", highlights: "", direction: "", extra_request: "" };

/** 메모 칸 안내. 칸은 components/MemoFields.tsx 한 곳에서 그린다. */
export const MEMO_HINTS = {
  place: { hint: "어디인지 한 줄로. 예: 양평 한옥 카페" },
  impression: {
    hint: "직접 느낀 점, 누구와 갔는지",
    placeholder: "예: 친구랑 점심. 국물이 진했는데 좀 짰어요",
  },
  highlights: {
    hint: "꼭 들어갈 내용",
    placeholder: "예: 메뉴별 맛, 가격, 아쉬웠던 점, 다음에 시킬 것",
  },
  direction: { hint: "길이나 분위기 요청. 예: 분위기 위주로 짧게" },
  extra_request: {
    hint: "선택 · 분량, 강조할 것, 말투처럼 AI에게 따로 부탁할 것",
    placeholder: "예: 사진 속 메뉴 이름 강조해줘, 조금 더 짧게",
  },
};

/** 감상+강조 메모가 이보다 짧고 사진이 이만큼 이상이면 짧은 메모 안내를 띄운다(제출은 막지 않는다). */
export const SHORT_MEMO_CHARS = 60;
export const MANY_PHOTOS = 4;
