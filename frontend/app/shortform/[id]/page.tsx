"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { api, finalReviewBusy, isConflict, isNotFound, shortformApi, type Shortform, type ShortformUsage, type WorkerStatus } from "@/lib/api";
import { usePolling } from "@/lib/poll";

import { MakerNotice } from "../MakerNotice";
import { STEPS, easyWords, isStep, secondsLabel, shortformName, stageOf, stateLabel, statusBadge, stepIndex, stepLabel, won, workingLine, type Step } from "../shortformText";
import { useBulkUpload } from "./BulkUpload";
import type { StepProps } from "./common";
import { LoginHint } from "./LoginHint";
import { ScriptStep } from "./ScriptStep";
import { TitleEdit } from "./TitleEdit";
import { ShareStep } from "./ShareStep";
import { StepBack, UndoBar } from "./StepBack";
import { TopicStep } from "./TopicStep";
import { VideoStep } from "./VideoStep";
import { VisualStep } from "./VisualStep";

const REFRESH_MS = 3000;

/**
 * 숏폼 한 편(이슈 #85 ③). 단계 띠: 주제 → 대본·사실 → 그림·목소리 → 영상 → 올리기. 탭은 주소 #script 처럼 남긴다.
 * 워커 차례(대기·하는 중)면 3초마다 다시 읽고(클립과 같은 usePolling), 단계가 바뀌면 지금 단계 탭으로 따라간다.
 * 다른 사람 것은 보기만(버튼을 그리지 않는다). 바꾸는 요청은 모두 updated_at을 보내 다른 곳에서 먼저 바꿨으면 409.
 */
export default function ShortformPage() {
  const id = Number(useParams<{ id: string }>().id);
  const router = useRouter();
  const [sf, setSf] = useState<Shortform | null>(null);
  const [usage, setUsage] = useState<ShortformUsage | null>(null);
  const [missing, setMissing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState("");
  const [busy, setBusy] = useState(false);
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [step, setStep] = useState<Step | null>(null);
  const lastStage = useRef<Step | null>(null);
  const tabs = useRef<HTMLDivElement>(null);
  const [dock, setDock] = useState<HTMLDivElement | null>(null);

  function go(next: Step) {
    setStep(next);
    window.history.replaceState(null, "", `#${next}`);
    window.scrollTo({ top: 0 });
  }

  /** 새 값을 받는다. 처음이면 주소의 탭(없으면 지금 단계), 단계가 바뀌었으면 지금 단계 탭으로. */
  function accept(next: Shortform) {
    setSf(next);
    const stage = stageOf(next);
    if (lastStage.current === null) {
      const hash = window.location.hash.slice(1);
      setStep(isStep(hash) ? hash : stage);
    } else if (lastStage.current !== stage) {
      go(stage);
    }
    lastStage.current = stage;
  }

  const working = sf ? sf.working || finalReviewBusy(sf.final_review) : true; // 완성본 검수는 영상을 보인 뒤에 온다(#145)
  usePolling(
    async (live) => {
      let data: Shortform;
      try {
        data = await shortformApi.get(id);
      } catch (e) {
        if (!live()) return false;
        if (isNotFound(e)) {
          setMissing(true);
          return false;
        }
        setLoadError((e as Error).message);
        throw e;
      }
      const workerStatus = data.working ? await api.workerStatus() : null;
      if (!live()) return false;
      setLoadError("");
      setWorker(workerStatus);
      accept(data);
      return data.working || finalReviewBusy(data.final_review);
    },
    REFRESH_MS,
    { enabled: working && !busy, key: id },
  );

  useEffect(() => {
    shortformApi
      .usage()
      .then(setUsage)
      .catch(() => setUsage(null));
  }, []);

  // 휴대폰에서는 단계 띠가 옆으로 길다: 고른 탭이 보이게 띠만 옆으로 민다(#198). 화면은 움직이지 않는다
  const status = sf?.status;
  useEffect(() => {
    const strip = tabs.current;
    const tab = strip?.querySelector<HTMLElement>('[aria-selected="true"]');
    if (!strip || !tab) return;
    const box = strip.getBoundingClientRect();
    const at = tab.getBoundingClientRect();
    strip.scrollLeft += at.left + at.width / 2 - (box.left + box.width / 2);
  }, [step, status]);

  async function run(action: () => Promise<Shortform | void>): Promise<boolean> {
    setBusy(true);
    setError("");
    try {
      const next = await action();
      if (next) accept(next);
      setConflict("");
      return true;
    } catch (e) {
      if (isConflict(e) && /다른 곳|바뀌/.test((e as Error).message)) setConflict((e as Error).message);
      else setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  const bulk = useBulkUpload(sf, { run, accept });

  async function reload() {
    setConflict("");
    await run(() => shortformApi.get(id));
  }

  if (missing) {
    return (
      <main>
        <Link href="/shortform" className="back">
          숏폼
        </Link>
        <p className="notice warn">이 숏폼을 찾을 수 없어요. 지워졌거나 서버가 아직 숏폼 기능을 지원하지 않아요.</p>
      </main>
    );
  }
  if (!sf || !step) {
    return (
      <main>
        <Link href="/shortform" className="back">
          숏폼
        </Link>
        {loadError ? <p className="notice error">{loadError} 다시 시도하는 중…</p> : <p className="muted">불러오는 중…</p>}
      </main>
    );
  }

  const canEdit = sf.can_edit;
  const stage = stageOf(sf);

  const props: StepProps = { sf, canEdit, busy, run, onError: setError, usage, go, dock, accept, bulk };
  const ended = sf.status === "approved" || sf.status === "cancelled";
  // 완성한 편을 다시 조사하는 중: 그만두면 완성으로 돌아가야 하므로 [숏폼 그만두기]를 보이지 않는다(서버도 막는다)
  const finishedRewrite = Boolean(sf.rewriting && sf.final_approved_at);
  const deletable = !sf.working || sf.status.endsWith("_queued");

  return (
    <main>
      <Link href="/shortform" className="back">
        {canEdit ? "숏폼" : "다른 사람 숏폼"}
      </Link>
      <div className="status-strip">
        <span className={`badge ${statusBadge(sf)}`}>{stateLabel(sf)}</span>
        {sf.status === "final_review" && sf.finish?.label && <span className={`badge ${sf.finish.can_approve ? "approved" : "draft"}`}>{sf.finish.label}</span>}
        {sf.has_video && <span>{secondsLabel(sf.video_seconds)}</span>}
        {sf.cost_estimate_krw > 0 && <span>예상 {won(sf.cost_estimate_krw)}</span>}
      </div>
      <h1 style={{ margin: "0 0 8px", overflowWrap: "anywhere" }}>{shortformName(sf)}</h1>
      <TitleEdit {...props} />

      <div ref={tabs} className="tabs" role="tablist" aria-label="숏폼 만들기 단계">
        {STEPS.map((s) => (
          <button
            key={s.id}
            type="button"
            role="tab"
            className="tab"
            aria-selected={step === s.id}
            onClick={() => go(s.id)}
          >
            {stepLabel(s, sf)}
            {stepIndex(s.id) < stepIndex(stage) && <span className="count">✓</span>}
          </button>
        ))}
      </div>

      {!canEdit && (
        <p className="notice" role="note">
          {sf.owner?.display_name ? `${sf.owner.display_name}님이 만든 숏폼이에요.` : "다른 사람이 만든 숏폼이에요."} 보기와 내려받기, 복사만 할 수
          있어요.
        </p>
      )}
      {(error || conflict) && (
        <div id="step-alert" tabIndex={-1}>
          {error && (
            <p className="notice error" role="alert">
              {error}
              <LoginHint text={error} />
            </p>
          )}
          {conflict && (
            <div className="notice warn" role="alert">
              <p>{conflict}</p>
              <div className="actions">
                <Button disabled={busy} onClick={reload}>
                  새로 불러오기
                </Button>
              </div>
            </div>
          )}
        </div>
      )}
      {sf.error && !sf.working && (
        <p className="notice warn">
          {easyWords(sf.error)}
          <LoginHint text={sf.error} />
        </p>
      )}
      {sf.working && (
        <section className="card" aria-live="polite">
          <p className="card-sub" style={{ margin: 0 }}>
            <span className="badge generating">{sf.status_label}</span> {workingLine(sf)}
          </p>
          <MakerNotice worker={worker} />
        </section>
      )}

      <UndoBar {...props} />
      <StepBack {...props} step={step} />
      {step === "topic" && <TopicStep {...props} />}
      {step === "script" && <ScriptStep {...props} />}
      {step === "visual" && <VisualStep {...props} />}
      {step === "video" && <VideoStep {...props} />}
      {step === "share" && <ShareStep {...props} />}

      {canEdit && (
        <section className="card" aria-labelledby="end-heading">
          <h2 id="end-heading">그만두기·지우기</h2>
          <div className="actions" style={{ marginTop: 8 }}>
            {!ended && !finishedRewrite && (
              <ConfirmButton
                label="숏폼 그만두기"
                tone="cancel"
                what="이 숏폼을 그만둬요. 하는 중이면 결과를 버리고, 다시 열 수 없어요."
                disabled={busy}
                onConfirm={() => run(() => shortformApi.cancel(sf))}
              />
            )}
            <ConfirmButton
              label="숏폼 지우기"
              what="대본·사실·올린 그림·목소리·영상이 모두 지워져요. 이미 쓴 돈 기록은 남아요."
              disabled={busy || !deletable}
              onConfirm={async () => {
                await shortformApi.remove(sf.id);
                router.push("/shortform");
              }}
              onError={setError}
            />
          </div>
          {finishedRewrite ? (
            <p className="hint">완성한 편의 대본을 다시 쓰는 중이에요. 대본 탭의 [다시 쓰기 그만두기]를 누르면 완성한 그대로 돌아가요.</p>
          ) : (
            !deletable && <p className="hint">만드는 중이에요. 그만둔 뒤 지울 수 있어요.</p>
          )}
        </section>
      )}
      {bulk.input}
      {/* 주 버튼 띠는 화면 맨 끝에 있어야 어디로 내려도 아래에 붙어 있다(StepAction) */}
      <div ref={setDock} style={{ display: "contents" }} />
    </main>
  );
}
