"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";

import {
  TRIAL_CATEGORY_LABEL,
  TRIAL_REFRESH_MIN,
  isConflict,
  normalizeTrialRules,
  trialApi,
  type Trial,
  type TrialCategory,
  type TrialRules,
  type TrialSettings,
} from "@/lib/api";

import styles from "./Trials.module.css";

export type ToolPanel = "" | "add" | "settings";

const REFRESH_CHOICES = [30, 60, 120, 180, 360, 720, 1440];

/**
 * 1차의 "지금 새로 고침"과 자동 갱신 설정. 무신사는 서버가 읽지 않기로 해서(2차) 지금은 쓸 출처가 없어 화면에서 숨긴다.
 * 쓸 출처가 생기면 true로 바꾸면 다시 보인다.
 */
const SHOW_AUTO_REFRESH = false;

const minutesLabel = (minutes: number) =>
  minutes % 60 === 0 ? `${minutes / 60}시간마다` : minutes > 60 ? `${Math.floor(minutes / 60)}시간 ${minutes % 60}분마다` : `${minutes}분마다`;

const timeLabel = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

type Props = {
  panel: ToolPanel;
  onPanel: (panel: ToolPanel) => void;
  settings: TrialSettings | null;
  onSettings: (settings: TrialSettings) => void;
  onAdded: (trial: Trial) => void;
  /** 새 항목이 생겼거나 규칙이 바뀌어 분류를 다시 받아야 할 때 목록을 다시 읽는다. */
  onRefreshed: () => void;
  /** 지금 목록에서 지울 수 있는(신청 전) 체험단 수. 0이면 비우기 버튼을 숨긴다. */
  clearableCount: number;
};

/** 체험단 화면 위쪽 도구: 목록 가져오기(북마크), 링크로 추가, 규칙 설정. */
export function TrialTools({ panel, onPanel, settings, onSettings, onAdded, onRefreshed, clearableCount }: Props) {
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [clearMessage, setClearMessage] = useState("");

  /** 가져온 목록 비우기: 신청 전 체험단만 지우고 신청 기록은 남긴다. 지운 뒤 다시 가져오면 새로 들어온다. */
  async function clearList() {
    setClearing(true);
    setClearMessage("");
    try {
      const result = await trialApi.clearTrials();
      setClearMessage(`신청 전 체험단 ${result.deleted}개를 지웠어요. 신청 기록은 그대로예요.`);
      setConfirmClear(false);
      onRefreshed();
    } catch (e) {
      setClearMessage((e as Error).message);
    } finally {
      setClearing(false);
    }
  }

  const [refreshing, setRefreshing] = useState(false);
  const [refreshResult, setRefreshResult] = useState<{ added: number; error: string } | null>(null);

  async function refresh() {
    setRefreshing(true);
    setRefreshResult(null);
    try {
      const result = await trialApi.refreshTrials();
      setRefreshResult(result);
      if (result.added > 0) onRefreshed();
      // 마지막 갱신 시각과 오류 문구를 다시 읽는다
      trialApi.getTrialSettings().then(onSettings, () => undefined);
    } catch (e) {
      setRefreshResult({ added: 0, error: (e as Error).message });
    } finally {
      setRefreshing(false);
    }
  }

  const toggle = (next: ToolPanel) => onPanel(panel === next ? "" : next);
  const lastError = refreshResult ? refreshResult.error : settings?.last_refresh_error ?? "";

  return (
    <>
      <div className={styles.tools}>
        <Link href="/trials/import" className="btn small">
          목록 가져오기
        </Link>
        <button type="button" className="btn small" aria-expanded={panel === "add"} onClick={() => toggle("add")}>
          + 링크로 추가
        </button>
        {SHOW_AUTO_REFRESH && (
          <button type="button" className="btn small" disabled={refreshing} onClick={refresh}>
            {refreshing ? "확인하는 중…" : "지금 새로 고침"}
          </button>
        )}
        <button type="button" className="btn small" aria-expanded={panel === "settings"} onClick={() => toggle("settings")}>
          규칙 설정
        </button>
        {clearableCount > 0 && (
          <button type="button" className="btn small" disabled={clearing} onClick={() => setConfirmClear(true)}>
            가져온 목록 비우기
          </button>
        )}
      </div>

      {confirmClear && (
        <div className="confirm" role="alert">
          <p>
            신청 전 체험단 {clearableCount}개(추천·확인 필요·제외)를 지울까요? 신청함·선정 이후 기록과 지금 신청 중인 상품은 남아요.
            지운 뒤 &apos;목록 가져오기&apos;로 다시 가져오면 새로 들어와요.
          </p>
          <div className="actions">
            <button type="button" className="btn danger solid grow" disabled={clearing} onClick={clearList}>
              {clearing ? "지우는 중…" : "지우기"}
            </button>
            <button type="button" className="btn grow" disabled={clearing} onClick={() => setConfirmClear(false)}>
              그만두기
            </button>
          </div>
        </div>
      )}
      {clearMessage && !confirmClear && (
        <p className="notice" role="status">
          {clearMessage} <Link href="/trials/import">목록 다시 가져오기</Link>
        </p>
      )}

      {SHOW_AUTO_REFRESH && (refreshResult || settings?.last_refreshed_at || settings?.last_refresh_error) && (
        <p className={styles.refreshLine} role="status">
          {refreshResult && !refreshResult.error && `새로 ${refreshResult.added}개를 찾았어요. `}
          {settings?.last_refreshed_at ? `마지막 갱신 ${timeLabel(settings.last_refreshed_at)}` : !refreshResult && "아직 갱신한 적 없어요"}
          {settings?.auto_refresh && ` · 자동 ${minutesLabel(settings.refresh_minutes)}`}
          {lastError && (
            <>
              <br />
              <span style={{ color: "var(--danger)" }}>{lastError}</span>
            </>
          )}
        </p>
      )}

      {panel === "add" && <AddForm onAdded={onAdded} onClose={() => onPanel("")} />}
      {panel === "settings" && settings && (
        <SettingsForm
          settings={settings}
          onSaved={(saved) => {
            onSettings(saved);
            // 규칙이 바뀌면 서버가 계산하는 분류·옵션이 바뀐다
            onRefreshed();
          }}
          onClose={() => onPanel("")}
        />
      )}
      {panel === "settings" && !settings && <p className="notice warn">설정을 불러오지 못했어요. 잠시 뒤 다시 열어 주세요.</p>}
    </>
  );
}

function AddForm({ onAdded, onClose }: { onAdded: (trial: Trial) => void; onClose: () => void }) {
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [options, setOptions] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  const valid = /^https?:\/\/\S+\.\S+/i.test(url.trim());

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setDone("");
    try {
      const created = await trialApi.createTrial({
        url: url.trim(),
        ...(title.trim() ? { title: title.trim() } : {}),
        ...(options.trim() ? { options: options.trim() } : {}),
      });
      onAdded(created);
      setDone(`"${created.title}"을(를) 목록에 넣었어요.`);
      setUrl("");
      setTitle("");
      setOptions("");
    } catch (e) {
      setError(isConflict(e) ? "이미 목록에 있는 주소예요." : (e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" onSubmit={submit} aria-labelledby="trial-add-heading">
      <div className="card-head">
        <h2 id="trial-add-heading">링크로 추가</h2>
        <button type="button" className="link-btn" onClick={onClose}>
          닫기
        </button>
      </div>
      <p className="card-sub">
        체험단 페이지 주소를 하나 붙여넣으세요. 무신사 목록을 한꺼번에 옮길 때는 &apos;목록 가져오기&apos;가 편해요.
      </p>
      <label htmlFor="trial-url" style={{ marginTop: 0 }}>
        주소
        <span className="hint">상품(신청) 페이지를 열고 공유 → 링크 복사한 주소</span>
      </label>
      <input
        id="trial-url"
        type="url"
        inputMode="url"
        value={url}
        onChange={(e) => setUrl(e.target.value)}
        placeholder="https://"
        maxLength={1000}
        disabled={busy}
        required
      />
      <label htmlFor="trial-title">
        이름 <span className="hint">선택. 비우면 주소로 이름을 붙여요. 알아보기 쉽게 적어 두면 좋아요</span>
      </label>
      <input
        id="trial-title"
        type="text"
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        maxLength={300}
        placeholder="예: OO 니트 체험단"
        disabled={busy}
      />
      <label htmlFor="trial-add-options">
        옵션 <span className="hint">선택. 비우면 규칙 설정의 사이즈·색상으로 정해요. 이 상품만 다르게 고를 때 적으세요</span>
      </label>
      <input
        id="trial-add-options"
        type="text"
        value={options}
        onChange={(e) => setOptions(e.target.value)}
        maxLength={300}
        placeholder="예: 사이즈 M, 없으면 L / 색상 블랙"
        disabled={busy}
      />
      {error && <p className="notice error">{error}</p>}
      {done && (
        <p className="notice ok" role="status">
          {done}
        </p>
      )}
      <div className="actions">
        <button type="submit" className="btn primary grow" disabled={busy || !valid}>
          {busy ? "넣는 중…" : "목록에 넣기"}
        </button>
      </div>
    </form>
  );
}

/** 쉼표(또는 줄바꿈)로 나눈 목록. 앞에 둔 것이 우선순위가 높다. */
const splitList = (text: string) => [
  ...new Set(
    text
      .split(/[,，\n]/)
      .map((part) => part.trim())
      .filter(Boolean),
  ),
];
const joinList = (list: string[]) => list.join(", ");

const CATEGORY_ORDER: TrialCategory[] = ["top", "outer", "bottom", "shoes", "bag", "acc", "beauty", "etc"];

type SizeKey = keyof TrialRules["sizes"];
const SIZE_FIELDS: { key: SizeKey; label: string; placeholder: string }[] = [
  { key: "top", label: "상의·아우터", placeholder: "예: M, L" },
  { key: "bottom", label: "하의", placeholder: "예: 30, 32" },
  { key: "shoes", label: "신발", placeholder: "예: 270, 275" },
];

type ListKey = "colors" | "include_keywords" | "exclude_keywords" | "like_brands" | "exclude_brands";
const LIST_FIELDS: { key: ListKey; label: string; hint: string; placeholder: string }[] = [
  { key: "colors", label: "색상 우선순위", hint: "앞에 적은 색부터 골라요. 비우면 색상은 정하지 않아요", placeholder: "예: 블랙, 화이트, 그레이" },
  {
    key: "include_keywords",
    label: "관심 키워드",
    hint: "적어 두면 이름에 이 말이 없는 체험단은 '확인 필요'로 가요. 비우면 따지지 않아요",
    placeholder: "예: 니트, 스니커즈",
  },
  { key: "exclude_keywords", label: "제외 키워드", hint: "이름에 이 말이 있으면 제외해요", placeholder: "예: 키즈, 우먼" },
  {
    key: "like_brands",
    label: "관심 브랜드",
    hint: "관심 키워드와 함께 쓰면 둘 중 하나만 맞아도 추천이에요",
    placeholder: "예: 무신사 스탠다드, 나이키",
  },
  { key: "exclude_brands", label: "제외 브랜드", hint: "이 브랜드는 제외해요", placeholder: "예: OO브랜드" },
];

const DEFAULT_DELIVERY_REQUEST = "문앞에 놔주세요";

/** 필수 동의 대행을 켰을 때 에이전트가 체크하는 항목(scripts/trial_agent.py 지시문과 같게 유지). */
const CONSENT_ITEMS = [
  "개인정보 수집·이용",
  "개인정보 제3자 제공",
  "패널티(불이익) 정책·유의사항",
  "금액이 0원으로 적힌 결제·자동 결제 동의",
];

function SettingsForm({
  settings,
  onSaved,
  onClose,
}: {
  settings: TrialSettings;
  onSaved: (settings: TrialSettings) => void;
  onClose: () => void;
}) {
  const [initial] = useState(() => normalizeTrialRules(settings.rules));
  const [sizes, setSizes] = useState<Record<SizeKey, string>>({
    top: joinList(initial.sizes.top),
    bottom: joinList(initial.sizes.bottom),
    shoes: joinList(initial.sizes.shoes),
  });
  const [lists, setLists] = useState<Record<ListKey, string>>({
    colors: joinList(initial.colors),
    include_keywords: joinList(initial.include_keywords),
    exclude_keywords: joinList(initial.exclude_keywords),
    like_brands: joinList(initial.like_brands),
    exclude_brands: joinList(initial.exclude_brands),
  });
  const [excluded, setExcluded] = useState<Set<TrialCategory>>(() => new Set(initial.exclude_categories));
  const [defaultOptions, setDefaultOptions] = useState(settings.default_options);
  const [autoRefresh, setAutoRefresh] = useState(settings.auto_refresh);
  const [minutes, setMinutes] = useState(Math.max(TRIAL_REFRESH_MIN, settings.refresh_minutes));
  const consentSupported = settings.apply_consent !== undefined;
  const [applyConsent, setApplyConsent] = useState(settings.apply_consent ?? false);
  const [deliveryRequest, setDeliveryRequest] = useState(settings.delivery_request ?? DEFAULT_DELIVERY_REQUEST);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => setSaved(false), [sizes, lists, excluded, defaultOptions, autoRefresh, minutes]);

  const choices = REFRESH_CHOICES.includes(minutes) ? REFRESH_CHOICES : [...REFRESH_CHOICES, minutes].sort((a, b) => a - b);
  // 2차 이전 서버는 rules를 돌려주지 않는다
  const rulesSupported = settings.rules !== undefined;

  function toggleCategory(category: TrialCategory) {
    setExcluded((current) => {
      const next = new Set(current);
      if (next.has(category)) next.delete(category);
      else next.add(category);
      return next;
    });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const rules: TrialRules = {
      sizes: { top: splitList(sizes.top), bottom: splitList(sizes.bottom), shoes: splitList(sizes.shoes) },
      colors: splitList(lists.colors),
      include_keywords: splitList(lists.include_keywords),
      exclude_keywords: splitList(lists.exclude_keywords),
      like_brands: splitList(lists.like_brands),
      exclude_brands: splitList(lists.exclude_brands),
      exclude_categories: CATEGORY_ORDER.filter((c) => excluded.has(c)),
    };
    const delivery = deliveryRequest.trim();
    if (consentSupported && !delivery) {
      setError("배송 요청사항을 적어 주세요");
      setBusy(false);
      return;
    }
    try {
      const result = await trialApi.saveTrialSettings({
        default_options: defaultOptions.trim(),
        ...(consentSupported ? { apply_consent: applyConsent, delivery_request: delivery } : {}),
        ...(rulesSupported ? { rules } : {}),
        ...(SHOW_AUTO_REFRESH ? { auto_refresh: autoRefresh, refresh_minutes: minutes } : {}),
      });
      onSaved({ ...settings, ...result });
      setSaved(true);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" onSubmit={submit} aria-labelledby="trial-settings-heading">
      <div className="card-head">
        <h2 id="trial-settings-heading">규칙 설정</h2>
        <button type="button" className="link-btn" onClick={onClose}>
          닫기
        </button>
      </div>
      <p className="card-sub">
        이 규칙으로 체험단을 추천·확인 필요·제외로 나누고, 상품마다 고를 옵션을 정해요. 여러 개는 쉼표로 나누고, 앞에 적은 것부터 골라요.
      </p>
      {!rulesSupported && <p className="notice warn">서버가 아직 규칙을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>}

      <fieldset className={styles.ruleGroup} disabled={busy || !rulesSupported}>
        <legend>내 사이즈</legend>
        <p className="hint">상품 종류마다 이 순서로 골라요. 비워 두면 그 종류는 &apos;확인 필요&apos;로 가요</p>
        <div className={styles.sizeGrid}>
          {SIZE_FIELDS.map((field) => (
            <label key={field.key} className={styles.sizeField}>
              <span>{field.label}</span>
              <input
                type="text"
                value={sizes[field.key]}
                maxLength={200}
                placeholder={field.placeholder}
                onChange={(e) => setSizes((current) => ({ ...current, [field.key]: e.target.value }))}
              />
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset className={styles.ruleGroup} disabled={busy || !rulesSupported}>
        <legend className="sr-only">색상, 키워드, 브랜드</legend>
        {LIST_FIELDS.map((field) => (
          <div key={field.key}>
            <label htmlFor={`trial-rule-${field.key}`}>
              {field.label}
              <span className="hint">{field.hint}</span>
            </label>
            <input
              id={`trial-rule-${field.key}`}
              type="text"
              value={lists[field.key]}
              maxLength={500}
              placeholder={field.placeholder}
              onChange={(e) => setLists((current) => ({ ...current, [field.key]: e.target.value }))}
            />
          </div>
        ))}
      </fieldset>

      <fieldset className={styles.ruleGroup} disabled={busy || !rulesSupported}>
        <legend>제외할 종류</legend>
        <p className="hint">고른 종류는 목록에서 &apos;제외&apos;로 가요</p>
        <div className="chips" role="group" aria-label="제외할 종류">
          {CATEGORY_ORDER.map((category) => (
            <button
              key={category}
              type="button"
              className="chip"
              aria-pressed={excluded.has(category)}
              onClick={() => toggleCategory(category)}
            >
              {TRIAL_CATEGORY_LABEL[category]}
            </button>
          ))}
        </div>
      </fieldset>

      <details className="fold">
        <summary>기본 옵션(예전 방식)</summary>
        <label htmlFor="trial-default-options" style={{ marginTop: 8 }}>
          기본 옵션
          <span className="hint">위 사이즈·색상 규칙을 적었으면 규칙이 먼저예요. 규칙을 안 쓸 때만 적어 두세요</span>
        </label>
        <input
          id="trial-default-options"
          type="text"
          value={defaultOptions}
          onChange={(e) => setDefaultOptions(e.target.value)}
          maxLength={300}
          placeholder="예: 사이즈 M, 없으면 L / 색상 블랙, 없으면 화이트"
          disabled={busy}
        />
      </details>

      {consentSupported && (
        <fieldset className={styles.ruleGroup} disabled={busy}>
          <legend>에이전트 신청</legend>
          <label htmlFor="trial-delivery-request">
            배송 요청사항
            <span className="hint">신청 화면의 배송 요청 목록에서 이 문구와 같은 항목을 골라요. 같은 항목이 없으면 멈춰요</span>
          </label>
          <input
            id="trial-delivery-request"
            type="text"
            value={deliveryRequest}
            maxLength={100}
            placeholder={DEFAULT_DELIVERY_REQUEST}
            onChange={(e) => setDeliveryRequest(e.target.value)}
          />
          <label className={styles.settingRow} htmlFor="trial-apply-consent">
            <input
              id="trial-apply-consent"
              type="checkbox"
              checked={applyConsent}
              onChange={(e) => setApplyConsent(e.target.checked)}
            />
            신청 시 필수 동의 대행
          </label>
          <p className="hint" style={{ margin: "2px 0 0 28px" }}>
            켜면 에이전트가 신청 화면의 <strong>필수</strong> 동의 중 아래 항목만 체크해요. 마케팅·광고·알림 같은 선택 동의는 체크하지 않아요.
          </p>
          <ul className="hint" style={{ margin: "4px 0 0 28px", paddingLeft: 18 }}>
            {CONSENT_ITEMS.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
          <p className="hint" style={{ margin: "4px 0 0 28px" }}>
            0원이 아닌 금액, 결제 수단 등록·변경, 목록에 없는 필수 동의가 나오면 체크하지 않고 멈춰요. 꺼 두면 필수 동의가 나올 때 멈춰요.
          </p>
          {applyConsent && (
            <p className="notice warn" style={{ marginTop: 8 }}>
              선정 후 후기를 기한 안에 쓰지 않으면 패널티·비용 청구가 있을 수 있어요. 처음 한 번은 무신사에서 패널티 정책을 직접 읽어 보세요.
            </p>
          )}
        </fieldset>
      )}

      {SHOW_AUTO_REFRESH && (
        <>
          <label className={styles.settingRow} htmlFor="trial-auto-refresh">
            <input
              id="trial-auto-refresh"
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
              disabled={busy}
            />
            자동 갱신 켜기
          </label>
          <p className="hint" style={{ margin: "2px 0 0 28px" }}>
            켜 두면 서버가 정해진 주기마다 새 체험단을 찾아 목록에 넣어요. 신청은 하지 않아요.
          </p>
          <div className={styles.settingRow}>
            <label htmlFor="trial-refresh-minutes" style={{ margin: 0, fontSize: 15 }}>
              주기
            </label>
            <select
              id="trial-refresh-minutes"
              value={minutes}
              onChange={(e) => setMinutes(Number(e.target.value))}
              disabled={busy || !autoRefresh}
            >
              {choices.map((value) => (
                <option key={value} value={value}>
                  {minutesLabel(value)}
                </option>
              ))}
            </select>
          </div>
        </>
      )}

      {error && <p className="notice error">{error}</p>}
      {saved && (
        <p className="notice ok" role="status">
          저장했어요. 목록의 분류와 고를 옵션을 새 규칙으로 다시 불러왔어요.
        </p>
      )}
      <div className="actions">
        <button type="submit" className="btn primary grow" disabled={busy}>
          {busy ? "저장하는 중…" : "규칙 저장"}
        </button>
      </div>
    </form>
  );
}
