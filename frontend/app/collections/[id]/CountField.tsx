import { charCount } from "@/lib/collectionDraft";

import css from "./editor.module.css";

/** 글자 수를 세는 한 줄 입력 칸. 기준을 넘으면 경고만 하고 막지는 않는다. */
export function CountField({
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
    <div className={css.countField}>
      <label htmlFor={id} className={css.countLabel}>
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
