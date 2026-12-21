"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { ANGLE_LABELS, SHORTFORM_LIMITS, isConflict, shortformApi, type Shortform } from "@/lib/api";

import css from "../shortform.module.css";
import type { StepProps } from "./common";

const angleLabel = (angle?: string) => (angle && angle in ANGLE_LABELS ? ANGLE_LABELS[angle as keyof typeof ANGLE_LABELS] : "");

/** 후보를 기다리는 동안 워커가 상태를 바꾸면 409가 날 수 있다. 새로 읽어 한 번만 다시 한다. */
async function onFresh(sf: Shortform, action: (sf: Shortform) => Promise<Shortform>): Promise<Shortform> {
  try {
    return await action(sf);
  } catch (e) {
    if (!isConflict(e)) throw e;
    return action(await shortformApi.get(sf.id));
  }
}

/** 주제 단계: 정한 주제를 보여 주고, 아직 주제 고르기면 후보 고르기·직접 쓰기(승인 ①). */
export function TopicStep({ sf, canEdit, busy, run }: StepProps) {
  const choosing = sf.status === "topic_queued" || sf.status === "topic_working" || sf.status === "topic_wait";
  const [topic, setTopic] = useState(sf.seed);
  const [picked, setPicked] = useState<number | null>(null);

  if (!choosing || !canEdit) {
    return (
      <section className="card" aria-labelledby="topic-heading">
        <h2 id="topic-heading">주제</h2>
        <p style={{ margin: "0 0 4px", fontWeight: 800, overflowWrap: "anywhere" }}>{sf.title || "아직 정하지 않았어요"}</p>
        {sf.topic && sf.topic !== sf.title && <p className="card-sub">{sf.topic}</p>}
        <p className="hint" style={{ margin: 0 }}>
          {[angleLabel(sf.angle), sf.topic_approved_at ? "승인 ① 했어요" : ""].filter(Boolean).join(" · ")}
        </p>
      </section>
    );
  }

  return (
    <>
      <section className="card" aria-labelledby="topic-heading">
        <h2 id="topic-heading">주제 한 줄로 시작</h2>
        <textarea rows={2} aria-labelledby="topic-heading" maxLength={SHORTFORM_LIMITS.seedMax} value={topic} onChange={(e) => setTopic(e.target.value)} />
        <div className="actions" style={{ marginTop: 12 }}>
          <Button
            kind="primary"
            disabled={busy || !topic.trim()}
            onClick={() =>
              run(() => onFresh(sf, (s) => shortformApi.approveTopic(s, { topic: topic.trim(), title: topic.trim().slice(0, SHORTFORM_LIMITS.titleMax) })))
            }
          >
            시작
          </Button>
        </div>
      </section>
      <section className="card" aria-labelledby="cand-heading">
        <h2 id="cand-heading">AI 후보</h2>
        {sf.status !== "topic_wait" ? (
          <p className="card-sub">
            <span className="badge generating">만드는 중</span> 후보를 고르고 있어요. 기다리는 동안 위에서 직접 시작해도 돼요.
          </p>
        ) : (
          <>
            <ul className={css.pickList} aria-label="주제 후보">
              {sf.candidates.map((c, index) => (
                <li key={`${index}-${c.title}`}>
                  <button type="button" className={css.pickRow} aria-pressed={picked === index} disabled={busy} onClick={() => setPicked(index)}>
                    <span className={css.pickTitle}>
                      {c.title} {picked === index && <span className="badge approved">✓ 고름</span>}
                    </span>
                    <span className={css.pickMeta}>{[angleLabel(c.angle), c.summary].filter(Boolean).join(" · ")}</span>
                  </button>
                </li>
              ))}
            </ul>
            <div className="actions" style={{ marginTop: 12 }}>
              <Button disabled={busy} onClick={() => run(() => shortformApi.topics(sf))}>
                다른 후보 받기
              </Button>
              <Button disabled={busy || picked === null} onClick={() => run(() => shortformApi.approveTopic(sf, { candidate: picked! + 1 }))}>
                이 후보로 시작
              </Button>
            </div>
          </>
        )}
      </section>
    </>
  );
}
