import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import {
  api,
  brandApi,
  collectionApi,
  isCollectionWorking,
  isConflict,
  isNotFound,
  type CardStyle,
  type Collection,
  type WorkerStatus,
} from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { captionTextOf, draftOf, sameDraft, savePayloadOf, type Draft } from "@/lib/collectionDraft";
import { applyLeft, useLeftEdits } from "@/lib/draft";
import { usePolling } from "@/lib/poll";
import { removeKey, type LeftEdit } from "@/lib/storage";

const REFRESH_MS = 3000;

/** 이 화면에서 연달아 만든 버전 표시(같은 스타일로 몇 번째인지). 새로고침하면 사라진다. */
export type RenderVersion = { style: string; version: number };
export type RenderMode = "variant" | "other";
export type MakeCardsOptions = { style: string; previous_style?: string; mode?: RenderMode };

/** 예전에 이 기기에만 남기던 카드 기록(지금은 서버의 cards_stale·cards_count를 본다). 남은 값은 지운다. */
const legacyRenderKey = (id: number) => `blog-auto:collection-cards:${id}`;
const stepsKey = (id: number) => `blog-auto:insta-steps:${id}`;

const newSeed = () => Math.floor(Math.random() * 1_000_000_000);

/** 카드 스타일 목록과 칩의 처음 선택(브랜드 기본 스타일, 서버가 아직 모르면 랜덤 그대로). */
export function useCardStyles(id: number) {
  const [styles, setStyles] = useState<CardStyle[]>([]);
  const [style, setStyle] = useState("random");
  const [styleTouched, setStyleTouched] = useState(false);
  const [defaultStyle, setDefaultStyle] = useState("");

  useEffect(() => {
    collectionApi.styles().then(setStyles);
    brandApi
      .get()
      .then((brand) => setDefaultStyle(brand?.default_style ?? ""))
      .catch(() => {});
  }, [id]);

  useEffect(() => {
    if (styleTouched || !defaultStyle) return;
    if (styles.some((item) => item.id === defaultStyle)) setStyle(defaultStyle);
  }, [styles, defaultStyle, styleTouched]);

  const pick = (styleId: string) => {
    setStyle(styleId);
    setStyleTouched(true);
  };
  const labelOf = (styleId: string) => styles.find((item) => item.id === styleId)?.label || styleId;
  return { styles, style, pick, labelOf };
}

/** 카드뉴스 하나: 불러오기·다시 읽기(문구를 쓰는 중일 때)·저장·카드 만들기·올림·지우기. */
export function useCollection(id: number) {
  const router = useRouter();
  const [collection, setCollection] = useState<Collection | null>(null);
  const [missing, setMissing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState("");

  const [draft, setDraft] = useState<Draft | null>(null);
  const [original, setOriginal] = useState<Draft | null>(null);
  const dirty = Boolean(draft && original && !sameDraft(draft, original));

  const [rendering, setRendering] = useState(false);
  /** 어느 버튼으로 만드는 중인지(그 버튼에만 '만드는 중' 표시). */
  const [renderMode, setRenderMode] = useState<RenderMode | null>(null);
  const [renderVersion, setRenderVersion] = useState<RenderVersion | null>(null);

  const working = collection ? isCollectionWorking(collection.status) : false;

  // 저장하지 않은 고침은 이 기기에 남긴다(뒤로 가기, 새로고침)
  const stash = useLeftEdits<Draft>({
    scope: "collection",
    id,
    ready: Boolean(collection && collection.can_edit !== false && collection.status === "draft"),
    server: original,
    draft,
    orig: () => original,
    same: sameDraft,
  });

  /** 남겨 둔 고침을 편집 칸에. 지금 고치던 것이 있으면 그것도 남긴다. */
  function resume(item: LeftEdit<Draft>) {
    if (!original) return;
    stash.drop(item);
    if (dirty && draft) stash.keep(draft, original);
    // 가게 순서·사진(items)과 가게 문구(cards)는 짝이라 함께 옮긴다
    setDraft(applyLeft(original, item, [["cards", "items"]]));
  }

  /** 서버에서 받은 모음으로 화면과 편집 내용을 맞춘다. */
  const apply = useCallback((data: Collection) => {
    setCollection(data);
    const fresh = draftOf(data);
    setDraft(fresh);
    setOriginal(fresh);
  }, []);

  useEffect(() => {
    removeKey(legacyRenderKey(id));
  }, [id]);

  // 처음 불러오고, 문구를 쓰는 중이면 끝날 때까지 주기적으로 다시 읽는다
  usePolling(
    async (live) => {
      let data: Collection;
      try {
        data = await collectionApi.get(id);
      } catch (e) {
        if (!live()) return false;
        if (isNotFound(e)) {
          setMissing(true);
          return false;
        }
        setLoadError((e as Error).message);
        throw e;
      }
      const stillWorking = isCollectionWorking(data.status);
      const workerStatus = stillWorking ? await api.workerStatus() : null;
      if (!live()) return false;
      apply(data);
      setWorker(workerStatus);
      setLoadError("");
      setNow(Date.now());
      return stillWorking;
    },
    REFRESH_MS,
    { enabled: collection === null || working, key: id },
  );

  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => setNow(Date.now()), 15000);
    return () => clearInterval(timer);
  }, [working]);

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
    const sent = draft;
    return call(async () => {
      const result = await collectionApi.update(id, savePayloadOf(sent, collection.title), collection.updated_at);
      stash.saved(sent);
      return result;
    });
  }

  async function reload() {
    const fresh = await call(() => collectionApi.get(id));
    if (fresh) setConflict("");
  }

  function discard() {
    if (!window.confirm("고친 내용을 버릴까요?")) return;
    setError("");
    if (original) setDraft(original);
  }

  /** 카드 만들기. 저장 안 한 수정이 있으면 먼저 저장한다. */
  async function makeCards(options: MakeCardsOptions) {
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

  /** 문구 작성 취소(대기·작성 중일 때). */
  async function cancel() {
    await call(() => collectionApi.cancel(id));
  }

  /** AI에게 처음부터 다시 쓰기. 성공하면 true. */
  async function regenerate(): Promise<boolean> {
    if (!collection) return false;
    const done = Boolean(await call(() => collectionApi.regenerate(id, collection.updated_at)));
    if (done) stash.clear(); // 확인 창에서 버리기로 했다
    return done;
  }

  /** 인스타에 올렸다고 표시. 카드가 없으면 서버가 409로 거절한다(문구는 서버 것을 그대로 보여 준다). */
  async function publish() {
    setBusy(true);
    setError("");
    try {
      apply(await collectionApi.publish(id));
      setConflict("");
      // 올림 완료 안내는 화면 위쪽에 보인다(실패한 까닭은 아래 띠)
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (e) {
      setError(isNotFound(e) ? "서버가 아직 올림 완료 표시를 지원하지 않아요. 서버를 새로 올린 뒤 다시 해 주세요." : (e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  /** 올림 취소. 성공하면 true. */
  async function unpublish(): Promise<boolean> {
    return Boolean(await call(() => collectionApi.unpublish(id)));
  }

  async function remove() {
    setBusy(true);
    setError("");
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

  return {
    collection,
    missing,
    loadError,
    worker,
    now,
    busy,
    error,
    conflict,
    working,
    draft,
    setDraft,
    original,
    dirty,
    left: stash.left,
    resume,
    dropLeft: stash.drop,
    rendering,
    renderMode,
    renderVersion,
    save,
    reload,
    discard,
    makeCards,
    writeManually,
    cancel,
    regenerate,
    publish,
    unpublish,
    remove,
    copyMyCaption,
  };
}
