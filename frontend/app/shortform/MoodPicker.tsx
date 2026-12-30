import type { ShortformMood } from "@/lib/api";

import css from "./shortform.module.css";

/** 이야기 분위기 두 가지(#180, 서버 shortform/mood.LABELS). */
export const MOODS: { key: ShortformMood; label: string; hint: string }[] = [
  { key: "plain", label: "담백하게", hint: "출처를 찾아 확인한 사실로 설명해요." },
  { key: "absurd", label: "병맛", hint: "말도 안 되는 일을 진지하게 들려주는 지어낸 이야기를 써요. 조사와 사실 확인은 하지 않아요." },
];
export const moodLabel = (mood: ShortformMood) => MOODS.find((m) => m.key === mood)?.label ?? "";

/** 이야기 분위기 고르기: 주제를 적은 다음, 대본을 쓰기 전. id는 한 화면에 하나뿐이게 부르는 쪽이 정한다. */
export function MoodPicker({ id, mood, hints, disabled, onChange }: {
  id: string;
  mood: ShortformMood;
  /** 고른 분위기 아래의 설명을 바꿔 말할 때(써 둔 대본은 조사하지 않는다, #211) */
  hints?: Record<ShortformMood, string>;
  disabled: boolean;
  onChange: (mood: ShortformMood) => void;
}) {
  return (
    <div style={{ marginTop: 16 }}>
      <h3 id={id} style={{ margin: 0 }}>
        이야기 분위기
      </h3>
      <div className={css.chips} role="radiogroup" aria-labelledby={id}>
        {MOODS.map((item) => (
          <button key={item.key} type="button" className="chip" role="radio" aria-checked={mood === item.key} disabled={disabled} onClick={() => onChange(item.key)}>
            {item.label}
          </button>
        ))}
      </div>
      <p className="hint" style={{ margin: 0 }}>
        {hints?.[mood] ?? MOODS.find((item) => item.key === mood)?.hint}
      </p>
    </div>
  );
}
