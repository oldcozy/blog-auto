"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { ANGLE_LABELS, SHORTFORM_LIMITS, isConflict, shortformApi, type Shortform, type ShortformAngle, type ShortformMood } from "@/lib/api";
import { DraftNotice, useDraft } from "@/lib/draft";
import { ChangeLines } from "./StepBack";
import { MoodPicker, moodLabel } from "../MoodPicker";
import css from "../shortform.module.css";
import { LongTopic } from "../LongTopic";
import type { StepProps } from "./common";
import { ContinuesLine, LinkChoice } from "./ContinueCard";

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
  const draft = useDraft(`${sf.id}:topic`, sf.seed, SHORTFORM_LIMITS.seedMax);
  const topic = draft.text;
  const [mood, setMood] = useState<ShortformMood>(sf.mood);
  const [picked, setPicked] = useState<number | null>(null);
  const [cut, setCut] = useState(false); // 앞 편과 끊고 새 이야기로(#183)
  // 대본이 있는 편에서 다른 주제로 시작하면 무엇이 다시 만들어지는지 먼저 보여 준다(#145)
  const [asking, setAsking] = useState<{ title: string; go: () => Promise<boolean> } | null>(null);
  const hasScript = sf.scenes.length > 0;
  const begin = (title: string, go: () => Promise<boolean>) => (hasScript ? setAsking({ title, go }) : void go());
  // 무엇으로 시작했든 직접 적던 주제는 끝난 글이다
  const startWith = async (start: () => Promise<boolean>) => {
    const done = await start();
    if (done) draft.clear();
    return done;
  };
  const detach = cut && mood === "absurd";
  const candidates = sf.mood === mood ? sf.candidates : []; // 다른 분위기로 받은 후보는 보이지 않는다
  const now = sf.script_topic ?? { topic: sf.topic, title: sf.title, angle: sf.angle as ShortformAngle };

  if (!choosing || !canEdit) {
    return (
      <section className="card" aria-labelledby="topic-heading">
        <h2 id="topic-heading">주제</h2>
        <p style={{ margin: "0 0 4px", fontWeight: 800, overflowWrap: "anywhere" }}>{sf.title || "아직 정하지 않았어요"}</p>
        {sf.topic && sf.topic !== sf.title && <p className="card-sub">{sf.topic}</p>}
        <p className="hint" style={{ margin: 0 }}>
          {[moodLabel(sf.mood), angleLabel(sf.angle), sf.topic_approved_at ? "승인 ① 했어요" : ""].filter(Boolean).join(" · ")}
        </p>
        <ContinuesLine sf={sf} />
      </section>
    );
  }

  if (asking) {
    return (
      <section className="card" role="alertdialog" aria-labelledby="ask-heading">
        <h2 id="ask-heading">“{asking.title}”로 새로 시작할까요?</h2>
        <ChangeLines sf={sf} change="topic" mood={mood} />
        <p className="card-sub" style={{ marginTop: 8 }}>
          지금 대본과 거기 쓴 그림·목소리는 이전 대본으로 남아서 되돌릴 수 있어요. 새 대본이 나올 때까지는 지금 대본이 그대로 있어요.
        </p>
        <div className="actions">
          <Button
            kind="primary"
            disabled={busy}
            onClick={async () => {
              if (await asking.go()) setAsking(null);
            }}
          >
            새 주제로 시작
          </Button>
          <Button disabled={busy} onClick={() => setAsking(null)}>
            그만두기
          </Button>
        </div>
      </section>
    );
  }

  return (
    <>
      {hasScript && (
        <section className="card" aria-labelledby="now-heading">
          <h2 id="now-heading">지금 대본의 주제</h2>
          <p style={{ margin: "0 0 4px", fontWeight: 800, overflowWrap: "anywhere" }}>{now.title || now.topic}</p>
          <p className="card-sub">주제와 분위기({moodLabel(sf.script_mood)})를 바꾸지 않으면 다시 만들지 않아요.</p>
          <div className="actions">
            <Button kind="primary" disabled={busy} onClick={() => startWith(() => run(() => shortformApi.approveTopic(sf, { topic: now.topic, title: now.title, angle: now.angle, mood: sf.script_mood })))}>
              지금 대본 그대로 쓰기
            </Button>
          </div>
        </section>
      )}
      <section className="card" aria-labelledby="topic-heading">
        <h2 id="topic-heading">{hasScript ? "다른 주제로 시작" : "주제 한 줄로 시작"}</h2>
        <textarea rows={2} aria-labelledby="topic-heading" {...draft.input} />
        <DraftNotice draft={draft} />
        <LongTopic topic={topic} />
        <MoodPicker
          id="topic-mood-heading"
          mood={mood}
          disabled={busy || sf.status !== "topic_wait"}
          onChange={(next) => {
            setMood(next);
            setPicked(null);
          }}
        />
        {mood === "absurd" && <LinkChoice sf={sf} cut={cut} busy={busy} onChange={setCut} />}
        <div className="actions" style={{ marginTop: 12 }}>
          <Button
            kind={hasScript ? "secondary" : "primary"}
            disabled={busy || !topic.trim()}
            onClick={() =>
              begin(topic.trim(), () =>
                startWith(() =>
                  run(() =>
                    onFresh(sf, (s) => shortformApi.approveTopic(s, { topic: topic.trim(), title: topic.trim().slice(0, SHORTFORM_LIMITS.titleMax), mood, detach })),
                  ),
                ),
              )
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
            {candidates.length === 0 && <p className="card-sub">{moodLabel(mood)}에 맞는 후보를 아직 받지 않았어요.</p>}
            {candidates.length > 0 && (
              <ul className={css.pickList} aria-label="주제 후보">
                {candidates.map((c, index) => (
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
            )}
            <div className="actions" style={{ marginTop: 12 }}>
              <Button disabled={busy} onClick={() => run(() => shortformApi.topics(sf, { mood }))}>
                {candidates.length ? "다른 후보 받기" : "후보 5개 받기"}
              </Button>
              <Button disabled={busy || picked === null} onClick={() => begin(candidates[picked!].title, () => startWith(() => run(() => shortformApi.approveTopic(sf, { candidate: picked! + 1, mood, detach }))))}>
                이 후보로 시작
              </Button>
            </div>
          </>
        )}
      </section>
    </>
  );
}
