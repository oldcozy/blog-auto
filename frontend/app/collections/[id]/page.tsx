"use client";

import Link from "next/link";
import { useParams } from "next/navigation";

import { CodexLoginNotice, useCodexLost } from "@/components/CodexLoginNotice";
import { InstaSteps } from "@/components/InstaSteps";
import { ConflictNote, DockBar } from "@/components/ui/DockBar";
import { COLLECTION_STATUS_LABEL } from "@/lib/api";
import { captionTextOf, sameDraft, serverCards, signatureOf, type Draft } from "@/lib/collectionDraft";
import { LeftEdits } from "@/lib/draft";
import { useLeaveGuard } from "@/lib/useLeaveGuard";

import { CaptionSection } from "./CaptionSection";
import { CardsSection, variantStyleOf } from "./CardsSection";
import { DeleteSection, RegenerateSection } from "./ConfirmSections";
import { EditorDock } from "./EditorDock";
import { PublishedNotice } from "./PublishedNotice";
import { useCardStyles, useCollection } from "./useCollection";
import { useCollectionDraft } from "./useCollectionDraft";
import { WordsSection } from "./WordsSection";
import { FailedPanel, WorkingPanel } from "./WorkingPanel";

/** 남겨 둔 것에서 내가 고친 칸의 글(복사해 쓸 수 있게). */
function leftFields(value: Draft, orig: Draft): [string, string][] {
  const lines = (...parts: (string | undefined)[]) => parts.filter(Boolean).join("\n");
  const stores = (draft: Draft) => draft.cards.items.map((item) => lines(item.line, item.menu, ...(item.menu_labels ?? [])));
  const rows: [string, unknown, unknown, () => string][] = [
    ["회차 번호", value.issue, orig.issue, () => value.issue || "없음"],
    [
      "표지",
      value.cards.cover,
      orig.cards.cover,
      () => lines(value.cards.cover.kicker, value.cards.cover.title, value.cards.cover.subtitle),
    ],
    ["가게 문구", stores(value), stores(orig), () => stores(value).join("\n\n")],
    ["마무리", value.cards.outro, orig.cards.outro, () => (value.cards.outro.show ? value.cards.outro.line : "마무리 카드 끔")],
    ["캡션", value.caption, orig.caption, () => value.caption],
    ["해시태그", value.hashtags, orig.hashtags, () => value.hashtags],
    ["가게 순서·사진", value.items, orig.items, () => "바꿨어요"],
  ];
  return rows.filter(([, a, b]) => JSON.stringify(a) !== JSON.stringify(b)).map(([label, , , text]) => [label, text()]);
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

export default function CollectionPage() {
  const id = Number(useParams<{ id: string }>().id);
  const state = useCollection(id);
  const { collection, draft, original, dirty, busy, rendering } = state;
  const cardStyles = useCardStyles(id);
  const edit = useCollectionDraft(state.setDraft);
  const codexLost = useCodexLost();

  useLeaveGuard(dirty, "저장하지 않은 수정이 있어요. 나가도 이 기기에 임시로 남아서 다음에 이어서 고칠 수 있어요. 나갈까요?");

  if (state.missing) {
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
        {state.loadError ? <p className="notice error">{state.loadError} 다시 시도하는 중…</p> : <p className="muted">불러오는 중…</p>}
      </main>
    );
  }

  // 다른 사람 카드뉴스: 보기와 카드 저장·캡션 복사만
  const readOnly = collection.can_edit === false;
  const isDraft = collection.status === "draft" && !readOnly; // 고칠 수 있는 완성 상태
  const isPublished = collection.status === "published";
  const ready = collection.status === "draft" || isPublished; // 문구가 있어 카드와 올리기 순서를 보여 줄 수 있음
  const locked = busy || rendering;

  // 보여줄 카드: 서버가 알려 준 장수(cards_count)만큼. 어느 기기에서 만들었든 같다(BACKLOG C1·C2)
  const shownCards = serverCards(collection);
  // 예전 카드: 서버 판단(저장된 내용 기준) + 아직 저장하지 않은 수정이 카드에 닿는 경우
  const unsavedCardChange = Boolean(original) && signatureOf(draft) !== signatureOf(original!);
  const stale = Boolean(shownCards) && !isPublished && (Boolean(collection.cards_stale) || unsavedCardChange);
  const cardsReady = Boolean(shownCards?.length) && !stale;
  const flowAt = isPublished ? 2 : cardsReady ? 1 : 0;
  const variantStyle = variantStyleOf(cardStyles.style, collection.card_style);
  // 실패한 까닭은 아래 띠에(#237). 누른 버튼이 어디든 스크롤 없이 보인다
  const dockError = state.error || (state.conflict && <ConflictNote message={state.conflict} />);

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

      {state.conflict && (
        <div className="notice warn">
          <p>{state.conflict}</p>
          <p style={{ marginTop: 4 }}>새로 불러오면 여기서 고친 내용은 사라져요. 캡션이 아깝다면 먼저 복사해 두세요.</p>
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={busy} onClick={state.reload}>
              새로 불러오기
            </button>
            <button type="button" className="btn grow" onClick={state.copyMyCaption}>
              내 캡션 복사
            </button>
          </div>
        </div>
      )}

      {isDraft && original && (
        <LeftEdits
          items={state.left}
          server={original}
          same={sameDraft}
          fields={leftFields}
          onResume={state.resume}
          onDrop={state.dropLeft}
          disabled={locked}
        />
      )}

      {!readOnly && <CodexLoginNotice login={codexLost} />}

      {state.working && (
        <WorkingPanel
          collection={collection}
          worker={state.worker}
          now={state.now}
          loadError={state.loadError}
          readOnly={readOnly}
          codexLost={Boolean(codexLost)}
          busy={busy}
          onWriteManually={state.writeManually}
          onCancel={state.cancel}
        />
      )}

      {collection.status === "failed" && (
        <FailedPanel
          collection={collection}
          readOnly={readOnly}
          busy={busy}
          onRetry={state.regenerate}
          onWriteManually={state.writeManually}
        />
      )}

      {isPublished && !readOnly && <PublishedNotice busy={busy} onUnpublish={state.unpublish} />}

      {ready && (
        <>
          <CardsSection
            collection={collection}
            cards={shownCards}
            stale={stale}
            readOnly={readOnly}
            isDraft={isDraft}
            isPublished={isPublished}
            dirty={dirty}
            locked={locked}
            plannedCount={1 + draft.items.length + (draft.cards.outro.show ? 1 : 0)}
            outroShown={draft.cards.outro.show}
            styles={cardStyles.styles}
            style={cardStyles.style}
            onPickStyle={cardStyles.pick}
            styleLabel={cardStyles.labelOf}
            rendering={rendering}
            renderMode={state.renderMode}
            renderVersion={state.renderVersion}
            onMakeCards={state.makeCards}
          />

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
              <WordsSection draft={draft} items={collection.items} locked={locked} edit={edit} />
              <CaptionSection draft={draft} locked={locked} edit={edit} />
            </>
          )}

          <InstaSteps
            collectionId={id}
            cards={shownCards}
            stale={stale}
            captionText={captionTextOf(draft)}
            unsaved={dirty}
            published={isPublished}
            busy={locked}
            onPublish={state.publish}
            readOnly={readOnly}
          />

          {isDraft && <RegenerateSection dirty={dirty} busy={busy} locked={locked} onRegenerate={state.regenerate} />}
        </>
      )}

      {!readOnly && collection.status !== "generating" && <DeleteSection busy={busy} locked={locked} onRemove={state.remove} />}

      {!isDraft && <DockBar error={dockError} />}

      {isDraft && (
        <EditorDock
          error={dockError}
          dirty={dirty}
          busy={busy}
          locked={locked}
          rendering={rendering}
          hasCards={Boolean(shownCards)}
          cardsReady={cardsReady}
          onDiscard={state.discard}
          onSave={() => state.save()}
          onMakeCards={() =>
            shownCards && variantStyle
              ? state.makeCards({ style: variantStyle, mode: "variant" })
              : state.makeCards({ style: cardStyles.style })
          }
          onPublish={state.publish}
        />
      )}
    </main>
  );
}
