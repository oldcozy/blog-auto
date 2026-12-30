import { SHORTFORM_LIMITS, type ShortformMood } from "@/lib/api";
import { DraftNotice, type Draft } from "@/lib/draft";

import { MoodPicker } from "./MoodPicker";
import type { PasteCheck } from "./pasteText";

const HINTS: Record<ShortformMood, string> = {
  plain: "조사는 하지 않아요. 대본에 쓴 숫자와 이름을 직접 확인한 뒤 승인해요.",
  absurd: "지어낸 이야기예요. 사실 확인은 하지 않고, 실제 사람 이름은 쓸 수 없어요.",
};

/** 써 둔 대본을 붙여 넣는 칸(#211): 새 숏폼과 대본 확인의 더보기가 같이 쓴다. 글자 수를 넘겨도 자르지 않고 어느 줄인지 알린다. */
export function PasteFields({ id, script, title, mood, check, disabled, onMood }: {
  id: string;
  script: Draft;
  title: Draft;
  mood: ShortformMood;
  check: PasteCheck;
  disabled: boolean;
  onMood: (mood: ShortformMood) => void;
}) {
  const [low, high] = SHORTFORM_LIMITS.pasteLines[mood];
  return (
    <>
      <label htmlFor={id}>써 둔 대본</label>
      <p className="hint" id={`${id}-hint`} style={{ margin: "0 0 6px" }}>
        한 줄이 장면 하나예요. {low}~{high}줄, 한 줄에 {SHORTFORM_LIMITS.textMax}자까지 넣을 수 있어요.
      </p>
      <textarea id={id} rows={10} placeholder="대본을 붙여 넣어 주세요" aria-describedby={`${id}-hint`} disabled={disabled} {...script.input} />
      <DraftNotice draft={script} />
      <div role="status">
        {check.count > 0 && (
          <p className="hint" style={{ margin: "6px 0 0" }}>
            <span className={`badge ${check.problems.length ? "draft" : "published"}`}>
              {check.problems.length ? "" : "✓ "}장면 {check.count}개
            </span>{" "}
            약 {check.time}
            {check.tooLong && ` · ${SHORTFORM_LIMITS.secondsMax}초보다 길어요. 그대로 만들 수 있지만 줄이면 더 좋아요.`}
          </p>
        )}
        {check.problems.length > 0 && (
          <div className="notice warn" style={{ margin: "8px 0 0" }}>
            {check.problems.map((problem) => (
              <div key={problem}>{problem}</div>
            ))}
          </div>
        )}
      </div>
      <div style={{ marginTop: 16 }}>
        <label htmlFor={`${id}-title`}>제목(선택)</label>
        <input id={`${id}-title`} type="text" placeholder="비워 두면 첫 줄을 제목으로 써요" disabled={disabled} {...title.input} />
        <DraftNotice draft={title} />
      </div>
      <MoodPicker id={`${id}-mood`} mood={mood} hints={HINTS} disabled={disabled} onChange={onMood} />
    </>
  );
}
