"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import {
  ANGLE_LABELS,
  ApiError,
  DEFAULT_INTERESTS,
  SHORTFORM_LIMITS,
  isConflict,
  shortformApi,
  type Shortform,
  type ShortformMood,
  type ShortformUsage,
} from "@/lib/api";
import { DraftNotice, useDraft } from "@/lib/draft";
import { usePolling } from "@/lib/poll";
import { readJson, writeJson } from "@/lib/storage";

import { StepAction } from "../[id]/StepAction";
import { LongTopic } from "../LongTopic";
import { MoodPicker } from "../MoodPicker";
import { PasteFields } from "../PasteFields";
import { checkPaste } from "../pasteText";
import css from "../shortform.module.css";
import { UsageCard } from "../UsageCard";

/** 지난번 관심 분야(이 브라우저에만 기억한다. 12-21 [메인]: 기본 4개에서 시작). */
const INTERESTS_KEY = "blog-auto:shortform-interests";

const FROM = [
  { key: "topic", label: "주제 한 줄" },
  { key: "script", label: "써 둔 대본" },
] as const;

const angleLabel = (angle?: string) => (angle && angle in ANGLE_LABELS ? ANGLE_LABELS[angle as keyof typeof ANGLE_LABELS] : "");

/** useSearchParams는 Suspense 안에서 읽어야 한다(Next). */
export default function NewShortformPage() {
  return (
    <Suspense fallback={<main><p className="muted">불러오는 중…</p></main>}>
      <NewShortform />
    </Suspense>
  );
}

/**
 * 새 숏폼(이슈 #85 ②). 기본은 주제 한 줄을 적고 분위기를 고른 뒤(#180) [시작] = 주제 승인(바로 조사로, 병맛이면 바로 대본으로).
 * 병맛은 주제를 비우고 누르면 소재 5개를 먼저 받는다(관심 분야는 쓰지 않는다).
 * 써 둔 대본이 있으면(#211) 주제 대신 대본을 붙여 넣는다: 한 줄이 장면 하나, 문장은 그대로, 바로 대본 확인으로.
 * [AI 후보 5개 받기]는 보조: 관심 분야 목록 안에서 후보를 받는다. 받는 동안 만든 숏폼 번호를 주소(?id=)에 남겨,
 * 새로 고쳐도 이어 보고, 기다리는 중에도 직접 쓴 주제로 그 숏폼을 시작한다(새로 만들지 않아 하루 편 수를 두 번 세지 않는다).
 */
function NewShortform() {
  const router = useRouter();
  const params = useSearchParams();
  const pendingId = Number(params.get("id")) || null;
  const topic = useDraft("new:topic", "", SHORTFORM_LIMITS.seedMax);
  const [mood, setMood] = useState<ShortformMood>("plain");
  const [interests, setInterests] = useState<string[]>(DEFAULT_INTERESTS);
  const newInterest = useDraft("new:interest", "", SHORTFORM_LIMITS.interestMax);
  const [usage, setUsage] = useState<ShortformUsage | null>(null);
  const [pending, setPending] = useState<Shortform | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const candidateTitle = picked === null ? "" : (pending?.candidates[picked]?.title ?? "").slice(0, SHORTFORM_LIMITS.titleMax);
  const pickedTitle = useDraft(
    `${pendingId ?? 0}:candidate:${candidateTitle}`, // 후보를 다시 받으면 같은 번호가 다른 후보다
    candidateTitle,
    SHORTFORM_LIMITS.titleMax,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [from, setFrom] = useState<"topic" | "script">("topic"); // 무엇으로 시작하나
  const script = useDraft("new:paste");
  const scriptTitle = useDraft("new:paste-title", "", SHORTFORM_LIMITS.titleMax);
  const [scriptMood, setScriptMood] = useState<ShortformMood>("plain");
  const [dock, setDock] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (script.restored) setFrom("script"); // 붙여 넣다 만 대본이 있으면 그 칸부터
  }, [script.restored]);
  const [missing, setMissing] = useState(false); // ?id=의 숏폼이 없거나 남의 것

  useEffect(() => {
    const saved = readJson<string[]>(INTERESTS_KEY);
    if (Array.isArray(saved) && saved.every((x) => typeof x === "string")) setInterests(saved);
    shortformApi
      .usage()
      .then(setUsage)
      .catch(() => setUsage(null));
  }, []);

  function saveInterests(next: string[]) {
    setInterests(next);
    writeJson(INTERESTS_KEY, next);
  }

  function addInterest() {
    const text = newInterest.text.split(/\s+/).filter(Boolean).join(" ");
    if (!text) return;
    if (text.length > SHORTFORM_LIMITS.interestMax) {
      setError(`관심 분야는 ${SHORTFORM_LIMITS.interestMax}자까지예요.`);
      return;
    }
    if (!interests.includes(text)) saveInterests([...interests, text].slice(0, SHORTFORM_LIMITS.interestsMax));
    newInterest.clear();
    setError("");
  }

  // 후보를 받는 중이면 다시 읽기(주제 고르기가 되거나 이미 시작했으면 멈춤)
  const waiting = pending ? pending.status === "topic_queued" || pending.status === "topic_working" : Boolean(pendingId);
  usePolling(
    async (live) => {
      let data: Shortform;
      try {
        data = await shortformApi.get(pendingId!);
      } catch (e) {
        // 없거나(404) 볼 수 없으면(403) 다시 읽지 않는다
        if (e instanceof ApiError && (e.status === 404 || e.status === 403)) {
          if (live()) setMissing(true);
          return false;
        }
        throw e;
      }
      if (!live()) return false;
      if (!data.can_edit) {
        setMissing(true); // 남의 숏폼은 여기서 이어 만들 수 없다(보기는 목록에서)
        return false;
      }
      if (pending === null) setMood(data.mood); // 새로 고친 화면은 그 편에 고른 분위기부터
      setPending(data);
      if (data.topic_approved_at) {
        router.replace(`/shortform/${data.id}`);
        return false;
      }
      return data.status === "topic_queued" || data.status === "topic_working";
    },
    3000,
    { enabled: pendingId !== null && !missing && (waiting || pending === null), key: pendingId },
  );

  useEffect(() => setMissing(false), [pendingId]);

  async function run<T>(action: () => Promise<T>): Promise<T | null> {
    setBusy(true);
    setError("");
    try {
      return await action();
    } catch (e) {
      setError(isConflict(e) ? `${(e as Error).message} 화면을 새로 고쳐 주세요.` : (e as Error).message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  const topicText = topic.text.trim();
  const absurd = mood === "absurd";

  /** 후보를 받는 동안 워커가 상태를 바꾸면(updated_at이 바뀜) 409가 날 수 있다. 새로 읽어 한 번만 다시 한다. */
  async function onFresh(action: (sf: Shortform) => Promise<Shortform>): Promise<Shortform> {
    try {
      return await action(pending!);
    } catch (e) {
      if (!isConflict(e)) throw e;
      const fresh = await shortformApi.get(pending!.id);
      setPending(fresh);
      return action(fresh);
    }
  }

  /** [시작] = 주제 승인. 후보를 받던 숏폼이 있으면 그것을 직접 쓴 주제로 시작한다(새로 만들지 않는다). */
  async function start() {
    const made = await run(() =>
      pending && !pending.topic_approved_at
        ? onFresh((sf) => shortformApi.approveTopic(sf, { topic: topicText, title: topicText.slice(0, SHORTFORM_LIMITS.titleMax), mood }))
        : shortformApi.create({ seed: topicText, mood }),
    );
    if (made) topic.clear();
    if (made) router.push(`/shortform/${made.id}`);
  }

  const check = checkPaste(script.text, scriptMood);
  async function startPasted(): Promise<boolean> {
    const data = { text: script.text, title: scriptTitle.text.trim(), mood: scriptMood };
    const made = await run(() => (pending && !pending.topic_approved_at ? onFresh((sf) => shortformApi.paste(sf, data)) : shortformApi.createPasted(data)));
    if (!made) return false;
    script.clear();
    scriptTitle.clear();
    router.push(`/shortform/${made.id}`);
    return true;
  }

  async function suggest() {
    const made = await run(() =>
      pending && pending.status === "topic_wait"
        ? shortformApi.topics(pending, absurd || pending.mood !== mood ? { mood, seed: topicText } : {})
        : shortformApi.create({ seed: topicText, suggest: true, interests, mood }),
    );
    if (made) {
      setPending(made);
      setPicked(null);
      router.replace(`/shortform/new?id=${made.id}`);
    }
  }

  async function startPicked() {
    if (!pending || picked === null) return;
    const candidate = pending.candidates[picked];
    const title = pickedTitle.text.trim();
    const made = await run(() =>
      title && title !== candidate.title
        ? onFresh((sf) =>
            shortformApi.approveTopic(sf, {
              topic: candidate.summary || title,
              title,
              angle: (candidate.angle as keyof typeof ANGLE_LABELS) || "",
              mood,
            }),
          )
        : onFresh((sf) => shortformApi.approveTopic(sf, { candidate: picked + 1, mood })),
    );
    if (made) {
      topic.clear();
      pickedTitle.clear();
    }
    if (made) router.push(`/shortform/${made.id}`);
  }

  // 다른 분위기로 받은 후보는 보이지 않는다
  const candidates = pending?.status === "topic_wait" && pending.mood === mood ? pending.candidates : [];
  // 후보를 받는(받은) 숏폼이 있으면 관심 분야는 그 숏폼에 이미 들어갔다: 바꾸면 다음 새 숏폼부터(12-21 [메인] 검토 3)
  const interestsLocked = pendingId !== null;

  if (missing) {
    return (
      <main>
        <Link href="/shortform" className="back">
          숏폼
        </Link>
        <div className="card empty">
          <p>찾을 수 없어요. 지워졌거나 다른 사람의 숏폼이에요.</p>
          <Link href="/shortform" className="btn primary">
            숏폼 목록으로
          </Link>
        </div>
      </main>
    );
  }

  return (
    <main>
      <Link href="/shortform" className="back">
        숏폼
      </Link>
      <div className="page-head">
        <h1>새 숏폼</h1>
        <p className="page-lead">주제만 적어도 되고, 써 둔 대본을 넣어도 돼요. 대본까지는 돈이 들지 않아요.</p>
      </div>
      <UsageCard usage={usage} />
      {error && (
        <p className="notice error" role="alert" id="step-alert" tabIndex={-1}>
          {error}
        </p>
      )}

      <section className="card" aria-labelledby="from-heading">
        <h2 id="from-heading">무엇으로 시작할까요?</h2>
        <div className={css.chips} role="radiogroup" aria-labelledby="from-heading">
          {FROM.map((item) => (
            <button key={item.key} type="button" className="chip" role="radio" aria-checked={from === item.key} disabled={busy} onClick={() => setFrom(item.key)}>
              {item.label}
            </button>
          ))}
        </div>
        {from === "script" ? (
          <>
            <PasteFields id="sf-script" script={script} title={scriptTitle} mood={scriptMood} check={check} disabled={busy} onMood={setScriptMood} />
            <p className="hint" style={{ margin: "12px 0 0" }}>
              문장은 바꾸지 않아요. 바로 대본 확인으로 가고, 거기서 고치거나 승인해요.
            </p>
            <StepAction
              bare
              busy={busy}
              dock={dock}
              blocked={
                !check.count || check.problems.length
                  ? { why: [], short: check.problems[0] ?? "대본을 붙여 넣으면 시작할 수 있어요." }
                  : undefined
              }
              button={{ label: "이 대본으로 시작", press: startPasted }}
            />
          </>
        ) : (
          <>
            <p className="card-sub">
              {absurd ? "예: 강아지가 대신 출근했다 · 집주인이 비둘기다" : "예: 엘리베이터 닫힘 버튼은 정말 작동할까? · 라면 봉지는 왜 은색일까"}
            </p>
            <label htmlFor="sf-topic" className="sr-only">
              주제 한 줄
            </label>
            <textarea
              id="sf-topic"
              rows={2}
              placeholder="주제 한 줄"
              {...topic.input}
            />
            <DraftNotice draft={topic} />
            <LongTopic topic={topic.text} />
            <MoodPicker
              id="mood-heading"
              mood={mood}
              disabled={busy || waiting}
              onChange={(next) => {
                setMood(next);
                setPicked(null);
              }}
            />
            <p className="hint" style={{ margin: "12px 0 0" }}>
              {absurd && !topicText
                ? "주제를 비워 두면 소재 5개를 먼저 내 드려요. 그 가운데 하나를 고르면 대본을 써요."
                : `[시작]을 누르면 이 주제로 바로 ${absurd ? "이야기를 지어 대본을 써요" : "출처 있는 사실을 모으고 대본을 써요"}.`}
            </p>
            <div className="actions" style={{ marginTop: 12 }}>
              {(!absurd || topicText) && (
                <Button kind={picked === null ? "primary" : "secondary"} disabled={busy || !topicText} onClick={start}>
                  {busy ? "시작하는 중…" : "시작"}
                </Button>
              )}
              {absurd && (
                <Button kind={topicText || candidates.length ? "secondary" : "primary"} disabled={busy || waiting} onClick={suggest}>
                  {waiting ? "소재를 고르는 중…" : `${topicText ? "이 방향으로 " : candidates.length ? "다른 " : ""}소재 5개 받기`}
                </Button>
              )}
            </div>
          </>
        )}
      </section>

      {from === "topic" && (!absurd || pendingId !== null) && (
        <details className="card" open={Boolean(pendingId)}>
          <summary>
            <strong>{absurd ? "이야기 소재 5개" : "주제가 안 떠오르면: AI 후보 5개 받기"}</strong>
          </summary>
          <p className="card-sub" style={{ marginTop: 8 }}>
            {absurd ? "하나를 고르고 제목을 다듬은 뒤 시작해요." : "아래 관심 분야 안에서만 후보를 내요. 위에 적은 한 줄이 있으면 방향으로 써요."}
          </p>
          {!absurd && (
            <>
              <div className={css.chips} aria-label="관심 분야">
                {interests.map((item) => (
                  <button
                    key={item}
                    type="button"
                    className="chip"
                    disabled={busy || interestsLocked || interests.length <= 1}
                    aria-label={interestsLocked ? item : `${item} 빼기`}
                    onClick={() => saveInterests(interests.filter((x) => x !== item))}
                  >
                    {item}
                    {!interestsLocked && (
                      <span className={css.chipRemove} aria-hidden="true">
                        ×
                      </span>
                    )}
                  </button>
                ))}
              </div>
              <div className={css.addRow}>
                <label htmlFor="sf-interest" className="sr-only">
                  관심 분야 더하기
                </label>
                <input
                  id="sf-interest"
                  type="text"
                  {...newInterest.input}
                  placeholder="관심 분야 더하기"
                  disabled={interestsLocked || interests.length >= SHORTFORM_LIMITS.interestsMax}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                      e.preventDefault();
                      addInterest();
                    }
                  }}
                />
                <Button small grow={false} disabled={interestsLocked || !newInterest.text.trim()} onClick={addInterest}>
                  더하기
                </Button>
              </div>
              <DraftNotice draft={newInterest} />
              {interestsLocked ? (
                <p className="hint" style={{ margin: "6px 0 0" }}>
                  이 숏폼의 후보는 처음 받을 때의 관심 분야로 받아요. 관심 분야 바꾸기는 다음 새 숏폼부터 적용돼요.
                </p>
              ) : (
                <p className="hint" style={{ margin: "6px 0 0" }}>
                  {interests.length}/{SHORTFORM_LIMITS.interestsMax}개 · 이 브라우저에 기억해요.{" "}
                  <button type="button" className="link-btn" style={{ padding: 0 }} onClick={() => saveInterests(DEFAULT_INTERESTS)}>
                    처음 목록으로
                  </button>
                </p>
              )}
            </>
          )}

          {waiting ? (
            <p className="notice" role="status">
              <span className="badge generating">후보 만드는 중</span> 1~2분쯤 걸려요. 기다리는 동안 위에 주제를 적고 [시작]해도 돼요.
            </p>
          ) : (
            !absurd && (
              <div className="actions" style={{ marginTop: 12 }}>
                <Button disabled={busy} onClick={suggest}>
                  {candidates.length ? "다른 후보 5개 받기" : "AI 후보 5개 받기"}
                </Button>
              </div>
            )
          )}
          {pending?.error && !waiting && <p className="notice warn">{pending.error}</p>}

          {candidates.length > 0 && (
            <>
              <ul className={css.pickList} aria-label="주제 후보">
                {candidates.map((c, index) => (
                  <li key={`${index}-${c.title}`}>
                    <button type="button" className={css.pickRow} aria-pressed={picked === index} disabled={busy} onClick={() => setPicked(index)}>
                      <span className={css.pickTitle}>
                        {c.title} {picked === index && <span className="badge approved">✓ 고름</span>}
                      </span>
                      <span className={css.pickMeta}>
                        {[angleLabel(c.angle), c.summary].filter(Boolean).join(" · ")}
                      </span>
                      {c.facts && c.facts.length > 0 && <span className={css.pickMeta}>확인할 사실: {c.facts.join(" · ")}</span>}
                    </button>
                  </li>
                ))}
              </ul>
              {picked !== null && (
                <div style={{ marginTop: 12 }}>
                  <label htmlFor="sf-picked-title">제목 다듬기</label>
                  <input
                    id="sf-picked-title"
                    type="text"
                    {...pickedTitle.input}
                  />
                  <DraftNotice draft={pickedTitle} />
                  <div className="actions" style={{ marginTop: 12 }}>
                    <Button kind="primary" disabled={busy || !pickedTitle.text.trim()} onClick={startPicked}>
                      이 주제로 시작
                    </Button>
                  </div>
                </div>
              )}
            </>
          )}
        </details>
      )}
      {/* 주 버튼 띠는 화면 맨 끝에(StepAction) */}
      <div ref={setDock} style={{ display: "contents" }} />
    </main>
  );
}
