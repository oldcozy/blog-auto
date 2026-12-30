"use client";

import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import {
  CLAIM_KIND_LABELS,
  SHORTFORM_LIMITS,
  shortformApi,
  type Shortform,
  type ShortformClaim,
  type ShortformScene,
  type ShortformScriptIssue,
  type ShortformSource,
} from "@/lib/api";

import { SHORTFORM_MUSE_VOICES } from "@/lib/api/muse";
import { DraftKept, DraftNotice, StrayDrafts, focusOpener, useDraft, usePanelFocus } from "@/lib/draft";

import css from "../shortform.module.css";
import { COLOR_LABEL, VERDICT_LABEL, colorBadge, colorCounts, plainText, secondsLabel, shotLabel, towardParticle, visibleLength, voiceWhy } from "../shortformText";
import { DraftClear } from "./DraftClear";
import { AccentPicker } from "./AccentPicker";
import type { StepProps } from "./common";
import { DollWaiting } from "./DollCard";
import { LoginHint } from "./LoginHint";
import { LookCard, lookLabel } from "./LookCard";
import { ContinueCard, ContinuesLine } from "./ContinueCard";
import { RewriteCard } from "./RewriteCard";
import { StepAction, jumpTo, type Blocked } from "./StepAction";
import { ChangeFold, ChangeLines } from "./StepBack";
import { narrationCostNote, readingEstimate } from "./NarrationCard";
import { reasonText } from "./ways";

/** 하는 중(워커 차례)이면 대본을 고칠 수 없다(서버 review.edit_scene_text). 그만둔 편·완성도 막는다. */
const WORKING_STATES = new Set([
  "topic_working", "researching", "scripting", "checking", "assets_working", "voice_working", "rendering",
]);
/** 서버는 대본 확인과 대본 승인 뒤 사람·대기 단계에서만 받는다(주제 고르기로 되돌아간 편은 안 된다). 화면은 대기 중에도 숨긴다. */
const canEditText = (sf: Shortform) =>
  sf.scenes.length > 0 &&
  (sf.status === "script_review" ||
    (Boolean(sf.script_approved_at) && !WORKING_STATES.has(sf.status) && !sf.status.endsWith("_queued") && sf.status !== "cancelled" && sf.status !== "approved"));

function safeUrl(url: string): string {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : "";
  } catch {
    return "";
  }
}

function SourceLine({ source, quote, found }: { source: ShortformSource | undefined; quote?: string; found?: boolean | null }) {
  if (!source) return <li className="muted">출처를 찾을 수 없어요</li>;
  const href = safeUrl(source.url);
  const opened = source.opened === true ? "주소 열림 ✓" : source.opened === false ? "주소 안 열림 ✗" : "";
  const quoted = found === true ? "구절 있음 ✓" : found === false ? "구절 못 찾음 ✗" : "";
  return (
    <li>
      <span>{source.org || source.title || source.url}</span>
      {(opened || quoted) && <span className="muted"> · {[opened, quoted].filter(Boolean).join(" · ")}</span>}{" "}
      {href && (
        <a href={href} target="_blank" rel="noopener noreferrer">
          출처 열기
        </a>
      )}
      {quote && <div className={css.quote}>“{quote}”</div>}
    </li>
  );
}

const URL_MAX = 1000;
/** 장면 영상·그림을 누가 넣나(#216). 기본은 AI, 다시 승인할 때는 지난번에 고른 것. */
const PICTURES = [
  { own: false, label: "AI가 만들기" },
  { own: true, label: "내가 올리기" },
];

/** field는 번호(c3·p1)가 아니라 사실·문장의 글로: 번호는 다시 조사·확인하면 새로 매겨져 주소가 다른 사실에 붙는다. */
function ConfirmBox({ field, checked, url, disabled, onChange }: { field: string; checked: boolean; url: string; disabled: boolean; onChange: (checked: boolean, url: string) => Promise<boolean> }) {
  const draft = useDraft(field, url, URL_MAX);
  return (
    <div style={{ marginTop: 8 }}>
      {!checked && (
        <input
          type="url"
          inputMode="url"
          placeholder="확인한 출처 주소(선택)"
          aria-label="확인한 출처 주소"
          disabled={disabled}
          {...draft.input}
        />
      )}
      {!checked && <DraftNotice draft={draft} />}
      <label className={css.check} style={{ marginTop: 6 }}>
        <input
          type="checkbox"
          checked={checked}
          disabled={disabled}
          onChange={async (e) => {
            const on = e.target.checked;
            if (await onChange(on, on ? draft.text.trim() : "")) draft.clear();
          }}
        />
        직접 확인함{checked && url ? <span className="muted small"> · {url}</span> : null}
      </label>
    </div>
  );
}

/** 이 사실이 대본 승인을 막는가(서버 review.script_blockers와 같은 조건). 막는 칸에는 data-todo를 달아 "확인할 곳으로 가기"가 찾아간다. */
const claimStops = (c: ShortformClaim) =>
  c.color === "red" ? c.used !== false || c.model?.verdict === "mismatch" : c.used !== false && (c.color === "yellow" ? !c.confirmed : c.color !== "green");
const issueStops = (i: ShortformScriptIssue) => i.color === "red" || (i.color === "yellow" && !i.confirmed);

/** 띠에 한 줄로 넣을 까닭: 첫 문장만, 긴 괄호 설명은 뺀다. */
const shortReason = (text: string) => `${text.split(". ")[0].replace(/\([^)]{4,}\)/g, "")}.`;

function FactCard({ sf, claim, sources, editable, busy, onConfirm, onRemove }: {
  sf: Shortform;
  claim: ShortformClaim;
  sources: Map<string, ShortformSource>;
  editable: boolean;
  busy: boolean;
  onConfirm: (id: string, checked: boolean, url: string) => Promise<boolean>;
  onRemove: (id: string) => void;
}) {
  const color = claim.color || "";
  const evidence = claim.evidence?.length
    ? claim.evidence
    : (claim.source_ids ?? []).map((id) => ({ source_id: id, quote: undefined, found: undefined }));
  const value = [claim.value, claim.unit].filter((x) => x !== undefined && x !== null && x !== "").join(" ");
  return (
    <div className={`${css.fact} ${color ? css[color] : ""}`} tabIndex={-1} data-todo={claimStops(claim) || undefined}>
      <div className={css.factHead}>
        <span className={`badge ${colorBadge(color)}`}>{color ? COLOR_LABEL[color] : "확인 전"}</span>
        <span className="muted small">
          {CLAIM_KIND_LABELS[claim.kind ?? ""] ?? "그 밖"}
          {value ? ` · ${value}` : ""}
          {claim.used === false ? " · 대본에 안 씀" : ""}
        </span>
      </div>
      <p>{claim.text}</p>
      {claim.basis && <p className="muted small">기준: {claim.basis}</p>}
      {evidence.length > 0 ? (
        <ul className={css.sources}>
          {evidence.map((e, i) => (
            <SourceLine key={`${e.source_id}-${i}`} source={sources.get(e.source_id)} quote={e.quote} found={e.found} />
          ))}
        </ul>
      ) : (
        <p className="muted small">출처 없음</p>
      )}
      {claim.model?.verdict && (
        <p className="small">
          다른 AI가 보기에: {VERDICT_LABEL[claim.model.verdict] ?? claim.model.verdict}
          {claim.model.note ? ` — ${claim.model.note}` : ""}
        </p>
      )}
      {claim.reasons && claim.reasons.length > 0 && color !== "green" && <p className="small muted">이유: {claim.reasons.join(" · ")}</p>}
      {color === "yellow" && (editable || claim.confirmed) && (
        <ConfirmBox
          field={`${sf.id}:url:${claim.text}`}
          checked={Boolean(claim.confirmed)}
          url={claim.confirmed_url ?? ""}
          disabled={!editable || busy}
          onChange={(checked, url) => onConfirm(claim.id, checked, url)}
        />
      )}
      {color === "red" && editable && (
        <>
          <p className="small" style={{ color: "var(--danger)" }}>문장만 고쳐서는 풀리지 않아요. 이 사실을 빼거나 다시 조사해 주세요.</p>
          <ConfirmButton
            label="이 사실 빼기"
            confirmLabel="빼기"
            what="사실 목록에서 지워요. 이 사실에 기댄 문장은 고쳐야 승인할 수 있어요."
            disabled={busy}
            onConfirm={() => onRemove(claim.id)}
          />
        </>
      )}
    </div>
  );
}

function IssueCard({ sf, issue, editable, busy, onConfirm }: {
  sf: Shortform;
  issue: ShortformScriptIssue;
  editable: boolean;
  busy: boolean;
  onConfirm: (id: string, checked: boolean, url: string) => Promise<boolean>;
}) {
  const color = issue.color || "";
  return (
    <div className={`${css.fact} ${color ? css[color] : ""}`} tabIndex={-1} data-todo={issueStops(issue) || undefined}>
      <div className={css.factHead}>
        <span className={`badge ${colorBadge(color)}`}>{color ? COLOR_LABEL[color] : "확인"}</span>
        <span className="muted small">대본에서 확인할 곳</span>
      </div>
      <p>{issue.message || issue.text}</p>
      {color === "yellow" && (editable || issue.confirmed) && (
        <ConfirmBox field={`${sf.id}:url:${[issue.scene_text, issue.kind, issue.text].join("|")}`} checked={Boolean(issue.confirmed)} url="" disabled={!editable || busy} onChange={(checked, url) => onConfirm(issue.id, checked, url)} />
      )}
    </div>
  );
}

/** [이 장면 빼기](#167): 한 번 묻고, 얼마나 짧아지는지 보여 준다. */
function CutButton({ sf, scene, label, busy, run, onCut }: {
  sf: Shortform;
  scene: ShortformScene;
  label: string;
  busy: boolean;
  run: StepProps["run"];
  onCut: () => void; // 번호가 당겨지므로 열어 둔 문장 고치기를 닫는다
}) {
  const total = sf.scenes.reduce((sum, s) => sum + (s.seconds ?? 0), 0);
  const gone = scene.seconds ?? 0;
  return (
    <ConfirmButton
      label={label}
      tone="cancel"
      confirmLabel="빼기"
      what={`장면 ${scene.n}을 빼면 예상 길이가 ${secondsLabel(gone)} 줄어요(${secondsLabel(total)} → ${secondsLabel(total - gone)}). 뒤 장면 번호는 당겨지고 그림은 장면을 따라가요.${
        sf.has_voice ? " 목소리는 빠진 문장까지 읽은 것이라 빼 두고, 다시 받아야 해요." : ""
      } 조사·대본은 다시 하지 않아요(0원). 승인하기 전에는 [뺀 장면 되살리기]로 돌아올 수 있어요.${sf.cut_drop_note ? ` ${sf.cut_drop_note}` : ""}`}
      disabled={busy}
      onConfirm={() => {
        onCut();
        return run(() => shortformApi.cutScene(sf, scene.n));
      }}
    />
  );
}

function SceneText({ sf, scene, editable, cuttable, editing, setEditing, onCut, busy, run }: {
  sf: Shortform;
  scene: ShortformScene;
  editable: boolean;
  cuttable: boolean;
  editing: boolean;
  setEditing: (editing: boolean) => void;
  onCut: () => void;
  busy: boolean;
  run: StepProps["run"];
}) {
  const draft = useDraft(`${sf.id}:scene:${scene.text}`, scene.text); // 번호는 장면을 빼면 당겨지므로 글로 찾는다
  const { text } = draft;
  const panel = usePanelFocus<HTMLDivElement>(editing, `scene-${scene.n}-open`);
  const length = visibleLength(text);
  const over = length > SHORTFORM_LIMITS.textMax;
  if (!editing) {
    return (
      <>
        <p className={css.sceneText}>{plainText(scene.text)}</p>
        {editable && (
          <div className="actions" style={{ marginTop: 6 }}>
            <Button id={`scene-${scene.n}-open`} small grow={false} disabled={busy} onClick={() => setEditing(true)}>
              문장 고치기
            </Button>
            <DraftKept draft={draft} />
            {cuttable &&
              (sf.cut_refusals?.[scene.n] ? (
                <span className="muted small" style={{ alignSelf: "center", flex: "1 1 140px" }}>
                  {sf.cut_refusals[scene.n]}
                </span>
              ) : (
                <CutButton sf={sf} scene={scene} label="이 장면 빼기" busy={busy} run={run} onCut={onCut} />
              ))}
          </div>
        )}
      </>
    );
  }
  return (
    <div ref={panel}>
      <label htmlFor={`scene-${scene.n}-text`} className="sr-only">
        장면 {scene.n} 문장
      </label>
      <textarea id={`scene-${scene.n}-text`} rows={3} {...draft.input} />
      <DraftNotice draft={draft} />
      <p className="hint" style={{ margin: "4px 0 0" }}>
        <span className={`char-count${over ? " over" : ""}`}>
          {length}/{SHORTFORM_LIMITS.textMax}자
        </span>{" "}
        · {sf.script_mood === "absurd" ? "실제 사람·가게·상표 이름을 넣으면 승인할 수 없어요." : sf.pasted ? "숫자를 넣으면 노랑이 돼요. 직접 확인해야 승인할 수 있어요." : "고치면 숫자와 이름을 사실 목록과 다시 맞춰 봐요(0원). 목록에 없는 숫자를 넣으면 빨강이 돼요."}
        {sf.script_approved_at ? " 저장하면 대본 확인으로 돌아가고 승인을 다시 해야 해요." : ""}
      </p>
      {(sf.has_video || sf.has_voice) && <ChangeLines sf={sf} change="text" />}
      <div className="actions" style={{ marginTop: 8 }}>
        <Button
          small
          disabled={busy || over || !text.trim() || text === scene.text}
          onClick={async () => {
            if (!(await run(() => shortformApi.editSceneText(sf, scene.n, text)))) return;
            setEditing(false);
            draft.clear();
          }}
        >
          저장
        </Button>
        <Button
          small
          disabled={busy}
          onClick={() => setEditing(false)}
        >
          닫기
        </Button>
        <DraftClear fields={[[draft, scene.text]]} inputId={`scene-${scene.n}-text`} disabled={busy} />
      </div>
    </div>
  );
}

/** 직접 써서 붙여 넣은 대본(#211)의 첫 줄. */
function PastedLine({ sf, total }: { sf: Shortform; total: number }) {
  return (
    <p className="card-sub">
      <span className="badge draft">직접 쓴 대본</span> 문장은 직접 쓴 그대로예요. 장면 {sf.scenes.length}개, 예상 길이 {secondsLabel(total)}
    </p>
  );
}

/** 병맛 대본(#180)의 머리: 사실 확인 대신 지어낸 이야기라는 것과, 따로 부른 Claude가 따져 본 결과(이어짐·커짐·끝). */
function AbsurdHead({ sf, total }: { sf: Shortform; total: number }) {
  const story = sf.research.story ?? {};
  const verdict = story.verdict ?? [];
  const plot = story.plots?.[(story.picked ?? 1) - 1]?.line;
  const others = (story.plots ?? []).filter((_, index) => index !== (story.picked ?? 1) - 1);
  return (
    <>
      {sf.pasted ? (
        <PastedLine sf={sf} total={total} />
      ) : (
        <p className="card-sub">
          <span className="badge draft">지어낸 이야기</span> 사실이 아니라서 사실 확인은 하지 않았어요. 장면 {sf.scenes.length}개, 예상 길이 {secondsLabel(total)}
        </p>
      )}
      <ContinuesLine sf={sf} />
      {verdict.length > 0 && (
        <div style={{ margin: "12px 0" }}>
          <h3 style={{ margin: 0 }}>이야기가 되는지 따져 봤어요</h3>
          {sf.pasted && <p className="hint">참고로만 보세요. 문장은 저절로 바뀌지 않아요.</p>}
          {story.edited && <p className="hint">문장을 고치기 전 대본을 따져 본 결과예요.</p>}
          <ul className={css.verdict}>
            {verdict.map((item) => (
              <li key={item.key}>
                <span className={`badge ${item.ok ? "approved" : "failed"}`}>
                  {item.label} {item.ok ? "좋아요" : "아쉬워요"}
                </span>
                <span>{item.text}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {plot && (
        <details className="fold">
          <summary>고른 줄거리와 버린 줄거리</summary>
          <p>{plot}</p>
          {story.picked_why && <p className="card-sub">고른 이유: {story.picked_why}</p>}
          <ul className="muted small" style={{ paddingLeft: 18 }}>
            {others.map((one) => (
              <li key={one.line}>
                {one.line}
                {one.weak ? ` (아쉬운 점: ${one.weak})` : ""}
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

/** 대본·사실(설계 6-4): 지금 할 일([대본 승인], #208) → 대본(왼쪽 장면 문장, 오른쪽 사실 카드) → 그림 느낌 → 첫마디·다시 쓰기(접음). */
export function ScriptStep({ sf, canEdit, busy, run, onError, dock }: StepProps) {
  const absurd = sf.script_mood === "absurd";
  const claims = (sf.research.claims ?? []).filter(Boolean);
  const issues = (sf.research.script_issues ?? []).filter(Boolean);
  const sources = new Map((sf.research.sources ?? []).map((s) => [s.id, s]));
  const byId = new Map(claims.map((c) => [c.id, c]));
  const reviewing = sf.status === "script_review";
  const unfilled = Boolean(sf.pasted && !sf.pasted.filled); // 붙여 넣은 대본에 그림 지시를 아직 못 채웠다(#211): 승인 대신 [다시 하기]
  // "승인하면 목소리도 바로 맡기기"(#122): 건드리지 않았으면 지난 선택을 따른다
  const [voicePick, setVoicePick] = useState<boolean | null>(null);
  const [editingScene, setEditingScene] = useState<number | null>(null);
  // 저장하면 문장이 바뀌어 그 장면 칸이 새로 그려진다(key=문장): 닫힌 뒤 초점은 여기서 [문장 고치기]로 돌려준다(#198)
  const edited = useRef(editingScene);
  useEffect(() => {
    if (edited.current !== null && editingScene === null) focusOpener(`scene-${edited.current}-open`);
    edited.current = editingScene;
  }, [editingScene]);
  const reuse = sf.narration?.reuse ?? "";
  const coming = reuse === "coming"; // 뮤즈가 이미 이 대본을 읽고 있다: 두 번 맡기지 않는다(#136)
  const haveVoice = reuse === "in_use" || reuse === "received";
  const [ownPick, setOwnPick] = useState<boolean | null>(null);
  const own = ownPick ?? sf.options.own_pictures === true;
  const withVoice = !coming && (voicePick ?? sf.narration?.auto_default ?? false);
  const voicePlan = SHORTFORM_MUSE_VOICES.find((v) => v.key === sf.narration?.voice);
  const editableText = canEdit && canEditText(sf);
  const confirmable = canEdit && reviewing;
  const counts = colorCounts(claims);
  const total = sf.scenes.reduce((sum, s) => sum + (s.seconds ?? 0), 0);
  const linked = new Set(sf.scenes.flatMap((s) => s.claim_ids ?? []));
  const loose = claims.filter((c) => !linked.has(c.id) && (c.used !== false || c.color === "red" || c.detached));
  const looseIssues = issues.filter((i) => !sf.scenes.some((s) => s.n === i.scene));
  const story = sf.research.story ?? {};
  const warnings = (story.warnings ?? []).filter((w) => !sf.script_blockers.includes(w)); // 승인을 막는 것은 승인 칸에만 보인다(#183)
  const dropped = (story.drop ?? []).filter((d) => byId.has(d.id) && !linked.has(d.id));
  const confirm = (id: string, checked: boolean, url: string) => run(() => shortformApi.confirm(sf, id, checked, url));

  const removeClaim = (id: string) => run(() => shortformApi.removeClaim(sf, id));

  // 검토가 "넘기고 싶은 장면"이라고 한 줄 옆에 바로 빼기(#167). 뺄 수 없는 장면이면 문장 고치기로
  const skips = new Map((story.review?.items ?? []).filter((i) => i.kind === "skip").map((i) => [i.text, i.scenes]));
  const openEditor = (n: number) => {
    setEditingScene(n);
    document.getElementById(`scene-row-${n}`)?.scrollIntoView({ block: "center" });
  };

  if (!sf.scenes.length) {
    return (
      <section className="card">
        <h2>{sf.mood === "absurd" ? "대본" : "대본·사실"}</h2>
        {sf.mood === "absurd" && <ContinuesLine sf={sf} />}
        <p className="card-sub">{sf.topic_approved_at ? `대본을 쓰는 중이에요. 끝나면 여기에 ${sf.mood === "absurd" ? "장면이" : "장면과 사실이"} 나와요.` : "주제를 먼저 정해 주세요."}</p>
      </section>
    );
  }

  const voiceCheck = sf.narration?.connected && !coming && (
    <label className="check-row" style={{ marginTop: 12 }}>
      <input type="checkbox" checked={withVoice} disabled={busy} onChange={(e) => setVoicePick(e.target.checked)} />
      {haveVoice ? "승인하면 목소리를 새로 맡기기" : "승인하면 목소리도 바로 맡기기"}
      <span className="hint">
        {readingEstimate(sf.narration)} {voicePlan?.label}. {voiceWhy(sf.narration, sf.narration.voice)}
        {narrationCostNote(sf.narration, sf.narration.voice)}
      </span>
    </label>
  );

  // 막는 까닭이 있는 곳: 사실·대본에서 확인할 곳이면 그 칸, 병맛 대본의 실제 이름·베낀 말이면 그 장면이나 제목
  const wayOut = (): Blocked["way"] => {
    if (claims.some(claimStops) || issues.some(issueStops)) {
      return { label: "확인할 곳으로 가기", go: () => jumpTo(document.querySelector<HTMLElement>("[data-todo]")) };
    }
    for (const reason of sf.script_blockers) {
      const words = (/“([^”]+)”/.exec(reason)?.[1] ?? "").split(/, |·/).filter(Boolean);
      const at = sf.scenes.find((scene) => words.some((word) => plainText(scene.text).includes(word)));
      if (at) return { label: `장면 ${at.n}${towardParticle(at.n)} 가기`, go: () => jumpTo(`scene-row-${at.n}`) };
      if (!sf.script_topic && words.some((word) => sf.title.includes(word))) return { label: "제목 고치러 가기", go: () => jumpTo("title-open") };
    }
    return undefined;
  };
  const blocked: Blocked | undefined = sf.script_blockers.length
    ? {
        why: sf.script_blockers.map((reason) => (
          <span key={reason}>
            {reason}
            <LoginHint text={reason} />
          </span>
        )),
        short: `${shortReason(sf.script_blockers[0])}${sf.script_blockers.length > 1 ? ` (까닭 ${sf.script_blockers.length}가지)` : ""}`,
        way: wayOut(),
      }
    : undefined;

  return (
    <>
      {sf.rewriting && <RewriteCard sf={sf} canEdit={canEdit} busy={busy} run={run} />}
      {confirmable && unfilled && (
        <StepAction
          busy={busy}
          dock={dock}
          todo="그림 지시 채우기"
          starts="문장은 직접 쓴 그대로 있어요. 말하는 이와 그림 지시를 채우면 승인할 수 있어요(0원, 몇 분 걸려요)."
          button={{ label: "다시 하기", press: () => run(() => shortformApi.fillPasted(sf)) }}
        >
          {sf.pasted?.error && (
            <p className="notice warn" role="note">
              {sf.pasted.error}
              <LoginHint text={sf.pasted.error} />
            </p>
          )}
        </StepAction>
      )}
      {confirmable && !unfilled && (
        <StepAction
          busy={busy}
          dock={dock}
          todo="대본 읽고 승인하기"
          starts={
            blocked
              ? "확인할 곳을 보고 나면 승인할 수 있어요."
              : `대본을 읽고 고칠 문장이 있으면 먼저 고쳐 주세요. 승인하면: ${
                  own ? sf.approve_line_own || "AI가 만들기 시작하지 않아요." : `${sf.approve_line || "그림을 만들기 시작해요."} 올린 영상 조각·그림·글자 카드만 쓰면 돈이 들지 않아요.`
                }`
          }
          blocked={blocked}
          button={{
            label: "대본 승인",
            press: () => run(() => shortformApi.approveScript(sf, voiceCheck ? withVoice : undefined, own ? "own" : "ai")),
            // 띠는 문장을 고치는 중에도 보인다: 저장하지 않은 글을 두고 승인하지 않게 한 번 묻는다
            confirm:
              editingScene !== null
                ? { what: `장면 ${editingScene}의 문장을 고치는 중이에요. 저장하지 않은 글은 대본에 들어가지 않아요.`, label: "저장하지 않고 승인" }
                : undefined,
          }}
        >
          <h3 id="pictures-heading" style={{ margin: "12px 0 0" }}>
            장면 영상은 누가 넣을까요?
          </h3>
          <div className={css.chips} role="radiogroup" aria-labelledby="pictures-heading">
            {PICTURES.map((item) => (
              <button key={item.label} type="button" className="chip" role="radio" aria-checked={own === item.own} disabled={busy} onClick={() => setOwnPick(item.own)}>
                {item.label}
              </button>
            ))}
          </div>
          <p className="hint">
            그림 느낌: {lookLabel(sf.picture_look.look)}{" "}
            <button type="button" className={`link-btn ${css.stepWay}`} onClick={() => jumpTo("look-heading")}>
              바꾸기
            </button>
          </p>
          {haveVoice && (
            <p className="notice" role="status">
              이미 받은 목소리를 그대로 써요. 읽는 말을 고치면 새로 받아야 해요.
            </p>
          )}
          {coming && (
            <p className="notice" role="status">
              뮤즈에게 맡긴 목소리를 그대로 기다려요. 다시 맡기지 않아요.
            </p>
          )}
          {voiceCheck && (haveVoice ? (
            <details style={{ marginTop: 12 }}>
              <summary>목소리를 새로 받고 싶을 때</summary>
              {voiceCheck}
            </details>
          ) : (
            voiceCheck
          ))}
          {!own && !sf.undo?.unchanged && <DollWaiting sf={sf} />}
          {!absurd && !sf.pasted && (
            <div className="actions" style={{ marginTop: 12 }}>
              <Button small grow={false} disabled={busy} onClick={() => run(() => shortformApi.recheck(sf))}>
                다시 확인
              </Button>
            </div>
          )}
          {sf.undo && <ChangeFold sf={sf} step="script" />}
        </StepAction>
      )}
      <section className="card" aria-labelledby="script-heading">
        <h2 id="script-heading">{absurd || sf.pasted ? "대본" : "대본 · 사실 확인"}</h2>
        {absurd ? (
          <AbsurdHead sf={sf} total={total} />
        ) : sf.pasted ? (
          <>
            <PastedLine sf={sf} total={total} />
            {issues.length > 0 && (
              <p className="card-sub">
                조사하지 않은 대본이라 숫자와 이름을 직접 확인해 주세요. 확인할 곳 {issues.length}개 가운데 {issues.filter((i) => !issueStops(i)).length}개를 확인했어요.
              </p>
            )}
          </>
        ) : (
          <p className="card-sub">
            사실 {counts.total}개: 초록 {counts.green} · 노랑 {counts.yellow} · 빨강 {counts.red}
            {counts.unchecked ? ` · 확인 전 ${counts.unchecked}` : ""} · 예상 길이 {secondsLabel(total)}
          </p>
        )}
        {confirmable && story.new_title && (
          <div className="notice" role="note">
            <p style={{ margin: "0 0 4px", fontWeight: 800 }}>제목을 “{story.new_title}”로 바꿀까요?</p>
            <p style={{ margin: 0 }}>{story.new_title_why === "name" ? "지금 제목에는 실제 이름이 있어서 승인할 수 없어요." : absurd ? "지은 이야기에 더 잘 맞는 제목이에요." : "지금 제목은 여러 가지를 늘어놓게 만들어서, 이 질문 하나에 답하는 대본을 썼어요."} 대본은 바뀌지 않아요.</p>
            <div className="actions">
              <Button small disabled={busy} onClick={() => run(() => shortformApi.chooseTitle(sf, true))}>
                이 제목으로 바꾸기
              </Button>
              <Button small disabled={busy} onClick={() => run(() => shortformApi.chooseTitle(sf, false))}>
                지금 제목 그대로
              </Button>
            </div>
          </div>
        )}
        {warnings.length > 0 && (
          <div className="notice warn" role="note">
            <p style={{ margin: "0 0 4px", fontWeight: 800 }}>읽어 보고 고치면 좋은 곳(승인은 할 수 있어요)</p>
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {warnings.map((warning) => (
                <li key={warning}>
                  {warning}
                  {confirmable && skips.has(warning) && (
                    <div className="actions" style={{ margin: "6px 0 8px" }}>
                      {sf.scenes
                        .filter((scene) => skips.get(warning)?.includes(scene.n))
                        .map((scene) =>
                          sf.cut_refusals?.[scene.n] ? (
                            <Button key={scene.text} small grow={false} disabled={busy} onClick={() => openEditor(scene.n)}>
                              장면 {scene.n} 문장 고치기
                            </Button>
                          ) : (
                            <CutButton key={scene.text} sf={sf} scene={scene} label={`장면 ${scene.n} 빼기`} busy={busy} run={run} onCut={() => setEditingScene(null)} />
                          ),
                        )}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
        {confirmable && sf.previous_script?.cut && (
          <div className="notice" role="status">
            <p style={{ margin: 0 }}>장면을 하나 뺐어요. 승인하기 전에는 빼기 전 대본으로 되살릴 수 있어요.</p>
            <div className="actions">
              <ConfirmButton
                label="뺀 장면 되살리기"
                tone="cancel"
                confirmLabel="되살리기"
                what="빼기 바로 전 대본·그림·목소리로 돌아가요. 그 뒤에 고친 것은 이전 대본으로 남아요."
                disabled={busy}
                onConfirm={() => run(() => shortformApi.previousScript(sf))}
              />
            </div>
          </div>
        )}
        {editableText && (
          <StrayDrafts prefix={`${sf.id}:scene:`} texts={sf.scenes.map((s) => s.text)} why="문장이 바뀌거나 빠진 장면에 적던 글이에요. 대본에 넣지 않았어요." />
        )}
        <ol className={css.sceneList}>
          {sf.scenes.map((scene) => {
            const facts = (scene.claim_ids ?? []).map((id) => byId.get(id)).filter((c): c is ShortformClaim => Boolean(c));
            const sceneIssues = issues.filter((i) => i.scene === scene.n);
            return (
              <li key={scene.n} id={`scene-row-${scene.n}`} tabIndex={-1} className={absurd ? `${css.sceneRow} ${css.sceneSolo}` : css.sceneRow}>
                <div>
                  <div className={css.sceneHead}>
                    <strong>장면 {scene.n}</strong>
                    {scene.part && <span>{scene.part}</span>}
                    {scene.seconds ? <span>{secondsLabel(scene.seconds)}</span> : null}
                    {shotLabel(scene.visual?.shot) && <span title={scene.visual?.setting || undefined}>{shotLabel(scene.visual?.shot)}</span>}
                  </div>
                  <SceneText
                    key={scene.text}
                    sf={sf}
                    scene={scene}
                    editable={editableText}
                    cuttable={confirmable}
                    editing={editingScene === scene.n}
                    setEditing={(on) => setEditingScene(on ? scene.n : null)}
                    onCut={() => setEditingScene(null)}
                    busy={busy}
                    run={run}
                  />
                  {scene.speaker && <p className="muted small" style={{ margin: "6px 0 0" }}>말하는 이: {scene.speaker}</p>}
                  {scene.gag && <p className="muted small" style={{ margin: "6px 0 0", overflowWrap: "anywhere" }}>화면 속 장난: {scene.gag}</p>}
                  {scene.visual?.change && (
                    <p className="muted small" style={{ margin: "6px 0 0", overflowWrap: "anywhere" }}>그림: {scene.visual.change}</p>
                  )}
                  {scene.picture_stale && <p className="small" style={{ margin: "2px 0 0" }}>그림은 승인하면 새 문장에 맞춰요</p>}
                  {scene.picture_note && <p className="small" role="note" style={{ margin: "2px 0 0", overflowWrap: "anywhere" }}>{reasonText(sf, scene.picture_note, canEdit, false)}<LoginHint text={scene.picture_note} /></p>}
                  <AccentPicker sf={sf} scene={scene} editable={confirmable} busy={busy} run={run} />
                </div>
                {!absurd && (
                  <div className={css.facts}>
                    {facts.length === 0 && sceneIssues.length === 0 && <p className="muted small" style={{ margin: 0 }}>{sf.pasted ? "확인할 숫자나 이름이 없어요." : "이 장면에 붙은 사실이 없어요."}</p>}
                    {facts.map((claim) => (
                      <FactCard key={claim.id} sf={sf} claim={claim} sources={sources} editable={confirmable} busy={busy} onConfirm={confirm} onRemove={removeClaim} />
                    ))}
                    {sceneIssues.map((issue) => (
                      <IssueCard key={issue.id} sf={sf} issue={issue} editable={confirmable} busy={busy} onConfirm={confirm} />
                    ))}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
        {dropped.length > 0 && (
          <details className="fold">
            <summary>버린 사실 {dropped.length}개</summary>
            <p className="card-sub">찾았지만 이야기에 필요 없어 대본에 쓰지 않은 사실이에요.</p>
            <ul className={css.sources}>
              {dropped.map((d) => (
                <li key={d.id}>
                  {byId.get(d.id)?.text}
                  {d.why && <span className="muted"> — {d.why}</span>}
                </li>
              ))}
            </ul>
          </details>
        )}
      </section>

      {(loose.length > 0 || looseIssues.length > 0) && (
        <section className="card" aria-labelledby="loose-heading">
          <h2 id="loose-heading">장면에 안 붙은 사실</h2>
          <div className={css.facts}>
            {loose.map((claim) => (
              <FactCard key={claim.id} sf={sf} claim={claim} sources={sources} editable={confirmable} busy={busy} onConfirm={confirm} onRemove={removeClaim} />
            ))}
            {looseIssues.map((issue) => (
              <IssueCard key={issue.id} sf={sf} issue={issue} editable={confirmable} busy={busy} onConfirm={confirm} />
            ))}
          </div>
        </section>
      )}

      {reviewing && canEdit && <LookCard sf={sf} editable busy={busy} run={run} />}

      {!sf.rewriting && <RewriteCard sf={sf} canEdit={canEdit} busy={busy} run={run} />}
      {!sf.final_approved_at && <ContinueCard sf={sf} canEdit={canEdit} busy={busy} onError={onError} />}
    </>
  );
}
