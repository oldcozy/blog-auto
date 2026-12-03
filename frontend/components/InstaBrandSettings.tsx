"use client";

import { useEffect, useState, type FormEvent } from "react";

import {
  BRAND_DEFAULTS,
  brandApi,
  collectionApi,
  hashtagsToText,
  textToHashtags,
  type CardStyle,
  type InstaBrand,
} from "@/lib/api";

import css from "./InstaBrandSettings.module.css";

const PRESETS = [
  { label: "머스터드", value: "#F5BA28" },
  { label: "코랄", value: "#FF8C64" },
  { label: "살구", value: "#FFCC80" },
];
const MAX_FIXED_TAGS = 10;
const HEX = /^#[0-9a-fA-F]{6}$/;

type Form = {
  handle: string; // @ 없이
  accent: string;
  default_style: string;
  next_issue: string;
  fixed_hashtags: string;
  caption_footer: string;
};

const formOf = (brand: InstaBrand): Form => ({
  handle: brand.handle.replace(/^@+/, ""),
  accent: brand.accent.toUpperCase(),
  default_style: brand.default_style,
  next_issue: String(brand.next_issue),
  fixed_hashtags: hashtagsToText(brand.fixed_hashtags),
  caption_footer: brand.caption_footer,
});

/** 계정 이름 칸: 공백과 앞의 @는 빼고 받는다(저장할 때 @를 붙인다). */
const cleanHandle = (value: string) => value.replace(/^@+/, "").replace(/\s+/g, "");

/**
 * 인스타 카드뉴스 공통 설정: 카드에 찍히는 계정 이름, 포인트 색, 회차, 기본 스타일, 캡션에 늘 붙는 해시태그와 문구.
 */
export function InstaBrandSettings() {
  const [form, setForm] = useState<Form | null>(null);
  const [saved, setSaved] = useState<Form | null>(null);
  const [unsupported, setUnsupported] = useState(false);
  const [styles, setStyles] = useState<CardStyle[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  useEffect(() => {
    brandApi
      .get()
      .then((brand) => {
        if (!brand) {
          setUnsupported(true);
          return;
        }
        const loaded = formOf(brand);
        setForm(loaded);
        setSaved(loaded);
      })
      .catch((e: Error) => setError(e.message));
    collectionApi.styles().then((list) => setStyles(list.filter((style) => style.id !== "random")));
  }, []);

  const change = (patch: Partial<Form>) => {
    setForm((current) => (current ? { ...current, ...patch } : current));
    setMessage("");
  };

  const issue = Number(form?.next_issue);
  const issueOk = Number.isInteger(issue) && issue >= 1;
  const accentOk = HEX.test(form?.accent ?? "");
  const tagCount = form ? textToHashtags(form.fixed_hashtags).length : 0;
  const dirty = Boolean(form && saved && JSON.stringify(form) !== JSON.stringify(saved));

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form || !issueOk || !accentOk) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const handle = cleanHandle(form.handle);
      const result = await brandApi.save({
        handle: handle ? `@${handle}` : "",
        accent: form.accent.toUpperCase(),
        default_style: form.default_style,
        next_issue: issue,
        fixed_hashtags: textToHashtags(form.fixed_hashtags).slice(0, MAX_FIXED_TAGS),
        caption_footer: form.caption_footer.trim(),
      });
      const fresh = formOf({ ...BRAND_DEFAULTS, ...result });
      setForm(fresh);
      setSaved(fresh);
      setMessage("저장했어요. 이제부터 만드는 카드와 캡션에 들어가요.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="brand-heading">
      <h2 id="brand-heading">인스타 브랜드</h2>
      <p className="card-sub">
        카드뉴스마다 똑같이 들어가는 것들이에요. 한 번 정해 두면 모든 카드뉴스가 같은 계정, 같은 색으로 묶여 보여요.
      </p>

      {unsupported && <p className="notice warn">서버가 아직 브랜드 설정을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      {!unsupported && !error && !form && <p className="muted">불러오는 중…</p>}

      {form && (
        <form onSubmit={save}>
          <label htmlFor="brand-handle" style={{ marginTop: 0 }}>
            계정 이름
            <span className="hint">카드 구석에 작게 찍혀요. @는 자동으로 붙어요. 비우면 안 찍혀요</span>
          </label>
          <div className={css.prefixInput}>
            <span aria-hidden="true">@</span>
            <input
              id="brand-handle"
              type="text"
              maxLength={39}
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              placeholder="instagram_id"
              value={form.handle}
              disabled={busy}
              onChange={(e) => change({ handle: cleanHandle(e.target.value) })}
            />
          </div>

          <span className="label" id="brand-accent-label">
            포인트 색
            <span className="hint">번호, 밑줄 같은 작은 강조에만 써요. 사진 위에서 잘 보이는 밝은 색이 좋아요</span>
          </span>
          <div className={css.accentRow} role="group" aria-labelledby="brand-accent-label">
            <span className={css.accentDot} style={{ background: accentOk ? form.accent : "transparent" }} aria-hidden="true" />
            <input
              type="color"
              aria-label="색 직접 고르기"
              value={accentOk ? form.accent.toLowerCase() : "#f5ba28"}
              disabled={busy}
              onChange={(e) => change({ accent: e.target.value.toUpperCase() })}
            />
            <code className={css.accentHex}>{form.accent}</code>
          </div>
          <div className="chips">
            {PRESETS.map((preset) => (
              <button
                key={preset.value}
                type="button"
                className="chip"
                aria-pressed={form.accent.toUpperCase() === preset.value}
                disabled={busy}
                onClick={() => change({ accent: preset.value })}
              >
                <span className={`${css.accentDot} small`} style={{ background: preset.value }} aria-hidden="true" />
                {preset.label}
              </button>
            ))}
          </div>

          {styles.length > 0 && (
            <>
              <span className="label" id="brand-style-label">
                기본 카드 스타일
                <span className="hint">카드뉴스 화면에서 처음 골라져 있는 스타일이에요. 그때그때 바꿀 수 있어요</span>
              </span>
              <div className="chips" role="radiogroup" aria-labelledby="brand-style-label">
                {styles.map((style) => (
                  <button
                    key={style.id}
                    type="button"
                    role="radio"
                    className="chip"
                    aria-checked={form.default_style === style.id}
                    disabled={busy}
                    onClick={() => change({ default_style: style.id })}
                  >
                    {style.label}
                  </button>
                ))}
              </div>
            </>
          )}

          <label htmlFor="brand-issue">
            다음 회차 번호
            <span className="hint">새 카드뉴스를 만들 때마다 이 번호가 붙고 1씩 올라가요. 카드에 Vol.처럼 찍혀요</span>
          </label>
          <input
            id="brand-issue"
            type="text"
            inputMode="numeric"
            className="short-input"
            value={form.next_issue}
            disabled={busy}
            aria-invalid={!issueOk || undefined}
            onChange={(e) => change({ next_issue: e.target.value.replace(/[^0-9]/g, "") })}
          />
          {!issueOk && <p className="field-warn">1 이상의 숫자를 넣어 주세요.</p>}

          <label htmlFor="brand-tags">
            고정 해시태그 <span className={`char-count${tagCount > MAX_FIXED_TAGS ? " over" : ""}`}>{tagCount}/{MAX_FIXED_TAGS}개</span>
            <span className="hint">AI가 새로 쓰는 캡션의 해시태그 맨 앞에 붙어요. 계정 이름이나 시리즈 이름처럼 늘 쓰는 것만. 예: #구미맛집지도</span>
          </label>
          <textarea
            id="brand-tags"
            rows={2}
            value={form.fixed_hashtags}
            disabled={busy}
            onChange={(e) => change({ fixed_hashtags: e.target.value })}
          />
          {tagCount > MAX_FIXED_TAGS && <p className="field-warn">{MAX_FIXED_TAGS}개까지만 저장돼요. 앞에서부터 남아요.</p>}

          <label htmlFor="brand-footer">
            캡션 끝 고정 문구
            <span className="hint">AI가 새로 쓰는 캡션 맨 끝에 빈 줄 하나 두고 붙어요. 예: 저장해 두고 하나씩 가 보세요 / 자세한 후기는 블로그에</span>
          </label>
          <textarea
            id="brand-footer"
            rows={3}
            maxLength={500}
            value={form.caption_footer}
            disabled={busy}
            onChange={(e) => change({ caption_footer: e.target.value })}
          />

          {message && (
            <p className="notice ok" role="status" style={{ marginTop: 12 }}>
              {message}
            </p>
          )}
          <div className="actions">
            <button type="submit" className="btn primary grow" disabled={busy || !dirty || !issueOk || !accentOk}>
              {busy ? "저장 중…" : dirty ? "브랜드 저장" : "저장됨"}
            </button>
          </div>
          <p className="muted small" style={{ margin: "8px 0 0" }}>
            이미 만든 카드와 캡션은 그대로예요. 색과 계정 이름은 카드를 다시 만들면, 해시태그와 끝 문구는 문구를 다시 쓰면 들어가요.
          </p>
        </form>
      )}
    </section>
  );
}
