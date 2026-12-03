import Link from "next/link";

import { CARD_LIMITS, MAX_MENU_PHOTOS, type CollectionItem } from "@/lib/api";
import type { Draft, ItemRef } from "@/lib/collectionDraft";

import { CountField } from "./CountField";
import type { DraftEditors } from "./useCollectionDraft";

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

/** 가게 카드 하나: 순서 바꾸기, 메인·메뉴 사진, 메뉴 이름표, 한 줄, 추천 메뉴. */
export function StoreEditor({
  item,
  itemRef,
  words,
  index,
  count,
  locked,
  edit,
}: {
  item: CollectionItem;
  itemRef: ItemRef;
  words: Draft["cards"]["items"][number] | { line: string; menu: string; menu_labels: string[] };
  index: number;
  count: number;
  locked: boolean;
  edit: DraftEditors;
}) {
  const name = item.store_name || item.place;
  const area = item.area ?? ""; // 카드에 찍히는 동네(서버가 계산)
  return (
    <li className="store-item">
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
            onClick={() => edit.move(index, -1)}
            aria-label={`${name} 앞으로`}
          >
            ↑
          </button>
          <button
            type="button"
            className="btn small"
            disabled={locked || index === count - 1}
            onClick={() => edit.move(index, 1)}
            aria-label={`${name} 뒤로`}
          >
            ↓
          </button>
        </div>
      </div>
      <PhotoChoice
        item={item}
        selected={itemRef.photo_id}
        extras={itemRef.extra_photo_ids}
        disabled={locked}
        onSelect={(photoId) => edit.setPhoto(itemRef.post_id, photoId)}
        onToggleExtra={(photoId) => edit.toggleExtra(item, photoId)}
      />
      {itemRef.extra_photo_ids.map((photoId, labelIndex) => {
        const photo = item.photos.find((entry) => entry.id === photoId);
        return (
          <div key={photoId} className="menu-label-row">
            {photo && (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={photo.url} alt="" loading="lazy" />
            )}
            <CountField
              id={`menu-label-${itemRef.post_id}-${labelIndex}`}
              label={`메뉴 ${labelIndex + 1} 이름`}
              hint={labelIndex === 0 ? "사진 옆에 붙는 짧은 이름. 사진별 메모로 미리 채웠어요" : undefined}
              value={words.menu_labels?.[labelIndex] ?? ""}
              max={CARD_LIMITS.menu_label}
              placeholder="예: 앙버터"
              disabled={locked}
              onChange={edit.setMenuLabel(itemRef.post_id, labelIndex)}
            />
          </div>
        );
      })}
      <CountField
        id={`line-${itemRef.post_id}`}
        label="한 줄"
        hint="이 가게를 고른 이유. 예: 앙버터는 따로 주문 필수"
        value={words.line}
        max={CARD_LIMITS.line}
        disabled={locked}
        onChange={edit.setItemText(itemRef.post_id, "line")}
      />
      <CountField
        id={`menu-${itemRef.post_id}`}
        label="추천 메뉴"
        hint="가운뎃점(·)으로 나눠요. 예: 고구마 · 앙버터"
        value={words.menu}
        max={CARD_LIMITS.menu}
        disabled={locked}
        onChange={edit.setItemText(itemRef.post_id, "menu")}
      />
      <Link href={`/posts/${itemRef.post_id}`} className="muted small store-link">
        이 가게 글 보기
      </Link>
    </li>
  );
}
