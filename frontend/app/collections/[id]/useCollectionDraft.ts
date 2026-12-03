import type { Dispatch, SetStateAction } from "react";

import type { CollectionCards, CollectionItem } from "@/lib/api";
import {
  withMainPhoto,
  withMenuLabel,
  withMenuPhotoToggled,
  withStoreMoved,
  type Draft,
} from "@/lib/collectionDraft";

/** 편집 도우미: 입력 칸마다 Draft를 바꾸는 함수. 계산은 lib/collectionDraft.ts. */
export function useCollectionDraft(setDraft: Dispatch<SetStateAction<Draft | null>>) {
  const edit = (change: (draft: Draft) => Draft) => setDraft((current) => (current ? change(current) : current));
  const editCards = (change: (cards: CollectionCards) => CollectionCards) =>
    edit((current) => ({ ...current, cards: change(current.cards) }));

  return {
    setField: (field: "title" | "issue" | "caption" | "hashtags") => (value: string) =>
      edit((current) => ({ ...current, [field]: value })),
    setCover: (field: keyof CollectionCards["cover"]) => (value: string) =>
      editCards((cards) => ({ ...cards, cover: { ...cards.cover, [field]: value } })),
    setItemText: (postId: number, field: "line" | "menu") => (value: string) =>
      editCards((cards) => ({
        ...cards,
        items: cards.items.map((item) => (item.post_id === postId ? { ...item, [field]: value } : item)),
      })),
    setOutroShow: (show: boolean) => editCards((cards) => ({ ...cards, outro: { ...cards.outro, show } })),
    setOutroLine: (line: string) => editCards((cards) => ({ ...cards, outro: { ...cards.outro, line } })),
    setPhoto: (postId: number, photoId: number) => edit((current) => withMainPhoto(current, postId, photoId)),
    toggleExtra: (item: CollectionItem, photoId: number) => edit((current) => withMenuPhotoToggled(current, item, photoId)),
    setMenuLabel: (postId: number, index: number) => (value: string) =>
      edit((current) => withMenuLabel(current, postId, index, value)),
    move: (index: number, delta: number) => edit((current) => withStoreMoved(current, index, delta)),
  };
}

export type DraftEditors = ReturnType<typeof useCollectionDraft>;
