import Link from "next/link";

import { CARD_LIMITS, type CollectionItem } from "@/lib/api";
import type { Draft } from "@/lib/collectionDraft";

import { CountField } from "./CountField";
import { StoreEditor } from "./StoreEditor";
import type { DraftEditors } from "./useCollectionDraft";
import css from "./editor.module.css";

/** 표지: 회차, 머리말, 큰 제목, 작은 제목. */
function CoverFields({ draft, locked, edit }: { draft: Draft; locked: boolean; edit: DraftEditors }) {
  return (
    <>
      <h3 className={css.wordsSub}>
        <span className={css.pageNo}>01</span> 표지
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
        onChange={(e) => edit.setField("issue")(e.target.value.replace(/[^0-9]/g, "").replace(/^0+/, ""))}
      />
      <CountField
        id="cover-kicker"
        label="머리말"
        hint="작은 글씨. 지역이나 분위기. 예: 구미 송정동"
        value={draft.cards.cover.kicker}
        max={CARD_LIMITS.kicker}
        disabled={locked}
        onChange={edit.setCover("kicker")}
      />
      <CountField
        id="cover-title"
        label="큰 제목"
        hint="한눈에 무슨 카드뉴스인지. 예: 디저트 맛집 3곳"
        value={draft.cards.cover.title}
        max={CARD_LIMITS.title}
        disabled={locked}
        onChange={edit.setCover("title")}
      />
      <CountField
        id="cover-subtitle"
        label="작은 제목"
        hint="선택. 비워 두면 안 나와요"
        value={draft.cards.cover.subtitle}
        max={CARD_LIMITS.subtitle}
        disabled={locked}
        onChange={edit.setCover("subtitle")}
      />
    </>
  );
}

/** 마무리: 넣을지, 한 줄. */
function OutroFields({ draft, locked, edit }: { draft: Draft; locked: boolean; edit: DraftEditors }) {
  return (
    <>
      <h3 className={css.wordsSub}>
        <span className={css.pageNo}>{String(draft.items.length + 2).padStart(2, "0")}</span> 마무리
      </h3>
      <label className="check-row">
        <input
          type="checkbox"
          checked={draft.cards.outro.show}
          disabled={locked}
          onChange={(e) => edit.setOutroShow(e.target.checked)}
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
          onChange={edit.setOutroLine}
        />
      )}
    </>
  );
}

/** 카드 문구: 주제, 표지, 가게 카드(순서·사진·문구), 마무리. */
export function WordsSection({
  draft,
  items,
  locked,
  edit,
}: {
  draft: Draft;
  items: CollectionItem[];
  locked: boolean;
  edit: DraftEditors;
}) {
  const info = new Map(items.map((item) => [item.post_id, item]));
  return (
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
        onChange={(e) => edit.setField("title")(e.target.value)}
      />

      <CoverFields draft={draft} locked={locked} edit={edit} />

      <h3 className={css.wordsSub}>가게 카드</h3>
      <p className="muted small" style={{ margin: 0 }}>
        화살표로 순서를 바꿔요. 가게마다 메인 사진 1장과, 원하면 메뉴 사진을 3장까지 골라요.
      </p>
      <ol className={css.storeList}>
        {draft.items.map((itemRef, index) => {
          const item = info.get(itemRef.post_id);
          const words = draft.cards.items.find((entry) => entry.post_id === itemRef.post_id) ?? { line: "", menu: "", menu_labels: [] as string[] };
          if (!item) return null;
          return (
            <StoreEditor
              key={itemRef.post_id}
              item={item}
              itemRef={itemRef}
              words={words}
              index={index}
              count={draft.items.length}
              locked={locked}
              edit={edit}
            />
          );
        })}
      </ol>

      <OutroFields draft={draft} locked={locked} edit={edit} />
    </section>
  );
}
