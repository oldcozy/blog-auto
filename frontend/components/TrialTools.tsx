"use client";

import { useEffect, useState, type FormEvent } from "react";

import { trialApi, type TrialSettings } from "@/lib/api";
import { readJson, writeJson } from "@/lib/storage";

import styles from "./Trials.module.css";

/** PC 실행기(연결기) 상태. 고르기·신청 상태 응답에 같이 온다. */
export type TrialRunner = { enabled: boolean; connected: boolean };

/** 페이지 위 한 줄: PC 실행기 연결 상태. 안 될 때만 짧은 안내를 펼칠 수 있게 둔다. */
export function TrialRunnerStatus({ runner }: { runner: TrialRunner | null }) {
  if (!runner) return <p className={styles.runner} role="status">PC 실행기 확인 중…</p>;
  if (runner.connected) {
    return (
      <p className={styles.runner} role="status">
        <span className={`${styles.dot} ${styles.on}`} aria-hidden="true" />
        PC 실행기 연결됨
      </p>
    );
  }
  return (
    <details className={styles.runnerFold}>
      <summary className={styles.runner}>
        <span className={styles.dot} aria-hidden="true" />
        {runner.enabled ? "PC 실행기 연결 안 됨" : "PC 실행기 설정 필요"}
        <span className="hint">· 켜는 법</span>
      </summary>
      <p className="hint">
        고르기와 신청은 PC에서 해요. PC에서 Aside(무신사 로그인)와 연결기를 켜 두면 휴대폰에서도 맡길 수 있어요. 처음 설정하는 법은
        저장소의 docs/tasks/trials-agent.md에 있어요.
      </p>
    </details>
  );
}

/** AI 후보 탭 머리의 '후보 목록 비우기'. 신청 전 후보만 지우고 관심 없음·신청 기록은 남긴다. */
export function TrialClearButton({ count, onCleared }: { count: number; onCleared: () => void }) {
  const [confirm, setConfirm] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [message, setMessage] = useState("");

  async function clearList() {
    setClearing(true);
    setMessage("");
    try {
      const result = await trialApi.clearTrials();
      setMessage(`신청 전 후보 ${result.deleted}개를 지웠어요. 관심 없음과 신청 기록은 그대로예요.`);
      setConfirm(false);
      onCleared();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setClearing(false);
    }
  }

  return (
    <>
      {count > 0 && (
        <button type="button" className="btn small danger" disabled={clearing || confirm} onClick={() => setConfirm(true)}>
          후보 비우기
        </button>
      )}
      {confirm && (
        <div className={`confirm ${styles.barWide}`} role="alert">
          <p>
            신청 전 AI Pick {count}개를 지울까요? 신청완료·선정결과 기록, 후보에서 뺀 것, 지금 신청 중인 상품은 남아요. 다시 고르면 같은
            상품이 다시 들어올 수 있어요.
          </p>
          <div className="actions">
            <button type="button" className="btn danger solid grow" disabled={clearing} onClick={clearList}>
              {clearing ? "지우는 중…" : "지우기"}
            </button>
            <button type="button" className="btn grow" disabled={clearing} onClick={() => setConfirm(false)}>
              그만두기
            </button>
          </div>
        </div>
      )}
      {message && !confirm && (
        <p className={`notice ${styles.barWide}`} role="status">
          {message}
        </p>
      )}
    </>
  );
}

export const DEFAULT_DELIVERY_REQUEST = "문 앞에 놔주세요";

/** 필수 동의 대행을 켰을 때 에이전트가 체크하는 항목(scripts/trial_agent.py 지시문과 같게 유지). */
const CONSENT_ITEMS = [
  "개인정보 수집·이용",
  "개인정보 제3자 제공",
  "패널티(불이익) 정책·유의사항",
  "금액이 0원으로 적힌 결제·자동 결제 동의",
];

export const OPTION_CRITERIA_MAX = 2000;
export const EXCLUDE_CRITERIA_MAX = 1000;
const OPTION_CRITERIA_EXAMPLE =
  "의류: 상의 XL(없으면 2XL), 바지 32, 신발 270 / 화장품: 21호 쿨톤·건성, 쿠션은 21호나 가장 가까운 밝은 톤, 용량은 기본 / 그 외: 색상은 블랙 > 화이트";

/** 신청 설정(옵션 고르는 기준·배송 요청사항·필수 동의 대행·결과 자동 확인). 체험단 설정 화면(/trials/settings)에 들어간다. */
export function TrialSettingsForm({
  settings,
  onSaved,
}: {
  settings: TrialSettings;
  onSaved: (settings: TrialSettings) => void;
}) {
  const [applyConsent, setApplyConsent] = useState(settings.apply_consent ?? false);
  const [deliveryRequest, setDeliveryRequest] = useState(settings.delivery_request ?? DEFAULT_DELIVERY_REQUEST);
  const [criteria, setCriteria] = useState(settings.option_criteria ?? "");
  const [autoCheck, setAutoCheck] = useState(settings.auto_check ?? true);
  // 예전 서버(자동 확인을 모름)에는 칸을 보이지 않는다
  const autoCheckSupported = settings.auto_check !== undefined;
  // 예전 서버(옵션 기준을 모름)에는 칸을 보이지 않는다
  const criteriaSupported = settings.option_criteria !== undefined;
  const [exclude, setExclude] = useState(settings.exclude_criteria ?? "");
  // 예전 서버(제외 조건을 모름)에는 칸을 보이지 않는다
  const excludeSupported = settings.exclude_criteria !== undefined;
  const [autoPick, setAutoPick] = useState(settings.auto_pick ?? true);
  const [autoPickPrompt, setAutoPickPrompt] = useState(settings.auto_pick_prompt ?? "");
  // 예전 서버(매일 자동 고르기를 모름)에는 칸을 보이지 않는다
  const autoPickSupported = settings.auto_pick !== undefined;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => setSaved(false), [applyConsent, deliveryRequest, criteria, exclude, autoCheck, autoPick, autoPickPrompt]);

  const criteriaChanged = criteriaSupported && criteria.trim() !== (settings.option_criteria ?? "").trim();
  const excludeChanged = excludeSupported && exclude.trim() !== (settings.exclude_criteria ?? "").trim();
  const changed =
    applyConsent !== (settings.apply_consent ?? false) ||
    deliveryRequest.trim() !== (settings.delivery_request ?? DEFAULT_DELIVERY_REQUEST) ||
    criteriaChanged ||
    excludeChanged ||
    (autoCheckSupported && autoCheck !== (settings.auto_check ?? true)) ||
    (autoPickSupported &&
      (autoPick !== (settings.auto_pick ?? true) || autoPickPrompt.trim() !== (settings.auto_pick_prompt ?? "").trim()));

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
      const result = await trialApi.saveTrialSettings({
        apply_consent: applyConsent,
        delivery_request: delivery,
        ...(criteriaChanged ? { option_criteria: criteria.trim() } : {}),
        ...(excludeChanged ? { exclude_criteria: exclude.trim() } : {}),
        ...(autoCheckSupported ? { auto_check: autoCheck } : {}),
        ...(autoPickSupported ? { auto_pick: autoPick, auto_pick_prompt: autoPickPrompt.trim() } : {}),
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
    <form onSubmit={submit} aria-label="신청 설정">
      <fieldset className={styles.ruleGroup} disabled={busy}>
        <legend className="sr-only">신청 설정</legend>
        {criteriaSupported && (
          <>
            <label htmlFor="trial-option-criteria" style={{ marginTop: 0 }}>
              옵션 고르는 기준
              <span className="hint">
                AI가 상품마다 이 기준으로 옵션을 정해요. 딱 맞는 옵션이 없으면 가장 무난한 것을 골라 신청하고 이유를 남겨요. 종류별(의류·신발·화장품
                등)로 사이즈·호수·색상 순서를 적으면 잘 골라요
              </span>
            </label>
            <textarea
              id="trial-option-criteria"
              rows={4}
              maxLength={OPTION_CRITERIA_MAX}
              value={criteria}
              placeholder={`예: ${OPTION_CRITERIA_EXAMPLE}`}
              onChange={(e) => setCriteria(e.target.value)}
            />
            <p className="hint" style={{ margin: "2px 0 0" }}>
              카드에 옵션을 직접 적은 상품은 적은 옵션이 먼저예요. {criteria.length}/{OPTION_CRITERIA_MAX}
            </p>
          </>
        )}
        {excludeSupported && (
          <>
            <label htmlFor="trial-exclude-criteria" style={criteriaSupported ? undefined : { marginTop: 0 }}>
              제외 조건
              <span className="hint">
                AI가 고를 때 빼요. 쉼표로 적은 낱말이 상품명·브랜드에 있으면 앱이 한 번 더 걸러요. &quot;무릎 위 길이 치마&quot;처럼
                문장으로 적으면 AI가 판단해요
              </span>
            </label>
            <textarea
              id="trial-exclude-criteria"
              rows={3}
              maxLength={EXCLUDE_CRITERIA_MAX}
              value={exclude}
              placeholder="예: 레깅스, 크롭, 스키니, 반팔, 향수"
              onChange={(e) => setExclude(e.target.value)}
            />
            <p className="hint" style={{ margin: "2px 0 0" }}>
              다음 AI 고르기부터 적용돼요. {exclude.length}/{EXCLUDE_CRITERIA_MAX}
            </p>
          </>
        )}
        <label htmlFor="trial-delivery-request" style={criteriaSupported || excludeSupported ? undefined : { marginTop: 0 }}>
          배송 요청사항
          <span className="hint">신청 화면의 배송 요청 목록에서 이 문구와 같은 항목을 골라요. 없으면 멈춰요</span>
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
          필수 동의 대행
        </label>
        <p className="hint" style={{ margin: "2px 0 0 28px" }}>
          켜면 <strong>필수</strong> 동의 중 정해진 항목만 체크해요. 선택 동의(마케팅·알림)는 체크하지 않아요. 꺼 두면 필수 동의에서 멈춰요.
        </p>
        <details className={styles.more}>
          <summary>자세히</summary>
          <p className="hint">체크하는 항목:</p>
          <ul className="hint" style={{ margin: "2px 0 0", paddingLeft: 18 }}>
            {CONSENT_ITEMS.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
          <p className="hint">0원이 아닌 금액, 결제 수단 등록·변경, 목록에 없는 필수 동의가 나오면 체크하지 않고 멈춰요.</p>
        </details>
        {applyConsent && (
          <p className="notice warn" style={{ marginTop: 8 }}>
            선정 후 기한 안에 후기를 안 쓰면 패널티·비용 청구가 있을 수 있어요. 처음 한 번은 무신사에서 패널티 정책을 직접 읽어 보세요.
          </p>
        )}
        {autoCheckSupported && (
          <>
            <label className={styles.settingRow} htmlFor="trial-auto-check">
              <input id="trial-auto-check" type="checkbox" checked={autoCheck} onChange={(e) => setAutoCheck(e.target.checked)} />
              하루 한 번 결과 자동 확인
            </label>
            <p className="hint" style={{ margin: "2px 0 0 28px" }}>
              발표일이 지난 신청이 있으면 하루 한 번 Aside가 무신사 응모 내역을 읽어 당첨·미당첨을 표시해요. 읽기만 하고 아무것도 누르지 않아요.
            </p>
          </>
        )}
        {autoPickSupported && (
          <>
            <label className={styles.settingRow} htmlFor="trial-auto-pick">
              <input id="trial-auto-pick" type="checkbox" checked={autoPick} onChange={(e) => setAutoPick(e.target.checked)} />
              매일 자동 고르기
            </label>
            <p className="hint" style={{ margin: "2px 0 0 28px" }}>
              하루 한 번(아침 9시 이후) Aside가 새 체험단을 훑어 후보만 골라 두고, 새로 올라온 수를 &apos;매일 체험단 소식&apos;에 보여 줘요. 신청은 하지 않아요.
            </p>
            {autoPick && (
              <>
                <label htmlFor="trial-auto-pick-prompt">
                  자동 고르기 취향 문구
                  <span className="hint">비우면 마지막에 쓴 취향 문구로 골라요</span>
                </label>
                <textarea
                  id="trial-auto-pick-prompt"
                  rows={2}
                  maxLength={2000}
                  value={autoPickPrompt}
                  placeholder="비우면 최근 취향 문구"
                  onChange={(e) => setAutoPickPrompt(e.target.value)}
                />
              </>
            )}
          </>
        )}
      </fieldset>

      {error && <p className="notice error">{error}</p>}
      {saved && (
        <p className="notice ok" role="status">
          저장했어요. 다음 고르기·신청부터 적용돼요.
        </p>
      )}
      <div className="actions">
        <button type="submit" className="btn grow" disabled={busy || !changed}>
          {busy ? "저장하는 중…" : "설정 저장"}
        </button>
      </div>
    </form>
  );
}

/** 신청할 때 상품 사이 대기 시간(초). 서버 설정이 아니라 이 브라우저에 기억한다(예전엔 신청 카드에서만 쓰던 값). */
const DELAY_KEY = "blog-auto:trials-delay";
export const DEFAULT_DELAY = { min: 1, max: 5 };
export type TrialDelay = { min: number; max: number };

export const isValidDelay = (d: TrialDelay) =>
  Number.isInteger(d.min) && Number.isInteger(d.max) && d.min >= 1 && d.max >= d.min && d.max <= 300;

export function readDelay(): TrialDelay {
  const saved = readJson<TrialDelay>(DELAY_KEY);
  return saved && typeof saved.min === "number" && typeof saved.max === "number" && isValidDelay(saved)
    ? saved
    : DEFAULT_DELAY;
}

/** 체험단 설정 화면의 '상품 사이 대기 시간'. 바꾸면 바로 이 브라우저에 저장한다(맞지 않는 값은 저장하지 않음). */
export function TrialDelayForm() {
  const [delay, setDelay] = useState<TrialDelay>(DEFAULT_DELAY);
  useEffect(() => setDelay(readDelay()), []);

  function change(next: TrialDelay) {
    setDelay(next);
    if (isValidDelay(next)) writeJson(DELAY_KEY, next);
  }

  return (
    <>
      <div className={styles.delayRow}>
        <label>
          최소 대기(초)
          <input
            type="number"
            min={1}
            max={300}
            value={Number.isNaN(delay.min) ? "" : delay.min}
            onChange={(e) => change({ ...delay, min: e.target.valueAsNumber })}
          />
        </label>
        <label>
          최대 대기(초)
          <input
            type="number"
            min={delay.min || 1}
            max={300}
            value={Number.isNaN(delay.max) ? "" : delay.max}
            onChange={(e) => change({ ...delay, max: e.target.valueAsNumber })}
          />
        </label>
      </div>
      <p className="hint">
        상품 사이에 이 범위에서 기다려요. 이 기기에만 저장돼요. 자동화 감지나 계정 제재를 막아 주지는 않아요. 로그인·보안 제한·결과 미확인이
        나오면 전체를 멈춰요.
      </p>
      {!isValidDelay(delay) && <p className="notice warn">1~300초로, 최소가 최대보다 크지 않게 적어 주세요.</p>}
    </>
  );
}
