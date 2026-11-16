"use client";

import { useEffect, useState, type FormEvent } from "react";

import { TRIAL_REFRESH_MIN, isConflict, trialApi, type Trial, type TrialSettings } from "@/lib/api";

import styles from "./Trials.module.css";

export type ToolPanel = "" | "add" | "settings";

const REFRESH_CHOICES = [30, 60, 120, 180, 360, 720, 1440];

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
  /** 새로 고침으로 새 항목이 생겼을 때 목록을 다시 읽는다. */
  onRefreshed: () => void;
};

/** 체험단 화면 위쪽 도구: 링크로 추가, 지금 새로 고침(마지막 갱신 시각, 오류), 설정(기본 옵션, 자동 갱신). */
export function TrialTools({ panel, onPanel, settings, onSettings, onAdded, onRefreshed }: Props) {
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
        <button type="button" className="btn small" aria-expanded={panel === "add"} onClick={() => toggle("add")}>
          + 링크로 추가
        </button>
        <button type="button" className="btn small" disabled={refreshing} onClick={refresh}>
          {refreshing ? "확인하는 중…" : "지금 새로 고침"}
        </button>
        <button type="button" className="btn small" aria-expanded={panel === "settings"} onClick={() => toggle("settings")}>
          설정
        </button>
      </div>

      {(refreshResult || settings?.last_refreshed_at || settings?.last_refresh_error) && (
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
        <SettingsForm settings={settings} onSaved={onSettings} onClose={() => onPanel("")} />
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
      setDone(`"${created.title}"을(를) 새로 올라옴에 넣었어요.`);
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
      <p className="card-sub">신청하고 싶은 체험단 페이지 주소를 붙여넣으세요. 카카오톡 선물하기, 무신사 등 어디든 괜찮아요.</p>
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
        placeholder="예: OO 수분크림 체험단"
        disabled={busy}
      />
      <label htmlFor="trial-add-options">
        옵션 <span className="hint">선택. 원하는 옵션과 없을 때 다음 순서를 적으면 Aside가 그대로 골라요</span>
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

function SettingsForm({
  settings,
  onSaved,
  onClose,
}: {
  settings: TrialSettings;
  onSaved: (settings: TrialSettings) => void;
  onClose: () => void;
}) {
  const [defaultOptions, setDefaultOptions] = useState(settings.default_options);
  const [autoRefresh, setAutoRefresh] = useState(settings.auto_refresh);
  const [minutes, setMinutes] = useState(Math.max(TRIAL_REFRESH_MIN, settings.refresh_minutes));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => setSaved(false), [defaultOptions, autoRefresh, minutes]);

  const choices = REFRESH_CHOICES.includes(minutes) ? REFRESH_CHOICES : [...REFRESH_CHOICES, minutes].sort((a, b) => a - b);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await trialApi.saveTrialSettings({
        default_options: defaultOptions.trim(),
        auto_refresh: autoRefresh,
        refresh_minutes: minutes,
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
        <h2 id="trial-settings-heading">설정</h2>
        <button type="button" className="link-btn" onClick={onClose}>
          닫기
        </button>
      </div>
      <label htmlFor="trial-default-options" style={{ marginTop: 8 }}>
        기본 옵션
        <span className="hint">옵션 칸을 비운 상품은 이걸로 신청해요. 내 사이즈·좋아하는 색처럼 늘 같은 것을 적어 두세요</span>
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
        켜 두면 서버가 정해진 주기마다 새 체험단을 찾아 &apos;새로 올라옴&apos;에 넣어요. 신청은 하지 않아요.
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

      {error && <p className="notice error">{error}</p>}
      {saved && (
        <p className="notice ok" role="status">
          저장했어요.
        </p>
      )}
      <div className="actions">
        <button type="submit" className="btn primary grow" disabled={busy}>
          {busy ? "저장하는 중…" : "설정 저장"}
        </button>
      </div>
    </form>
  );
}
