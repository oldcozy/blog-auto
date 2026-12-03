import { textToHashtags } from "@/lib/api";
import { charCount, type Draft } from "@/lib/collectionDraft";

import type { DraftEditors } from "./useCollectionDraft";

/** 캡션 본문과 해시태그. */
export function CaptionSection({ draft, locked, edit }: { draft: Draft; locked: boolean; edit: DraftEditors }) {
  const hashtagCount = textToHashtags(draft.hashtags).length;
  return (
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
        onChange={(e) => edit.setField("caption")(e.target.value)}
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
        onChange={(e) => edit.setField("hashtags")(e.target.value)}
      />
    </section>
  );
}
