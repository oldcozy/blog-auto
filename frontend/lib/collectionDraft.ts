/**
 * 카드뉴스 편집 화면의 계산만 하는 함수(화면·요청 없음).
 * 서버 모음 → 편집 내용(Draft), 저장할 값, 카드 서명, 캡션 글자, 편집 도우미(사진·이름표·순서).
 */
import {
  collectionApi,
  hashtagsToText,
  MAX_MENU_PHOTOS,
  textToHashtags,
  type Collection,
  type CollectionCards,
  type CollectionItem,
  type RenderedCard,
} from "@/lib/api";

export type ItemRef = { post_id: number; photo_id: number | null; extra_photo_ids: number[] };
/** issue는 입력 칸 글자 그대로("" = 회차 없음). */
export type Draft = { title: string; issue: string; cards: CollectionCards; caption: string; hashtags: string; items: ItemRef[] };

export const charCount = (text: string) => [...text].length;

/** 사진별 메모를 이름표 기본값으로(앞뒤 공백만 정리). */
export const noteOf = (item: CollectionItem, photoId: number) =>
  (item.photos.find((photo) => photo.id === photoId)?.note ?? "").trim();

/** 메뉴 사진 id 목록: 그 글의 사진이고, 메인과 다르고, 겹치지 않게 최대 3장. */
export function cleanExtras(item: CollectionItem, ids: number[] | undefined, mainId: number | null): number[] {
  const main = mainId ?? item.photos[0]?.id ?? null;
  const own = new Set(item.photos.map((photo) => photo.id));
  return [...new Set(ids ?? [])].filter((photoId) => own.has(photoId) && photoId !== main).slice(0, MAX_MENU_PHOTOS);
}

/** 서버 cards(처음엔 {})를 가게 순서에 맞춘 빈틈없는 모양으로. 이름표는 메뉴 사진 수에 맞추고, 없으면 사진별 메모로 채운다. */
export function normalizeCards(collection: Collection): CollectionCards {
  const cards = collection.cards ?? {};
  const byPost = new Map((cards.items ?? []).map((item) => [item.post_id, item]));
  return {
    cover: { kicker: "", title: "", subtitle: "", ...(cards.cover ?? {}) },
    items: collection.items.map((item) => {
      const saved = byPost.get(item.post_id);
      const extras = cleanExtras(item, item.extra_photo_ids, item.photo_id);
      const labels = extras.map((photoId, index) => saved?.menu_labels?.[index] ?? noteOf(item, photoId));
      return { line: "", menu: "", ...saved, menu_labels: labels, post_id: item.post_id };
    }),
    outro: { line: "", show: true, ...(cards.outro ?? {}) },
  };
}

export const draftOf = (collection: Collection): Draft => ({
  title: collection.title,
  issue: collection.issue ? String(collection.issue) : "",
  cards: normalizeCards(collection),
  caption: collection.caption,
  hashtags: hashtagsToText(collection.hashtags ?? []),
  items: collection.items.map((item) => ({
    post_id: item.post_id,
    photo_id: item.photo_id,
    extra_photo_ids: cleanExtras(item, item.extra_photo_ids, item.photo_id),
  })),
});

export const sameDraft = (a: Draft, b: Draft) => JSON.stringify(a) === JSON.stringify(b);

/** 회차 입력 칸 → 서버 값. 비었거나 1 미만이면 null(회차 없음). */
export const issueValue = (text: string) => {
  const n = Number(text);
  return text.trim() && Number.isInteger(n) && n >= 1 ? n : null;
};

/** 카드 그림에 영향을 주는 것(문구, 이름표, 가게 순서, 메인·메뉴 사진, 회차). 저장 안 한 수정이 카드에 닿는지 볼 때만 쓴다. */
export const signatureOf = (draft: Draft) => JSON.stringify({ cards: draft.cards, items: draft.items, issue: issueValue(draft.issue) });

/** 저장할 때 보낼 값. 메뉴 사진이 없는 가게는 이름표 필드를 빼서 보낸다. */
export const savePayloadOf = (draft: Draft, fallbackTitle: string) => ({
  title: draft.title.trim() || fallbackTitle,
  issue: issueValue(draft.issue),
  cards: {
    ...draft.cards,
    items: draft.cards.items.map(({ menu_labels, ...rest }) =>
      menu_labels && menu_labels.length > 0 ? { ...rest, menu_labels } : rest,
    ),
  },
  caption: draft.caption,
  hashtags: textToHashtags(draft.hashtags),
  items: draft.items,
});

/**
 * 서버에 있는 카드(cards_count장). 장수는 서버가 센 값만 쓰고 지금 가게 수로 짐작하지 않는다(BACKLOG C2).
 * 종류(표지·가게·마무리)는 칸 이름표에만 쓴다: 0번은 표지, 가게 수 뒤는 마무리.
 */
export function serverCards(collection: Collection): RenderedCard[] | null {
  const count = collection.cards_count ?? 0;
  if (count <= 0) return null;
  const version = collection.cards_rendered_at || collection.updated_at;
  const stores = collection.items.length;
  return Array.from({ length: count }, (_, index) => ({
    index,
    kind: index === 0 ? "cover" : index > stores ? "outro" : "item",
    url: collectionApi.cardUrl(collection.id, index, version),
  }));
}

export const captionTextOf = (draft: Draft) => {
  const tags = hashtagsToText(textToHashtags(draft.hashtags));
  return [draft.caption.trim(), tags].filter(Boolean).join("\n\n");
};

// ───── 편집 도우미(Draft → 새 Draft) ─────

/** 한 가게의 메뉴 사진 목록과 이름표를 함께 바꾼다(둘은 같은 순서로 짝을 이룬다). */
function editExtras(
  draft: Draft,
  postId: number,
  change: (ref: ItemRef, labels: string[]) => { ref: ItemRef; labels: string[] },
): Draft {
  const ref = draft.items.find((item) => item.post_id === postId);
  const words = draft.cards.items.find((item) => item.post_id === postId);
  if (!ref || !words) return draft;
  const next = change(ref, words.menu_labels ?? []);
  return {
    ...draft,
    items: draft.items.map((item) => (item.post_id === postId ? next.ref : item)),
    cards: {
      ...draft.cards,
      items: draft.cards.items.map((item) => (item.post_id === postId ? { ...item, menu_labels: next.labels } : item)),
    },
  };
}

/** 메인 사진을 바꾼다. 그 사진이 메뉴 사진에 있었으면 메뉴 사진에서 뺀다. */
export const withMainPhoto = (draft: Draft, postId: number, photoId: number) =>
  editExtras(draft, postId, (ref, labels) => {
    const keep = ref.extra_photo_ids.map((id, index) => ({ id, label: labels[index] ?? "" })).filter((entry) => entry.id !== photoId);
    return {
      ref: { ...ref, photo_id: photoId, extra_photo_ids: keep.map((entry) => entry.id) },
      labels: keep.map((entry) => entry.label),
    };
  });

/** 메뉴 사진 넣기/빼기. 넣을 때 이름표는 그 사진의 사진별 메모로 채운다. */
export const withMenuPhotoToggled = (draft: Draft, item: CollectionItem, photoId: number) =>
  editExtras(draft, item.post_id, (ref, labels) => {
    const at = ref.extra_photo_ids.indexOf(photoId);
    if (at >= 0) {
      return {
        ref: { ...ref, extra_photo_ids: ref.extra_photo_ids.filter((_, index) => index !== at) },
        labels: labels.filter((_, index) => index !== at),
      };
    }
    if (ref.extra_photo_ids.length >= MAX_MENU_PHOTOS) return { ref, labels };
    return {
      ref: { ...ref, extra_photo_ids: [...ref.extra_photo_ids, photoId] },
      labels: [...labels.slice(0, ref.extra_photo_ids.length), noteOf(item, photoId)],
    };
  });

export const withMenuLabel = (draft: Draft, postId: number, index: number, value: string) =>
  editExtras(draft, postId, (ref, labels) => ({ ref, labels: labels.map((label, i) => (i === index ? value : label)) }));

/** 가게 순서 바꾸기(카드 문구도 같은 순서로). 범위를 벗어나면 그대로. */
export function withStoreMoved(draft: Draft, index: number, delta: number): Draft {
  const target = index + delta;
  if (target < 0 || target >= draft.items.length) return draft;
  const items = [...draft.items];
  [items[index], items[target]] = [items[target], items[index]];
  const order = items.map((item) => item.post_id);
  const cardItems = [...draft.cards.items].sort((a, b) => order.indexOf(a.post_id) - order.indexOf(b.post_id));
  return { ...draft, items, cards: { ...draft.cards, items: cardItems } };
}
