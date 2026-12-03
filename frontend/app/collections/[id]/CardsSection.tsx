import Link from "next/link";

import { CardDeck } from "@/components/CardDeck";
import type { CardStyle, Collection, RenderedCard } from "@/lib/api";

import type { MakeCardsOptions, RenderMode, RenderVersion } from "./useCollection";
import css from "./editor.module.css";

/** '같은 스타일로 새로 만들기'의 대상: 칩에서 고른 스타일, 랜덤이면 지금 카드의 스타일(없으면 ""). */
export function variantStyleOf(style: string, lastStyle: string | null | undefined): string {
  return style !== "random" ? style : lastStyle && lastStyle !== "random" ? lastStyle : "";
}

/** 카드 미리보기, 꾸밈 스타일 칩, 카드 만들기 버튼. */
export function CardsSection({
  collection,
  cards,
  stale,
  readOnly,
  isDraft,
  isPublished,
  dirty,
  locked,
  plannedCount,
  outroShown,
  styles,
  style,
  onPickStyle,
  styleLabel,
  rendering,
  renderMode,
  renderVersion,
  onMakeCards,
}: {
  collection: Collection;
  cards: RenderedCard[] | null;
  stale: boolean;
  readOnly: boolean;
  isDraft: boolean;
  isPublished: boolean;
  dirty: boolean;
  locked: boolean;
  /** 지금 문구로 만들면 나올 장수(안내 문구용) */
  plannedCount: number;
  outroShown: boolean;
  styles: CardStyle[];
  style: string;
  onPickStyle: (styleId: string) => void;
  styleLabel: (styleId: string) => string;
  rendering: boolean;
  renderMode: RenderMode | null;
  renderVersion: RenderVersion | null;
  onMakeCards: (options: MakeCardsOptions) => void;
}) {
  // 서명 없이 예전에 만든 카드: 바뀐 내용인지 서버도 모른다
  const unsigned = Boolean(cards) && !collection.cards_signed;
  const lastStyle = collection.card_style;
  const variantStyle = variantStyleOf(style, lastStyle);
  const sameAsShown = Boolean(variantStyle) && variantStyle === lastStyle;
  const variantName = `‘${styleLabel(variantStyle)}’`;
  const variantText = !variantStyle
    ? { main: "같은 스타일로 새로 만들기", sub: "위에서 스타일을 하나 고르면 쓸 수 있어요" }
    : !sameAsShown
      ? { main: `${variantName} 스타일로 만들기`, sub: "고른 스타일로 카드를 새로 만들어요" }
      : stale
        ? { main: "카드 다시 만들기", sub: `바꾼 내용을 넣어 ${variantName} 스타일로 새로 만들어요` }
        : { main: "같은 스타일로 새로 만들기", sub: `${variantName} 큰 틀은 그대로, 사진 배치와 꾸밈만 바꿔요` };

  return (
    <section className="card" aria-labelledby="cards-heading">
      <div className="card-head">
        <h2 id="cards-heading">카드</h2>
        {cards && collection.card_style && (
          <span className="muted small">
            {styleLabel(collection.card_style)}
            {renderVersion && renderVersion.style === collection.card_style ? (
              <span className={css.versionTag}>버전 {renderVersion.version}</span>
            ) : null}
          </span>
        )}
      </div>
      {cards ? (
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
          <CardDeck cards={cards} stale={stale} />
        </>
      ) : readOnly ? (
        <p className="card-sub" style={{ marginBottom: 0 }}>
          아직 카드를 만들지 않았어요.
        </p>
      ) : (
        <p className="card-sub">
          아래 문구를 확인하고 카드를 만들어요. 표지 1장, 가게마다 1장{outroShown ? ", 마무리 1장" : ""}으로 모두{" "}
          {plannedCount}장이에요.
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
                onClick={() => onPickStyle(item.id)}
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
      ) : !cards ? (
        <div className="actions">
          <button type="button" className="btn primary grow" disabled={locked} onClick={() => onMakeCards({ style })}>
            {rendering ? "카드 만드는 중… (몇 초 걸려요)" : "카드 만들기"}
          </button>
        </div>
      ) : (
        <>
          {/* 같은 스타일 새 버전: 스타일은 그대로, 무작위 값(seed)만 바꿔 배치·꾸밈을 새로 뽑는다 */}
          <button
            type="button"
            className={`btn primary ${css.variantBtn}`}
            disabled={locked || !variantStyle}
            onClick={() => onMakeCards({ style: variantStyle, mode: "variant" })}
          >
            <span className={css.variantMain}>
              <span aria-hidden="true">↻</span>{" "}
              {renderMode === "variant" ? "카드 만드는 중… (몇 초 걸려요)" : variantText.main}
            </span>
            <span className={css.variantSub}>{variantText.sub}</span>
          </button>
          <div className="actions" style={{ marginTop: 8 }}>
            <button
              type="button"
              className="btn soft grow"
              disabled={locked}
              onClick={() => onMakeCards({ style: "random", previous_style: lastStyle, mode: "other" })}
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
  );
}
