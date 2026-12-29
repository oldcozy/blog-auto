"use client";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { shortformApi, type Shortform, type ShortformChange, type ShortformMood } from "@/lib/api";

import css from "../shortform.module.css";
import { stageOf, stepIndex, type Step } from "../shortformText";
import type { StepProps } from "./common";

/** 무엇을 바꾸면 무엇이 다시 만들어지는지(서버 shortform/depends.py 표가 정한다). 표에 없으면 null. */
export const changeOf = (sf: Shortform, key: ShortformChange) => sf.changes?.[key] ?? null;

/** 확인 상자에 넣는 한 줄. */
export function changeLine(sf: Shortform, key: ShortformChange): string {
  const change = changeOf(sf, key);
  if (!change) return "";
  return [
    change.remake.length ? `다시 만들 것: ${change.remake.join(", ")}.` : "",
    change.keep.length ? `그대로 둘 것: ${change.keep.join(", ")}.` : "",
  ]
    .filter(Boolean)
    .join(" ");
}

/** 조사에 딸린 줄(서버 depends._lines): 새 대본이 병맛이면 조사가 없고, 병맛에서 담백하게로 오면 조사부터 한다(#180). */
const RESEARCH = "조사";
const FACTS = "찾아 둔 사실";

/** 다시 만들 것 / 그대로 둘 것 두 줄. title을 주면 그 위에 무엇을 바꿀 때인지, mood를 주면 그 분위기로 새로 쓸 때의 줄. */
export function ChangeLines({ sf, change, title, mood }: { sf: Shortform; change: ShortformChange; title?: string; mood?: ShortformMood }) {
  const found = changeOf(sf, change);
  if (!found) return null;
  const lines = {
    remake: mood ? [...(mood === "plain" ? [RESEARCH] : []), ...found.remake.filter((x) => x !== RESEARCH)] : found.remake,
    keep: mood ? found.keep.filter((x) => x !== FACTS) : found.keep,
  };
  return (
    <div className={css.change}>
      {title && <p className={css.changeTitle}>{title}</p>}
      <dl>
        <dt>다시 만들 것</dt>
        <dd>{lines.remake.join(", ") || "없음"}</dd>
        <dt>그대로 둘 것</dt>
        <dd className={css.changeKeep}>{lines.keep.join(", ") || "없음"}</dd>
      </dl>
    </div>
  );
}

type PastStep = Extract<Step, "topic" | "script" | "visual">;
const TO: Record<PastStep, "topic" | "script" | "voice"> = { topic: "topic", script: "script", visual: "voice" };
/** 그 단계로 돌아가 할 수 있는 일(표의 줄). */
const WAYS: Record<PastStep, [ShortformChange, string][]> = {
  topic: [["topic", "다른 주제로 바꾸면"]],
  script: [
    ["text", "문장만 고치면"],
    ["script", "대본만 다시 쓰면"],
    ["research", "다시 조사하면"],
  ],
  visual: [
    ["picture", "그림 한 장을 바꾸면"],
    ["look", "그림 느낌을 바꾸면"],
    ["voice", "목소리만 바꾸면"],
  ],
};

/** 무엇을 바꾸면 무엇이 다시 만들어지는지: 지난 단계 안내와 돌아온 뒤의 "지금 할 일" 칸에 접어 둔다(#208). */
export function ChangeFold({ sf, step }: { sf: Shortform; step: PastStep }) {
  if (!sf.changes) return null;
  return (
    <details className="fold">
      <summary>무엇을 바꾸면 무엇이 다시 만들어지나요?</summary>
      <div className={css.changes}>
        {WAYS[step].filter(([change]) => change !== "research" || sf.script_mood !== "absurd").map(([change, title]) => (
          <ChangeLines key={change} sf={sf} change={change} title={title} />
        ))}
      </div>
    </details>
  );
}

/** 하는 중일 때 무엇을 기다리면 고칠 수 있는지. */
function waitLine(sf: Shortform): string {
  if (sf.rewriting || stageOf(sf) === "script") return "새 대본이 다 나오면 고칠 수 있어요. 몇 분 걸려요.";
  if (stageOf(sf) === "visual") return "그림과 목소리가 다 되면 고칠 수 있어요.";
  return "영상이 다 만들어지면 고칠 수 있어요.";
}

/**
 * 지난 단계를 볼 때 맨 위 안내(이슈 #145): 보기는 언제나 되고, 고치려면 [여기로 돌아가서 고치기]. 무엇이 다시 만들어지고 무엇이
 * 그대로인지는 접어 둔다(#208). 영상 확인의 [그림 고치기]·[대본 고치기]는 여기를 거치지 않고 바로 돌아간다. 돌아가는 것만으로는 아무것도 지워지지 않으므로 확인을 또 묻지 않는다(하는 중이면 그 일을 버리니 묻는다).
 */
export function StepBack({ sf, step, canEdit, busy, run }: Pick<StepProps, "sf" | "canEdit" | "busy" | "run"> & { step: Step }) {
  if (step !== "topic" && step !== "script" && step !== "visual") return null;
  if (!canEdit || sf.status === "cancelled" || !sf.scenes.length || stepIndex(step) >= stepIndex(stageOf(sf))) return null;
  if (sf.status === "approved") {
    return (
      <p className="notice" role="note">
        최종 승인한 편이라 보기만 할 수 있어요.
        {step === "script" && ` 대본이 마음에 안 들면 맨 아래 더보기의 [${sf.script_mood === "absurd" ? "대본 다시 쓰기" : "다시 조사하고 대본 쓰기"}]로 새로 쓸 수 있어요.`}
      </p>
    );
  }
  const back = () => run(() => shortformApi.back(sf, TO[step]));
  return (
    <section className="card" aria-labelledby="back-heading">
      <h2 id="back-heading">지난 단계를 보고 있어요</h2>
      <p className="card-sub">
        보기만 하면 아무것도 바뀌지 않아요. {sf.has_video ? "돌아가서 고쳐도 지금 영상은 새 영상이 다 만들어질 때까지 남아 있어요." : "돌아가서 고치면 바뀐 것만 다시 만들어요."}
      </p>
      {sf.working && (
        <p className="notice" role="status">
          {waitLine(sf)}
        </p>
      )}
      <div className="actions" style={{ marginTop: 12 }}>
        {sf.working ? (
          <ConfirmButton
            label="기다리지 않고 돌아가기"
            tone="cancel"
            what={
              sf.rewriting && sf.final_approved_at
                ? "지금 쓰던 대본은 버리고 이 단계로 돌아가요. 최종 승인이 풀려서 나중에 다시 눌러야 해요. 완성한 그대로 두려면 대본 탭의 [다시 쓰기 그만두기]를 눌러 주세요."
                : "지금 만들던 것은 버리고 이 단계로 돌아가요. 다 만들어 둔 것은 그대로 있어요."
            }
            disabled={busy}
            onConfirm={back}
          />
        ) : (
          <Button disabled={busy} onClick={back}>
            여기로 돌아가서 고치기
          </Button>
        )}
      </div>
      <ChangeFold sf={sf} step={step} />
    </section>
  );
}

/** 영상 확인에서 돌아가 고치는 동안 어느 단계에서나 보이는 줄: 예전 영상이 남아 있다는 것과 [돌아가기 취소]. */
export function UndoBar({ sf, canEdit, busy, run }: Pick<StepProps, "sf" | "canEdit" | "busy" | "run">) {
  if (!canEdit || !sf.undo) return null;
  const unchanged = sf.undo.unchanged && !sf.working;
  const cancel = () => run(() => shortformApi.cancelBack(sf));
  if (sf.finish?.stage === "confirmed") {
    return (
      <div className="notice" role="note">
        <p>고화질을 만들고 있어요. 저화질 초안은 그대로 남아 있어요.</p>
        <div className="actions">
          <ConfirmButton
            label="고화질 그만두기"
            tone="cancel"
            what="지금 그리던 장면은 버리고 저화질 초안으로 돌아가요. 다 그린 장면은 남아서 나중에 이어서 만들어요."
            disabled={busy}
            onConfirm={cancel}
          />
        </div>
      </div>
    );
  }
  return (
    <div className="notice" role="note">
      <p>
        {unchanged
          ? "아직 바꾼 것이 없어요. 예전 영상이 그대로 남아 있어요."
          : "예전 영상이 남아 있어요. 새 영상이 다 만들어지면 그때 바뀌어요."}
      </p>
      <div className="actions">
        {unchanged ? (
          <Button small disabled={busy} onClick={cancel}>
            돌아가기 취소
          </Button>
        ) : (
          <ConfirmButton
            label="돌아가기 취소"
            tone="cancel"
            confirmLabel="예전 영상으로 돌아가기"
            what={`고친 것을 되돌리고 예전 대본·그림·목소리·영상으로 돌아가요.${sf.working ? " 지금 만들던 것은 버려요." : ""} 그사이 새로 쓴 대본이나 올린 파일은 이전 대본으로 남아요.`}
            disabled={busy}
            onConfirm={cancel}
          />
        )}
      </div>
    </div>
  );
}
