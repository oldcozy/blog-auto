"use client";

import { CLIP_COLORS, CLIP_EFFECT_TOGGLES, CLIP_PRESETS, clipPresetEffects, type ClipEffects } from "@/lib/api";

/**
 * 편집 효과(docs/tasks/clips.md '편집 효과'): 강도 묶음 하나를 고르고, 필요하면 '자세히'에서 효과를 하나씩 끄고 켠다.
 * 묶음을 바꾸면 효과별 값은 그 묶음 기본으로 돌아간다(색감은 그대로).
 */
export function EffectsPanel({
  value,
  disabled,
  onChange,
}: {
  value: ClipEffects;
  disabled: boolean;
  onChange: (next: ClipEffects) => void;
}) {
  const preset = CLIP_PRESETS.find((p) => p.key === value.preset);
  return (
    <section className="card" aria-labelledby="effects-heading">
      <h2 id="effects-heading">편집 효과</h2>
      <div className="chips" role="radiogroup" aria-labelledby="effects-heading" style={{ marginTop: 0 }}>
        {CLIP_PRESETS.map((item) => (
          <button
            key={item.key}
            type="button"
            role="radio"
            className="chip"
            aria-checked={value.preset === item.key}
            disabled={disabled}
            onClick={() => onChange({ ...clipPresetEffects(item.key), color: value.color })}
          >
            {item.label}
          </button>
        ))}
      </div>
      {preset && <p className="hint" style={{ marginTop: 8 }}>{preset.summary}</p>}

      <label htmlFor="clip-color">색감</label>
      <select
        id="clip-color"
        value={value.color}
        disabled={disabled}
        onChange={(e) => onChange({ ...value, color: e.target.value as ClipEffects["color"] })}
      >
        {CLIP_COLORS.map((item) => (
          <option key={item.key} value={item.key}>
            {item.label}
          </option>
        ))}
      </select>

      {value.preset !== "off" && (
        <details className="fold">
          <summary>자세히</summary>
          <div style={{ display: "grid", gap: 10, marginTop: 8 }}>
            {CLIP_EFFECT_TOGGLES.map((item) => (
              <label key={item.key} style={{ display: "flex", gap: 10, alignItems: "flex-start", margin: 0 }}>
                <input
                  type="checkbox"
                  checked={value[item.key]}
                  disabled={disabled}
                  onChange={(e) => onChange({ ...value, [item.key]: e.target.checked })}
                  style={{ width: "auto", marginTop: 4 }}
                />
                <span>
                  {item.label}
                  <span className="hint">{item.summary}</span>
                </span>
              </label>
            ))}
          </div>
        </details>
      )}
    </section>
  );
}
