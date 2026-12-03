// 인스타 카드뉴스 모음과 브랜드 설정(카드뉴스 담당).
import { LONG_REQUEST_MS, isNotFound, json, request, scopeQuery } from "./core";
import type { Scope } from "./core";
import type { Owner, Post } from "./posts";

/* ───────── 인스타 카드뉴스 모음 ───────── */

export type CollectionStatus = "queued" | "generating" | "draft" | "published" | "failed";

export const COLLECTION_STATUS_LABEL: Record<CollectionStatus, string> = {
  queued: "대기 중",
  generating: "작성 중",
  draft: "완성",
  published: "올림 완료",
  failed: "실패",
};

export const isCollectionWorking = (status: CollectionStatus) => status === "queued" || status === "generating";

/** 카드에 들어가는 문구. 가게 이름, 별점, 동네는 여기 없고 그 글에서 가져와 그린다. */
export type CollectionCards = {
  cover: { kicker: string; title: string; subtitle: string };
  /** menu_labels: 메뉴 사진 이름표(메뉴 사진 순서와 짝, 최대 3개). 없으면 서버가 사진별 메모를 쓴다. */
  items: { post_id: number; line: string; menu: string; menu_labels?: string[] }[];
  outro: { line: string; show: boolean };
};

/** 카드 문구 글자 수 기준(넘으면 카드에서 작아지거나 잘릴 수 있다). */
export const CARD_LIMITS = { kicker: 12, title: 16, subtitle: 24, line: 24, menu: 20, outro: 24, menu_label: 12 } as const;

/** 가게마다 고를 수 있는 메뉴 사진 수. */
export const MAX_MENU_PHOTOS = 3;

export type CollectionItem = {
  post_id: number;
  position: number;
  photo_id: number | null; // 카드에 쓸 사진. 비면 그 글의 첫 사진
  extra_photo_ids?: number[]; // 메뉴 사진(최대 3장, 메인과 다른 사진, 고른 순서). 예전 서버면 없음
  store_name: string;
  place: string;
  rating_taste: number;
  store_address: string;
  area?: string; // 카드에 찍히는 동네(서버가 주소에서 뽑음). 예전 서버면 없음
  photos: { id: number; url: string; note?: string }[]; // note: 사진별 메모
};

export type Collection = {
  id: number;
  title: string;
  issue?: number | null; // 회차 번호. 비면 카드에 안 찍힘
  status: CollectionStatus;
  error: string;
  cards: Partial<CollectionCards>; // 문구를 만들기 전에는 {}
  caption: string;
  hashtags: string[];
  card_style: string;
  /** 마지막으로 만든 카드 장수(서버가 셈). 0이면 카드 없음. */
  cards_count?: number;
  /** 카드를 만든 뒤 카드에 그리는 내용이 바뀜(어느 기기에서 고쳤든). true면 올림 완료가 막힌다. */
  cards_stale?: boolean;
  /** false면 서명 없이 예전에 만든 카드라 바뀌었는지 알 수 없음. */
  cards_signed?: boolean;
  cards_rendered_at?: string | null;
  created_at: string;
  updated_at: string;
  items: CollectionItem[];
  /** 계정 기능 이전 서버에는 없다. can_edit가 false면 다른 사람 카드뉴스(보기와 저장·복사만). */
  owner?: Owner | null;
  can_edit?: boolean;
};

export type CardStyle = { id: string; label: string };
export type RenderedCard = { index: number; kind: "cover" | "item" | "outro"; url: string };
export type RenderResult = { cards: RenderedCard[]; style: string; style_label: string };

/** 모음으로 묶을 수 있는 글: 사진이 있고 가게 이름이나 장소가 적혀 있다. */
export const canCollect = (post: Pick<Post, "photos" | "store_name" | "place">) => post.photos.length > 0 && Boolean(post.store_name.trim() || post.place.trim());

export const MAX_COLLECTION_ITEMS = 8;


export const collectionApi = {
  list: (scope?: Scope) => request<Collection[]>(`/collections${scopeQuery(scope)}`, { cache: "no-store" }),
  get: (id: number) => request<Collection>(`/collections/${id}`, { cache: "no-store" }),
  create: (title: string, postIds: number[]) =>
    request<Collection>("/collections", json("POST", { title, post_ids: postIds })),
  /** base는 화면에 있는 모음의 updated_at 그대로. 서버 쪽이 그사이 바뀌었으면 409. items는 새 순서. */
  update: (
    id: number,
    changes: {
      title?: string;
      cards?: CollectionCards;
      caption?: string;
      hashtags?: string[];
      items?: { post_id: number; photo_id: number | null; extra_photo_ids?: number[] }[];
      issue?: number | null;
    },
    base?: string,
  ) => request<Collection>(`/collections/${id}`, json("PATCH", { ...changes, base_updated_at: base })),
  regenerate: (id: number, base?: string) =>
    request<Collection>(`/collections/${id}/regenerate`, json("POST", { base_updated_at: base })),
  cancel: (id: number) => request<Collection>(`/collections/${id}/cancel`, json("POST")),
  /** AI 없이 직접 쓰기: 대기·작성 중·실패 모음을 초안으로(문구가 없으면 빈 문구). */
  manual: (id: number) => request<Collection>(`/collections/${id}/manual`, json("POST")),
  /** 인스타에 올렸다고 표시. 완성 + 카드 1장 이상일 때만(아니면 409). 올린 뒤에는 편집·카드 만들기가 막힌다. */
  publish: (id: number) => request<Collection>(`/collections/${id}/publish`, json("POST")),
  /** 올림 취소: 다시 완성(편집 가능) 상태로. */
  unpublish: (id: number) => request<Collection>(`/collections/${id}/unpublish`, json("POST")),
  remove: (id: number) => request<void>(`/collections/${id}`, json("DELETE")),
  render: (id: number, body: { style: string; previous_style?: string; seed?: number | null }) =>
    request<RenderResult>(`/collections/${id}/render`, json("POST", { previous_style: "", seed: null, ...body }), LONG_REQUEST_MS),
  cardUrl: (id: number, index: number, version = "") =>
    `/api/collections/${id}/cards/${index}${version ? `?v=${encodeURIComponent(version)}` : ""}`,
  /** 카드 꾸밈 스타일 목록. 맨 앞은 {id:"random", label:"랜덤"}. 못 읽으면 빈 목록. */
  styles: async (): Promise<CardStyle[]> => {
    try {
      const styles = await request<CardStyle[]>("/cards/styles");
      return Array.isArray(styles) ? styles : [];
    } catch {
      return [];
    }
  },
};

/* ───────── 인스타 브랜드 설정 ───────── */

/** 모든 카드뉴스에 공통으로 들어가는 것. 한 벌만 있다. */
export type InstaBrand = {
  handle: string; // "@이름" 형식. 비면 카드에 안 찍힘
  accent: string; // "#RRGGBB"
  default_style: string; // /api/cards/styles의 id (random 제외)
  next_issue: number; // 다음 모음에 붙을 회차
  fixed_hashtags: string[]; // # 없이
  caption_footer: string;
};

export const BRAND_DEFAULTS: InstaBrand = {
  handle: "",
  accent: "#F5BA28",
  default_style: "magazine",
  next_issue: 1,
  fixed_hashtags: [],
  caption_footer: "",
};

export const brandApi = {
  /** 서버가 아직 브랜드 설정을 모르면(404) null. */
  get: async (): Promise<InstaBrand | null> => {
    try {
      return { ...BRAND_DEFAULTS, ...(await request<InstaBrand>("/insta/brand", { cache: "no-store" })) };
    } catch (e) {
      if (isNotFound(e)) return null;
      throw e;
    }
  },
  save: (brand: InstaBrand) => request<InstaBrand>("/insta/brand", json("PUT", brand)),
};

/** 해시태그 글자("#a #b, c")와 목록(["a","b","c"]) 사이 변환. 모음 화면과 브랜드 설정이 같이 쓴다. */
export const hashtagsToText = (tags: string[]) => tags.map((tag) => `#${tag}`).join(" ");
export const textToHashtags = (text: string) => [
  ...new Set(
    text
      .split(/[\s,#]+/)
      .map((tag) => tag.trim())
      .filter(Boolean),
  ),
];
