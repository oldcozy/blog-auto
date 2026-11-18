"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { CardDeck } from "@/components/CardDeck";
import { CodexLoginNotice, useCodexLost } from "@/components/CodexLoginNotice";
import { InstaSteps } from "@/components/InstaSteps";
import { WorkerNotice, workerStuck } from "@/components/WorkerNotice";
import {
  api,
  brandApi,
  CARD_LIMITS,
  COLLECTION_STATUS_LABEL,
  collectionApi,
  hashtagsToText,
  isCollectionWorking,
  isConflict,
  isNotFound,
  MAX_MENU_PHOTOS,
  textToHashtags,
  type CardStyle,
  type Collection,
  type CollectionCards,
  type CollectionItem,
  type RenderedCard,
  type WorkerStatus,
} from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { startPolling } from "@/lib/poll";
import { removeKey } from "@/lib/storage";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

const REFRESH_MS = 3000;
const SLOW_MINUTES = 3;

type ItemRef = { post_id: number; photo_id: number | null; extra_photo_ids: number[] };
/** issue는 입력 칸 글자 그대로("" = 회차 없음). */
type Draft = { title: string; issue: string; cards: CollectionCards; caption: string; hashtags: string; items: ItemRef[] };

/** 이 화면에서 연달아 만든 버전 표시(같은 스타일로 몇 번째인지). 새로고침하면 사라진다. */
type RenderVersion = { style: string; version: number };
/** 예전에 이 기기에만 남기던 카드 기록(지금은 서버의 cards_stale·cards_count를 본다). 남은 값은 지운다. */
const legacyRenderKey = (id: number) => `blog-auto:collection-cards:${id}`;
const stepsKey = (id: number) => `blog-auto:insta-steps:${id}`;

const newSeed = () => Math.floor(Math.random() * 1_000_000_000);
const charCount = (text: string) => [...text].length;

/** 사진별 메모를 이름표 기본값으로(앞뒤 공백만 정리). */
const noteOf = (item: CollectionItem, photoId: number) => (item.photos.find((photo) => photo.id === photoId)?.note ?? "").trim();

/** 메뉴 사진 id 목록: 그 글의 사진이고, 메인과 다르고, 겹치지 않게 최대 3장. */
function cleanExtras(item: CollectionItem, ids: number[] | undefined, mainId: number | null): number[] {
  const main = mainId ?? item.photos[0]?.id ?? null;
  const own = new Set(item.photos.map((photo) => photo.id));
  return [...new Set(ids ?? [])].filter((photoId) => own.has(photoId) && photoId !== main).slice(0, MAX_MENU_PHOTOS);
}

/** 서버 cards(처음엔 {})를 가게 순서에 맞춘 빈틈없는 모양으로. 이름표는 메뉴 사진 수에 맞추고, 없으면 사진별 메모로 채운다. */
function normalizeCards(collection: Collection): CollectionCards {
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

const draftOf = (collection: Collection): Draft => ({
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

const sameDraft = (a: Draft, b: Draft) => JSON.stringify(a) === JSON.stringify(b);

/** 회차 입력 칸 → 서버 값. 비었거나 1 미만이면 null(회차 없음). */
const issueValue = (text: string) => {
  const n = Number(text);
  return text.trim() && Number.isInteger(n) && n >= 1 ? n : null;
};

/** 카드 그림에 영향을 주는 것(문구, 이름표, 가게 순서, 메인·메뉴 사진, 회차). 저장 안 한 수정이 카드에 닿는지 볼 때만 쓴다. */
const signatureOf = (draft: Draft) => JSON.stringify({ cards: draft.cards, items: draft.items, issue: issueValue(draft.issue) });

/**
 * 서버에 있는 카드(cards_count장). 장수는 서버가 센 값만 쓰고 지금 가게 수로 짐작하지 않는다(BACKLOG C2).
 * 종류(표지·가게·마무리)는 칸 이름표에만 쓴다: 0번은 표지, 가게 수 뒤는 마무리.
 */
function serverCards(collection: Collection): RenderedCard[] | null {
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

const captionTextOf = (draft: Draft) => {
  const tags = hashtagsToText(textToHashtags(draft.hashtags));
  return [draft.caption.trim(), tags].filter(Boolean).join("\n\n");
};

/** 주소에서 시/군/구/동 정도만(카드의 동네 표시와 비슷하게). */
function neighborhood(address: string): string {
  const parts = address
    .split(/\s+/)
    .filter((part) => /(시|군|구|동|읍|면|가)$/.test(part) && !/(도|특별시|광역시|특별자치시)$/.test(part));
  return parts.slice(0, 2).join(" ");
}

/** 문구 확인 → 카드 만들기 → 인스타에 올림 중 지금 어디인지(글 화면의 단계 표시와 같은 모양). at: 0~2 */
function Flow({ at }: { at: number }) {
  const labels = ["문구 확인", "카드 만들기", "인스타에 올림"];
  return (
    <ol className="flow" aria-label="진행 단계">
      {labels.map((label, index) => (
        <li key={label} data-state={index < at ? "done" : index === at ? "now" : "todo"} aria-current={index === at ? "step" : undefined}>
          {label}
        </li>
      ))}
    </ol>
  );
}

function CountField({
  id,
  label,
  hint,
  value,
  max,
  placeholder,
  disabled,
  onChange,
}: {
  id: string;
  label: string;
  hint?: string;
  value: string;
  max: number;
  placeholder?: string;
  disabled?: boolean;
  onChange: (value: string) => void;
}) {
  const n = charCount(value);
  const over = n > max;
  return (
    <div className="count-field">
      <label htmlFor={id} className="count-label">
        <span>
          {label}
          {hint && <span className="hint">{hint}</span>}
        </span>
        <span className={`char-count${over ? " over" : ""}`} aria-label={`${n}자, 기준 ${max}자`}>
          {n}/{max}
        </span>
      </label>
      <input
        id={id}
        type="text"
        maxLength={80}
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        aria-invalid={over || undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {over && <p className="field-warn">{max}자가 넘으면 카드에서 글씨가 작아지거나 잘릴 수 있어요.</p>}
    </div>
  );
}

/** 가게 카드 사진 고르기: 메인 사진 한 장(카드 바탕) + 메뉴 사진 최대 3장(고른 순서대로 작은 사진으로 들어감). */
function PhotoChoice({
  item,
  selected,
  extras,
  disabled,
  onSelect,
  onToggleExtra,
}: {
  item: CollectionItem;
  selected: number | null;
  extras: number[];
  disabled: boolean;
  onSelect: (photoId: number) => void;
  onToggleExtra: (photoId: number) => void;
}) {
  const current = selected ?? item.photos[0]?.id;
  if (item.photos.length <= 1) return null;
  const name = item.store_name || item.place;
  const full = extras.length >= MAX_MENU_PHOTOS;
  return (
    <>
      <span className="photo-pick-label" id={`main-photo-${item.post_id}`}>
        메인 사진 <span className="hint">카드 전체에 꽉 차게 깔려요. 가게 분위기나 대표 메뉴가 잘 보이는 사진으로</span>
      </span>
      <div className="photo-strip" role="radiogroup" aria-labelledby={`main-photo-${item.post_id}`}>
        {item.photos.map((photo, index) => (
          <button
            key={photo.id}
            type="button"
            role="radio"
            aria-checked={photo.id === current}
            aria-label={`${name} 사진 ${index + 1}`}
            disabled={disabled}
            onClick={() => onSelect(photo.id)}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={photo.url} alt="" loading="lazy" />
          </button>
        ))}
      </div>

      <span className="photo-pick-label" id={`menu-photo-${item.post_id}`}>
        메뉴 사진 <span className="char-count">{extras.length}/{MAX_MENU_PHOTOS}</span>
        <span className="hint">선택. 누른 순서대로 카드에 작게 들어가요. 다시 누르면 빠져요</span>
      </span>
      <div className="photo-strip" role="group" aria-labelledby={`menu-photo-${item.post_id}`}>
        {item.photos.map((photo, index) => {
          const isMain = photo.id === current;
          const order = extras.indexOf(photo.id);
          const picked = order >= 0;
          return (
            <button
              key={photo.id}
              type="button"
              className={isMain ? "is-main" : undefined}
              aria-pressed={picked}
              aria-label={`${name} 사진 ${index + 1}${isMain ? " (메인 사진)" : picked ? ` (메뉴 ${order + 1}번)` : ""}`}
              disabled={disabled || isMain || (!picked && full)}
              onClick={() => onToggleExtra(photo.id)}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={photo.url} alt="" loading="lazy" />
              {picked && <span className="pick-no">{order + 1}</span>}
              {isMain && <span className="pick-tag">메인</span>}
            </button>
          );
        })}
      </div>
    </>
  );
}

export default function CollectionPage() {
  const router = useRouter();
  const id = Number(useParams<{ id: string }>().id);

  const [collection, setCollection] = useState<Collection | null>(null);
  const [missing, setMissing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState("");
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [confirmingRegenerate, setConfirmingRegenerate] = useState(false);
  const [confirmingUnpublish, setConfirmingUnpublish] = useState(false);

  const [draft, setDraft] = useState<Draft | null>(null);
  const [original, setOriginal] = useState<Draft | null>(null);
  const dirty = Boolean(draft && original && !sameDraft(draft, original));

  // 카드 만들기
  const [styles, setStyles] = useState<CardStyle[]>([]);
  const [style, setStyle] = useState("random");
  const [styleTouched, setStyleTouched] = useState(false);
  const [defaultStyle, setDefaultStyle] = useState("");
  const [rendering, setRendering] = useState(false);
  /** 어느 버튼으로 만드는 중인지(그 버튼에만 '만드는 중' 표시). */
  const [renderMode, setRenderMode] = useState<"variant" | "other" | null>(null);
  const [renderVersion, setRenderVersion] = useState<RenderVersion | null>(null);

  const working = collection ? isCollectionWorking(collection.status) : false;
  const codexLost = useCodexLost();

  /** 서버에서 받은 모음으로 화면과 편집 내용을 맞춘다. */
  const apply = useCallback((data: Collection) => {
    setCollection(data);
    const fresh = draftOf(data);
    setDraft(fresh);
    setOriginal(fresh);
  }, []);

  useEffect(() => {
    removeKey(legacyRenderKey(id));
    collectionApi.styles().then(setStyles);
    // 스타일 칩의 처음 선택은 브랜드 기본 스타일(서버가 아직 모르면 랜덤 그대로)
    brandApi
      .get()
      .then((brand) => setDefaultStyle(brand?.default_style ?? ""))
      .catch(() => {});
  }, [id]);

  useEffect(() => {
    if (styleTouched || !defaultStyle) return;
    if (styles.some((item) => item.id === defaultStyle)) setStyle(defaultStyle);
  }, [styles, defaultStyle, styleTouched]);

  // 처음 불러오고, 문구를 쓰는 중이면 끝날 때까지 주기적으로 다시 읽는다
  useEffect(() => {
    if (collection !== null && !working) return;
    let cancelled = false;
    const stop = startPolling(async () => {
      let data: Collection;
      try {
        data = await collectionApi.get(id);
      } catch (e) {
        if (cancelled) return false;
        if (isNotFound(e)) {
          setMissing(true);
          return false;
        }
        setLoadError((e as Error).message);
        throw e;
      }
      const stillWorking = isCollectionWorking(data.status);
      const workerStatus = stillWorking ? await api.workerStatus() : null;
      if (cancelled) return false;
      apply(data);
      setWorker(workerStatus);
      setLoadError("");
      setNow(Date.now());
      return stillWorking;
    }, REFRESH_MS);
    return () => {
      cancelled = true;
      stop();
    };
    // '쓰는 중인지'가 바뀔 때만 다시 시작한다
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, working]);

  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => setNow(Date.now()), 15000);
    return () => clearInterval(timer);
  }, [working]);

  useLeaveGuard(dirty, "저장하지 않은 수정이 있어요. 나가면 고친 내용이 사라져요. 나갈까요?");

  /** 서버 작업을 실행하고 결과로 화면을 갱신한다. 실패하면 null. 409면 새로 불러오기 안내. */
  async function call(action: () => Promise<Collection>): Promise<Collection | null> {
    setBusy(true);
    setError("");
    try {
      const result = await action();
      apply(result);
      setConflict("");
      return result;
    } catch (e) {
      if (isConflict(e)) setConflict((e as Error).message);
      else setError((e as Error).message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function save(): Promise<Collection | null> {
    if (!draft || !collection) return null;
    return call(() =>
      collectionApi.update(
        id,
        {
          title: draft.title.trim() || collection.title,
          issue: issueValue(draft.issue),
          // 메뉴 사진이 없는 가게는 이름표 필드를 빼서 보낸다
          cards: {
            ...draft.cards,
            items: draft.cards.items.map(({ menu_labels, ...rest }) =>
              menu_labels && menu_labels.length > 0 ? { ...rest, menu_labels } : rest,
            ),
          },
          caption: draft.caption,
          hashtags: textToHashtags(draft.hashtags),
          items: draft.items,
        },
        collection.updated_at,
      ),
    );
  }

  async function reload() {
    const fresh = await call(() => collectionApi.get(id));
    if (fresh) setConflict("");
  }

  function discard() {
    if (!window.confirm("고친 내용을 버릴까요?")) return;
    if (original) setDraft(original);
  }

  /** 카드 만들기. 저장 안 한 수정이 있으면 먼저 저장한다. */
  async function makeCards(options: { style: string; previous_style?: string; mode?: "variant" | "other" }) {
    let base = collection;
    if (dirty) base = await save();
    if (!base) return;
    setRendering(true);
    setRenderMode(options.mode ?? null);
    setError("");
    try {
      // seed는 매번 새로 뽑는다: 같은 스타일이어도 배치·꾸밈이 다른 버전이 나온다
      const result = await collectionApi.render(id, { style: options.style, previous_style: options.previous_style ?? "", seed: newSeed() });
      setRenderVersion((current) => ({
        style: result.style,
        version: current && current.style === result.style ? current.version + 1 : 1,
      }));
      // 카드 장수·예전 카드 여부(cards_count, cards_stale)는 서버가 정한다. 다시 읽어 화면을 맞춘다
      try {
        apply(await collectionApi.get(id));
      } catch {
        setError("카드는 만들었지만 화면을 새로 고치지 못했어요. 새로고침해 주세요.");
      }
    } catch (e) {
      setError(isNotFound(e) ? "서버가 아직 카드 만들기를 지원하지 않아요." : (e as Error).message);
    } finally {
      setRendering(false);
      setRenderMode(null);
    }
  }

  /** AI 없이 직접 쓰기(BACKLOG C3): 대기·작성 중·실패 모음을 초안으로 바꿔 문구를 직접 채운다. */
  async function writeManually() {
    await call(() => collectionApi.manual(id));
  }

  async function regenerate() {
    if (!collection) return;
    const done = await call(() => collectionApi.regenerate(id, collection.updated_at));
    if (done) setConfirmingRegenerate(false);
  }

  /** 인스타에 올렸다고 표시. 카드가 없으면 서버가 409로 거절한다(문구는 서버 것을 그대로 보여 준다). */
  async function publish() {
    setBusy(true);
    setError("");
    try {
      apply(await collectionApi.publish(id));
      setConflict("");
    } catch (e) {
      setError(isNotFound(e) ? "서버가 아직 올림 완료 표시를 지원하지 않아요. 서버를 새로 올린 뒤 다시 해 주세요." : (e as Error).message);
    } finally {
      setBusy(false);
      // 결과(올림 완료 안내나 오류)는 화면 위쪽에 보인다
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }

  async function unpublish() {
    if (await call(() => collectionApi.unpublish(id))) setConfirmingUnpublish(false);
  }

  async function remove() {
    setBusy(true);
    try {
      await collectionApi.remove(id);
      removeKey(legacyRenderKey(id));
      removeKey(stepsKey(id));
      router.push("/collections");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  async function copyMyCaption() {
    if (!draft) return;
    try {
      await copyText(captionTextOf(draft));
      setError("");
    } catch {
      setError("복사하지 못했어요. 글자를 길게 눌러 직접 복사해 주세요.");
    }
  }

  // ───── 편집 도우미 ─────
  const editCards = (change: (cards: CollectionCards) => CollectionCards) =>
    setDraft((current) => (current ? { ...current, cards: change(current.cards) } : current));
  const setCover = (field: keyof CollectionCards["cover"]) => (value: string) =>
    editCards((cards) => ({ ...cards, cover: { ...cards.cover, [field]: value } }));
  const setItemText = (postId: number, field: "line" | "menu") => (value: string) =>
    editCards((cards) => ({
      ...cards,
      items: cards.items.map((item) => (item.post_id === postId ? { ...item, [field]: value } : item)),
    }));
  /** 한 가게의 메뉴 사진 목록과 이름표를 함께 바꾼다(둘은 같은 순서로 짝을 이룬다). */
  const editExtras = (
    postId: number,
    change: (ref: ItemRef, labels: string[]) => { ref: ItemRef; labels: string[] },
  ) =>
    setDraft((current) => {
      if (!current) return current;
      const ref = current.items.find((item) => item.post_id === postId);
      const words = current.cards.items.find((item) => item.post_id === postId);
      if (!ref || !words) return current;
      const next = change(ref, words.menu_labels ?? []);
      return {
        ...current,
        items: current.items.map((item) => (item.post_id === postId ? next.ref : item)),
        cards: {
          ...current.cards,
          items: current.cards.items.map((item) => (item.post_id === postId ? { ...item, menu_labels: next.labels } : item)),
        },
      };
    });
  /** 메인 사진을 바꾼다. 그 사진이 메뉴 사진에 있었으면 메뉴 사진에서 뺀다. */
  const setPhoto = (postId: number, photoId: number) =>
    editExtras(postId, (ref, labels) => {
      const keep = ref.extra_photo_ids.map((id, index) => ({ id, label: labels[index] ?? "" })).filter((entry) => entry.id !== photoId);
      return {
        ref: { ...ref, photo_id: photoId, extra_photo_ids: keep.map((entry) => entry.id) },
        labels: keep.map((entry) => entry.label),
      };
    });
  /** 메뉴 사진 넣기/빼기. 넣을 때 이름표는 그 사진의 사진별 메모로 채운다. */
  const toggleExtra = (item: CollectionItem, photoId: number) =>
    editExtras(item.post_id, (ref, labels) => {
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
  const setMenuLabel = (postId: number, index: number) => (value: string) =>
    editExtras(postId, (ref, labels) => ({ ref, labels: labels.map((label, i) => (i === index ? value : label)) }));
  function move(index: number, delta: number) {
    setDraft((current) => {
      if (!current) return current;
      const target = index + delta;
      if (target < 0 || target >= current.items.length) return current;
      const items = [...current.items];
      [items[index], items[target]] = [items[target], items[index]];
      const order = items.map((item) => item.post_id);
      const cardItems = [...current.cards.items].sort((a, b) => order.indexOf(a.post_id) - order.indexOf(b.post_id));
      return { ...current, items, cards: { ...current.cards, items: cardItems } };
    });
  }

  if (missing) {
    return (
      <main>
        <Link href="/collections" className="back">
          카드뉴스
        </Link>
        <p className="notice warn">이 카드뉴스를 찾을 수 없어요. 지워졌거나 서버가 아직 카드뉴스 기능을 지원하지 않아요.</p>
      </main>
    );
  }

  if (!collection || !draft) {
    return (
      <main>
        <Link href="/collections" className="back">
          카드뉴스
        </Link>
        {loadError ? <p className="notice error">{loadError} 다시 시도하는 중…</p> : <p className="muted">불러오는 중…</p>}
      </main>
    );
  }

  // 다른 사람 카드뉴스: 보기와 카드 저장·캡션 복사만
  const readOnly = collection.can_edit === false;
  const isDraft = collection.status === "draft" && !readOnly; // 고칠 수 있는 완성 상태
  const isPublished = collection.status === "published";
  const ready = collection.status === "draft" || isPublished; // 문구가 있어 카드와 올리기 순서를 보여 줄 수 있음
  const info = new Map(collection.items.map((item) => [item.post_id, item]));
  const minutes = Math.max(0, Math.floor((now - Date.parse(collection.updated_at)) / 60000));
  const slow = minutes >= SLOW_MINUTES;
  const stuck = workerStuck(worker);
  const locked = busy || rendering;

  // 보여줄 카드: 서버가 알려 준 장수(cards_count)만큼. 어느 기기에서 만들었든 같다(BACKLOG C1·C2)
  const shownCards = serverCards(collection);
  // 예전 카드: 서버 판단(저장된 내용 기준) + 아직 저장하지 않은 수정이 카드에 닿는 경우
  const unsavedCardChange = Boolean(original) && signatureOf(draft) !== signatureOf(original!);
  const stale = Boolean(shownCards) && !isPublished && (Boolean(collection.cards_stale) || unsavedCardChange);
  // 서명 없이 예전에 만든 카드: 바뀐 내용인지 서버도 모른다
  const unsigned = Boolean(shownCards) && !collection.cards_signed;
  const cardsReady = Boolean(shownCards?.length) && !stale;
  const flowAt = isPublished ? 2 : cardsReady ? 1 : 0;
  const captionText = captionTextOf(draft);
  const hashtagCount = textToHashtags(draft.hashtags).length;
  const lastStyle = collection.card_style;
  // '같은 스타일로 새로 만들기'의 대상: 칩에서 고른 스타일, 랜덤이면 지금 카드의 스타일
  const variantStyle = style !== "random" ? style : lastStyle && lastStyle !== "random" ? lastStyle : "";
  const sameAsShown = Boolean(variantStyle) && variantStyle === lastStyle;
  const styleLabel = (styleId: string) =>
    styles.find((item) => item.id === styleId)?.label || styleId;
  const variantName = `‘${styleLabel(variantStyle)}’`;
  const variantText = !variantStyle
    ? { main: "같은 스타일로 새로 만들기", sub: "위에서 스타일을 하나 고르면 쓸 수 있어요" }
    : !sameAsShown
      ? { main: `${variantName} 스타일로 만들기`, sub: "고른 스타일로 카드를 새로 만들어요" }
      : stale
        ? { main: "카드 다시 만들기", sub: `바꾼 내용을 넣어 ${variantName} 스타일로 새로 만들어요` }
        : { main: "같은 스타일로 새로 만들기", sub: `${variantName} 큰 틀은 그대로, 사진 배치와 꾸밈만 바꿔요` };

  return (
    <main>
      <Link href="/collections" className="back">
        {readOnly ? "다른 사람 카드뉴스" : "카드뉴스"}
      </Link>
      <div className="status-strip">
        <span className={`badge ${collection.status === "draft" ? "approved" : collection.status}`}>
          {COLLECTION_STATUS_LABEL[collection.status]}
        </span>
        {ready && <Flow at={flowAt} />}
        {collection.issue ? <span>Vol.{collection.issue}</span> : null}
        <span>가게 {collection.items.length}곳</span>
        {isDraft && dirty && <span>저장 안 됨</span>}
      </div>
      {!isDraft && <h1 style={{ margin: "0 0 12px" }}>{collection.title}</h1>}
      {readOnly && (
        <p className="notice" role="note">
          {collection.owner?.display_name ? `${collection.owner.display_name}님이 만든 카드뉴스예요.` : "다른 사람이 만든 카드뉴스예요."}{" "}
          보기와 카드 저장, 캡션 복사만 할 수 있어요.
        </p>
      )}

      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}

      {conflict && (
        <div className="notice warn" role="alert">
          <p>{conflict}</p>
          <p style={{ marginTop: 4 }}>새로 불러오면 여기서 고친 내용은 사라져요. 캡션이 아깝다면 먼저 복사해 두세요.</p>
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={busy} onClick={reload}>
              새로 불러오기
            </button>
            <button type="button" className="btn grow" onClick={copyMyCaption}>
              내 캡션 복사
            </button>
          </div>
        </div>
      )}

      {!readOnly && <CodexLoginNotice login={codexLost} />}

      {working && (
        <section className="card" aria-live="polite">
          <h2>{collection.status === "queued" ? "차례를 기다리고 있어요" : "AI가 카드 문구와 캡션을 쓰고 있어요"}</h2>
          <p className="card-sub">
            보통 1분 안에 끝나요. 이 화면은 자동으로 바뀌니 다른 일을 하다 와도 돼요.{" "}
            <b>{minutes < 1 ? "방금 시작" : `${minutes}분째`}</b>
          </p>
          {collection.status === "queued" && collection.error && (
            <p className="notice warn">문구 쓰기가 잠시 멈춰 있어요: {collection.error}</p>
          )}
          {loadError && (
            <p className="muted small" role="status">
              연결이 잠깐 끊겼어요. 다시 연결하는 중…
            </p>
          )}
          <WorkerNotice worker={worker} />
          {slow && !stuck && <p className="notice warn">평소보다 오래 걸려요. 조금 더 기다리거나 취소할 수 있어요.</p>}
          {!readOnly && (slow || stuck || codexLost || (collection.status === "queued" && collection.error)) && (
            <>
              <div className="actions" style={{ marginBottom: 4 }}>
                <button className="btn primary grow" disabled={busy} onClick={writeManually}>
                  AI 없이 직접 쓰기
                </button>
                <button className="btn grow" disabled={busy} onClick={() => call(() => collectionApi.cancel(id))}>
                  작성 취소
                </button>
              </div>
              <p className="muted small" style={{ marginBottom: 12 }}>
                {collection.cards?.items?.length
                  ? "지금 문구를 그대로 두고 바로 고칠 수 있게 해요."
                  : "빈 문구로 시작해요. 가게 이름·동네·별점은 글에 적은 값이 카드에 들어가요."}
              </p>
            </>
          )}
          <ol className="store-chips">
            {collection.items.map((item) => (
              <li key={item.post_id}>
                {item.photos[0] && (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={item.photos[0].url} alt="" />
                )}
                <span>{item.store_name || item.place}</span>
              </li>
            ))}
          </ol>
        </section>
      )}

      {collection.status === "failed" && (
        <section className="card">
          <h2>카드 문구를 만들지 못했어요</h2>
          <p className="notice error">{collection.error || "알 수 없는 이유로 멈췄어요."}</p>
          {!readOnly && (
            <div className="actions">
              <button className="btn primary grow" disabled={busy} onClick={() => call(() => collectionApi.regenerate(id, collection.updated_at))}>
                다시 시도
              </button>
              <button className="btn grow" disabled={busy} onClick={writeManually}>
                AI 없이 직접 쓰기
              </button>
            </div>
          )}
        </section>
      )}

      {isPublished && !readOnly && (
        <div className="notice ok">
          <p>
            인스타에 올린 카드뉴스예요. 문구 고치기와 카드 다시 만들기는 잠겨 있어요. 카드 저장·공유와 캡션 복사는 아래에서 그대로 할 수 있어요.
          </p>
          {confirmingUnpublish ? (
            <>
              <p style={{ marginTop: 6 }}>
                우리 앱에서만 &quot;완성&quot;으로 돌아가 다시 고칠 수 있어요. 인스타에 올린 게시물은 그대로 있으니 필요하면 인스타에서 직접 지워 주세요.
              </p>
              <div className="actions">
                <button type="button" className="btn primary grow" disabled={busy} onClick={unpublish}>
                  올리기 전으로 되돌리기
                </button>
                <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirmingUnpublish(false)}>
                  그대로 두기
                </button>
              </div>
            </>
          ) : (
            <div className="actions">
              <button type="button" className="btn grow" disabled={busy} onClick={() => setConfirmingUnpublish(true)}>
                올림 취소
              </button>
            </div>
          )}
        </div>
      )}

      {ready && (
        <>
          {/* ───── 카드 ───── */}
          <section className="card" aria-labelledby="cards-heading">
            <div className="card-head">
              <h2 id="cards-heading">카드</h2>
              {shownCards && collection.card_style && (
                <span className="muted small">
                  {styleLabel(collection.card_style)}
                  {renderVersion && renderVersion.style === collection.card_style ? (
                    <span className="version-tag">버전 {renderVersion.version}</span>
                  ) : null}
                </span>
              )}
            </div>
            {shownCards ? (
              <>
                {stale && (
                  <p className="notice warn" role="status">
                    카드를 만든 뒤 문구나 순서, 사진, 회차, 가게 정보가 바뀌었어요. 카드를 다시 만들어 주세요.
                  </p>
                )}
                {unsigned && !stale && !readOnly && !isPublished && (
                  <p className="muted small" style={{ margin: "0 0 8px" }}>
                    예전에 만든 카드라 그 뒤에 바뀐 내용이 들어 있는지 알 수 없어요. 다시 만들면 정확해요.
                  </p>
                )}
                <CardDeck cards={shownCards} stale={stale} />
              </>
            ) : readOnly ? (
              <p className="card-sub" style={{ marginBottom: 0 }}>
                아직 카드를 만들지 않았어요.
              </p>
            ) : (
              <p className="card-sub">
                아래 문구를 확인하고 카드를 만들어요. 표지 1장, 가게마다 1장{draft.cards.outro.show ? ", 마무리 1장" : ""}으로 모두{" "}
                {1 + draft.items.length + (draft.cards.outro.show ? 1 : 0)}장이에요.
              </p>
            )}

            {isDraft && styles.length > 0 && (
              <>
                <span className="label" id="card-style-label">
                  꾸밈 스타일
                  <span className="hint">처음엔 <Link href="/collections/settings">카드뉴스 설정</Link>에서 정한 기본 스타일이 골라져 있어요. 랜덤이면 만들 때마다 다른 모양이 나와요. 스타일이 마음에 들면 아래 버튼으로 같은 스타일의 다른 버전을 볼 수 있어요.</span>
                </span>
                <div className="chips" role="radiogroup" aria-labelledby="card-style-label">
                  {styles.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      role="radio"
                      className="chip"
                      aria-checked={style === item.id}
                      disabled={locked}
                      onClick={() => {
                        setStyle(item.id);
                        setStyleTouched(true);
                      }}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              </>
            )}
            {readOnly ? null : isPublished ? (
              <p className="muted small" style={{ margin: "8px 0 0" }}>
                올림 완료라 카드 다시 만들기가 잠겨 있어요. 바꾸려면 위에서 올림 취소를 먼저 눌러 주세요.
              </p>
            ) : !shownCards ? (
              <div className="actions">
                <button type="button" className="btn primary grow" disabled={locked} onClick={() => makeCards({ style })}>
                  {rendering ? "카드 만드는 중… (몇 초 걸려요)" : "카드 만들기"}
                </button>
              </div>
            ) : (
              <>
                {/* 같은 스타일 새 버전: 스타일은 그대로, 무작위 값(seed)만 바꿔 배치·꾸밈을 새로 뽑는다 */}
                <button
                  type="button"
                  className="btn primary variant-btn"
                  disabled={locked || !variantStyle}
                  onClick={() => makeCards({ style: variantStyle, mode: "variant" })}
                >
                  <span className="variant-main">
                    <span aria-hidden="true">↻</span>{" "}
                    {renderMode === "variant" ? "카드 만드는 중… (몇 초 걸려요)" : variantText.main}
                  </span>
                  <span className="variant-sub">{variantText.sub}</span>
                </button>
                <div className="actions" style={{ marginTop: 8 }}>
                  <button
                    type="button"
                    className="btn soft grow"
                    disabled={locked}
                    onClick={() => makeCards({ style: "random", previous_style: lastStyle, mode: "other" })}
                  >
                    {renderMode === "other" ? "만드는 중…" : "다른 스타일로 다시 만들기"}
                  </button>
                </div>
              </>
            )}
            {isDraft && dirty && (
              <p className="muted small" style={{ margin: "8px 0 0" }}>
                저장하지 않은 수정은 카드를 만들 때 먼저 저장돼요.
              </p>
            )}
          </section>

          {isPublished && !readOnly && (
            <section className="card" aria-labelledby="locked-heading">
              <h2 id="locked-heading">문구와 캡션 고치기</h2>
              <p className="card-sub" style={{ marginBottom: 0 }}>
                올림 완료라 잠겨 있어요. 고치려면 위에서 올림 취소를 누르면 다시 고칠 수 있어요.
              </p>
            </section>
          )}

          {isDraft && (
            <>
              {/* ───── 카드 문구 ───── */}
              <section className="card" aria-labelledby="words-heading">
                <h2 id="words-heading">카드 문구</h2>
                <p className="card-sub">
                  AI가 메모와 글에서 뽑은 문구예요. 짧을수록 카드에서 잘 읽혀요. 가게 이름, 별점, 동네는 글에 적은 그대로 들어가요.
                </p>

                <label htmlFor="col-title" style={{ marginTop: 0 }}>
                  주제
                  <span className="hint">카드뉴스 목록에 보이는 이름이에요. 표지 문구는 바로 아래에서 따로 고쳐요.</span>
                </label>
                <input
                  id="col-title"
                  type="text"
                  maxLength={100}
                  value={draft.title}
                  disabled={locked}
                  onChange={(e) => setDraft({ ...draft, title: e.target.value })}
                />

                <h3 className="words-sub">
                  <span className="page-no">01</span> 표지
                </h3>
                <label htmlFor="col-issue" style={{ marginTop: 12 }}>
                  회차 번호
                  <span className="hint">카드에 Vol.처럼 찍혀요. 비우면 안 찍혀요. 새 카드뉴스는 <Link href="/collections/settings">카드뉴스 설정</Link>의 다음 회차 번호로 자동으로 붙어요</span>
                </label>
                <input
                  id="col-issue"
                  type="text"
                  inputMode="numeric"
                  className="short-input"
                  placeholder="없음"
                  value={draft.issue}
                  disabled={locked}
                  onChange={(e) => setDraft({ ...draft, issue: e.target.value.replace(/[^0-9]/g, "").replace(/^0+/, "") })}
                />
                <CountField
                  id="cover-kicker"
                  label="머리말"
                  hint="작은 글씨. 지역이나 분위기. 예: 구미 송정동"
                  value={draft.cards.cover.kicker}
                  max={CARD_LIMITS.kicker}
                  disabled={locked}
                  onChange={setCover("kicker")}
                />
                <CountField
                  id="cover-title"
                  label="큰 제목"
                  hint="한눈에 무슨 카드뉴스인지. 예: 디저트 맛집 3곳"
                  value={draft.cards.cover.title}
                  max={CARD_LIMITS.title}
                  disabled={locked}
                  onChange={setCover("title")}
                />
                <CountField
                  id="cover-subtitle"
                  label="작은 제목"
                  hint="선택. 비워 두면 안 나와요"
                  value={draft.cards.cover.subtitle}
                  max={CARD_LIMITS.subtitle}
                  disabled={locked}
                  onChange={setCover("subtitle")}
                />

                <h3 className="words-sub">가게 카드</h3>
                <p className="muted small" style={{ margin: 0 }}>
                  화살표로 순서를 바꿔요. 가게마다 메인 사진 1장과, 원하면 메뉴 사진을 3장까지 골라요.
                </p>
                <ol className="store-list">
                  {draft.items.map((ref, index) => {
                    const item = info.get(ref.post_id);
                    const words = draft.cards.items.find((entry) => entry.post_id === ref.post_id) ?? { line: "", menu: "", menu_labels: [] as string[] };
                    if (!item) return null;
                    const name = item.store_name || item.place;
                    const area = neighborhood(item.store_address);
                    return (
                      <li key={ref.post_id} className="store-item">
                        <div className="store-head">
                          <span className="page-no">{String(index + 2).padStart(2, "0")}</span>
                          <div className="store-name">
                            <strong>{name}</strong>
                            <span className="muted small">
                              {[area, item.rating_taste > 0 ? `맛 ${"★".repeat(item.rating_taste)}` : ""].filter(Boolean).join(" · ") ||
                                "동네·별점 없음"}
                            </span>
                          </div>
                          <div className="move-btns">
                            <button
                              type="button"
                              className="btn small"
                              disabled={locked || index === 0}
                              onClick={() => move(index, -1)}
                              aria-label={`${name} 앞으로`}
                            >
                              ↑
                            </button>
                            <button
                              type="button"
                              className="btn small"
                              disabled={locked || index === draft.items.length - 1}
                              onClick={() => move(index, 1)}
                              aria-label={`${name} 뒤로`}
                            >
                              ↓
                            </button>
                          </div>
                        </div>
                        <PhotoChoice
                          item={item}
                          selected={ref.photo_id}
                          extras={ref.extra_photo_ids}
                          disabled={locked}
                          onSelect={(photoId) => setPhoto(ref.post_id, photoId)}
                          onToggleExtra={(photoId) => toggleExtra(item, photoId)}
                        />
                        {ref.extra_photo_ids.map((photoId, labelIndex) => {
                          const photo = item.photos.find((entry) => entry.id === photoId);
                          return (
                            <div key={photoId} className="menu-label-row">
                              {photo && (
                                // eslint-disable-next-line @next/next/no-img-element
                                <img src={photo.url} alt="" loading="lazy" />
                              )}
                              <CountField
                                id={`menu-label-${ref.post_id}-${labelIndex}`}
                                label={`메뉴 ${labelIndex + 1} 이름`}
                                hint={labelIndex === 0 ? "사진 옆에 붙는 짧은 이름. 사진별 메모로 미리 채웠어요" : undefined}
                                value={words.menu_labels?.[labelIndex] ?? ""}
                                max={CARD_LIMITS.menu_label}
                                placeholder="예: 앙버터"
                                disabled={locked}
                                onChange={setMenuLabel(ref.post_id, labelIndex)}
                              />
                            </div>
                          );
                        })}
                        <CountField
                          id={`line-${ref.post_id}`}
                          label="한 줄"
                          hint="이 가게를 고른 이유. 예: 앙버터는 따로 주문 필수"
                          value={words.line}
                          max={CARD_LIMITS.line}
                          disabled={locked}
                          onChange={setItemText(ref.post_id, "line")}
                        />
                        <CountField
                          id={`menu-${ref.post_id}`}
                          label="추천 메뉴"
                          hint="가운뎃점(·)으로 나눠요. 예: 고구마 · 앙버터"
                          value={words.menu}
                          max={CARD_LIMITS.menu}
                          disabled={locked}
                          onChange={setItemText(ref.post_id, "menu")}
                        />
                        <Link href={`/posts/${ref.post_id}`} className="muted small store-link">
                          이 가게 글 보기
                        </Link>
                      </li>
                    );
                  })}
                </ol>

                <h3 className="words-sub">
                  <span className="page-no">{String(draft.items.length + 2).padStart(2, "0")}</span> 마무리
                </h3>
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={draft.cards.outro.show}
                    disabled={locked}
                    onChange={(e) => editCards((cards) => ({ ...cards, outro: { ...cards.outro, show: e.target.checked } }))}
                  />
                  마무리 카드 넣기 <span className="hint">한 줄과 가게 목록이 들어가요</span>
                </label>
                {draft.cards.outro.show && (
                  <CountField
                    id="outro-line"
                    label="마무리 한 줄"
                    hint="예: 자세한 후기는 블로그에서"
                    value={draft.cards.outro.line}
                    max={CARD_LIMITS.outro}
                    disabled={locked}
                    onChange={(value) => editCards((cards) => ({ ...cards, outro: { ...cards.outro, line: value } }))}
                  />
                )}
              </section>

              {/* ───── 캡션 ───── */}
              <section className="card" aria-labelledby="caption-heading">
                <h2 id="caption-heading">캡션</h2>
                <label htmlFor="caption" style={{ marginTop: 0 }}>
                  본문 <span className="char-count">{charCount(draft.caption)}/2200</span>
                  <span className="hint">첫 줄이 피드에 먼저 보여요. 첫 줄을 궁금하게 쓰면 더 눌러 봐요.</span>
                </label>
                <textarea
                  id="caption"
                  rows={9}
                  maxLength={2200}
                  value={draft.caption}
                  disabled={locked}
                  onChange={(e) => setDraft({ ...draft, caption: e.target.value })}
                />
                <label htmlFor="hashtags">
                  해시태그 <span className={`char-count${hashtagCount > 15 ? " over" : ""}`}>{hashtagCount}개</span>
                  <span className="hint">띄어 쓰거나 쉼표로 나눠요. 동네+종류(예: #구미디저트) 위주로 5~15개가 알맞아요.</span>
                </label>
                <textarea
                  id="hashtags"
                  rows={3}
                  value={draft.hashtags}
                  disabled={locked}
                  onChange={(e) => setDraft({ ...draft, hashtags: e.target.value })}
                />
              </section>
            </>
          )}

          <InstaSteps
            collectionId={id}
            cards={shownCards}
            stale={stale}
            captionText={captionText}
            unsaved={dirty}
            published={isPublished}
            busy={locked}
            onPublish={publish}
            readOnly={readOnly}
          />

          {isDraft && (
            /* ───── 다시 쓰기 ───── */
            <section className="card" aria-labelledby="regen-heading">
              <h2 id="regen-heading">AI에게 처음부터 다시 쓰기</h2>
              <p className="card-sub">카드 문구와 캡션, 해시태그를 AI가 새로 써요. 가게 순서와 고른 사진은 그대로예요.</p>
              {confirmingRegenerate ? (
                <div className="confirm" role="alert">
                  <p>지금 문구와 캡션은 사라지고 되돌릴 수 없어요.{dirty ? " 저장하지 않은 수정도 사라져요." : ""}</p>
                  <div className="actions">
                    <button className="btn danger solid grow" disabled={busy} onClick={regenerate}>
                      다시 쓰기
                    </button>
                    <button className="btn grow" disabled={busy} onClick={() => setConfirmingRegenerate(false)}>
                      그만두기
                    </button>
                  </div>
                </div>
              ) : (
                <div className="actions" style={{ marginTop: 0 }}>
                  <button className="btn grow" disabled={locked} onClick={() => setConfirmingRegenerate(true)}>
                    다시 쓰기
                  </button>
                </div>
              )}
            </section>
          )}
        </>
      )}

      {!readOnly && collection.status !== "generating" && (
        <div style={{ marginTop: 24 }}>
          {confirmingDelete ? (
            <div className="confirm" role="alert">
              <p>이 카드뉴스와 만든 카드를 지워요. 묶었던 글은 그대로 남아요.</p>
              <div className="actions">
                <button className="btn danger solid grow" disabled={busy} onClick={remove}>
                  삭제하기
                </button>
                <button className="btn grow" disabled={busy} onClick={() => setConfirmingDelete(false)}>
                  그만두기
                </button>
              </div>
            </div>
          ) : (
            <button type="button" className="link-btn danger" disabled={locked} onClick={() => setConfirmingDelete(true)}>
              이 카드뉴스 삭제
            </button>
          )}
        </div>
      )}

      {/* 주요 동작: 휴대폰에서 아래에 붙는다 */}
      {isDraft && dirty && (
        <div className="dock">
          <button className="btn" disabled={locked} onClick={discard}>
            버리기
          </button>
          <button className="btn primary" disabled={locked} onClick={() => save()}>
            {busy ? "저장 중…" : "저장"}
          </button>
        </div>
      )}
      {isDraft && !dirty && (
        <div className="dock">
          {cardsReady ? (
            <>
              <a className="btn" href="#insta-steps">
                올리는 순서
              </a>
              <button className="btn primary" disabled={locked} onClick={publish}>
                인스타에 올렸어요
              </button>
            </>
          ) : (
            <button
              className="btn primary"
              disabled={locked}
              onClick={() => (shownCards && variantStyle ? makeCards({ style: variantStyle, mode: "variant" }) : makeCards({ style }))}
            >
              {rendering ? "카드 만드는 중…" : shownCards ? "카드 다시 만들기" : "카드 만들기"}
            </button>
          )}
        </div>
      )}
    </main>
  );
}
