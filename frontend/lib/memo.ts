/** 메모 칸 안내. 새 글 화면과 "메모 고쳐서 다시 쓰기" 화면이 함께 쓴다. */
export const MEMO_HINTS = {
  impression: {
    hint: "직접 느낀 점, 누구와 갔는지",
    placeholder: "예: 친구랑 점심. 국물이 진했는데 좀 짰어요",
  },
  highlights: {
    hint: "꼭 들어갈 내용",
    placeholder: "예: 메뉴별 맛, 가격, 아쉬웠던 점, 다음에 시킬 것",
  },
};

/** 감상+강조 메모가 이보다 짧고 사진이 이만큼 이상이면 짧은 메모 안내를 띄운다(제출은 막지 않는다). */
export const SHORT_MEMO_CHARS = 60;
export const MANY_PHOTOS = 4;
