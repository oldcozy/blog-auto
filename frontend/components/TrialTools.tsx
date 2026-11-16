"use client";

import { useEffect, useState, type FormEvent } from "react";

import { trialApi, type TrialSettings } from "@/lib/api";

import styles from "./Trials.module.css";

type Props = {
  settingsOpen: boolean;
  onSettingsOpen: (open: boolean) => void;
  settings: TrialSettings | null;
  onSettings: (settings: TrialSettings) => void;
  /** 목록을 다시 읽는다(후보를 비운 뒤). */
  onRefreshed: () => void;
  /** 지금 지울 수 있는 신청 전 후보 수. 0이면 비우기 버튼을 숨긴다. */
  clearableCount: number;
};

/** 체험단 화면 도구: 신청 설정(배송 요청사항·필수 동의 대행), 후보 목록 비우기. */
export function TrialTools({ settingsOpen, onSettingsOpen, settings, onSettings, onRefreshed, clearableCount }: Props) {
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [clearMessage, setClearMessage] = useState("");

  /** 후보 목록 비우기: 신청 전 후보만 지우고 관심 없음·신청 기록은 남긴다. */
  async function clearList() {
    setClearing(true);
    setClearMessage("");
    try {
      const result = await trialApi.clearTrials();
      setClearMessage(`신청 전 후보 ${result.deleted}개를 지웠어요. 관심 없음과 신청 기록은 그대로예요.`);
      setConfirmClear(false);
      onRefreshed();
    } catch (e) {
      setClearMessage((e as Error).message);
    } finally {
      setClearing(false);
    }
  }

  return (
    <>
      <div className={styles.tools}>
        <button type="button" className="btn small" aria-expanded={settingsOpen} onClick={() => onSettingsOpen(!settingsOpen)}>
          신청 설정
        </button>
        {clearableCount > 0 && (
          <button type="button" className="btn small" disabled={clearing} onClick={() => setConfirmClear(true)}>
            후보 목록 비우기
          </button>
        )}
      </div>

      {confirmClear && (
        <div className="confirm" role="alert">
          <p>
            신청 전 AI 후보 {clearableCount}개를 지울까요? 신청함·선정 이후 기록, 후보에서 뺀 것(관심 없음), 지금 신청 중인 상품은 남아요.
            지운 뒤 다시 고르면 같은 상품이 후보로 다시 들어올 수 있어요.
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
          {clearMessage}
        </p>
      )}

      {settingsOpen && settings && (
        <SettingsForm settings={settings} onSaved={onSettings} onClose={() => onSettingsOpen(false)} />
      )}
      {settingsOpen && !settings && <p className="notice warn">설정을 불러오지 못했어요. 잠시 뒤 다시 열어 주세요.</p>}
    </>
  );
}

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
  const [applyConsent, setApplyConsent] = useState(settings.apply_consent ?? false);
  const [deliveryRequest, setDeliveryRequest] = useState(settings.delivery_request ?? DEFAULT_DELIVERY_REQUEST);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => setSaved(false), [applyConsent, deliveryRequest]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const delivery = deliveryRequest.trim();
    if (!delivery) {
      setError("배송 요청사항을 적어 주세요");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await trialApi.saveTrialSettings({ apply_consent: applyConsent, delivery_request: delivery });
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
        <h2 id="trial-settings-heading">신청 설정</h2>
        <button type="button" className="link-btn" onClick={onClose}>
          닫기
        </button>
      </div>
      <p className="card-sub">에이전트가 실제로 신청할 때 쓰는 설정이에요. 신청을 시작할 때의 값이 그 묶음에 고정돼요.</p>

      <fieldset className={styles.ruleGroup} disabled={busy}>
        <legend className="sr-only">에이전트 신청</legend>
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

      {error && <p className="notice error">{error}</p>}
      {saved && (
        <p className="notice ok" role="status">
          저장했어요. 다음 신청부터 적용돼요.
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
