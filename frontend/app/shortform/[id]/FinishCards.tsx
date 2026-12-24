"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { shortformApi, type Shortform, type ShortformExamples, type ShortformPaceSpeed } from "@/lib/api";

import css from "../shortform.module.css";
import { plainText, secondsLabel } from "../shortformText";
import { aiImageApi } from "./aiImages";
import type { StepProps } from "./common";

/** 고르는 단추 한 줄(누르면 바로 바뀌지 않고 고르기만). */
function Choices({ label, items, value, disabled, onPick }: {
  label: string;
  items: { key: string; text: string }[];
  value: string;
  disabled: boolean;
  onPick: (key: string) => void;
}) {
  return (
    <div>
      <p className="card-sub" style={{ margin: "10px 0 6px" }}>
        {label}
      </p>
      <div className={css.chips} role="radiogroup" aria-label={label}>
        {items.map((item) => (
          <button key={item.key} type="button" className="chip" role="radio" aria-checked={value === item.key} disabled={disabled} onClick={() => onPick(item.key)}>
            {item.text}
          </button>
        ))}
      </div>
    </div>
  );
}

/** 목소리 재생기 아래 빠르기(#147): 받은 목소리에서 바로 다시 맞춘다(뮤즈에 다시 맡기지 않는다). */
export function VoicePace({ sf, editable, busy, run }: { sf: Shortform; editable: boolean; busy: boolean; run: StepProps["run"] }) {
  const pace = sf.voice_pace;
  if (!pace || (!editable && !pace.made)) return null;
  const made = pace.made;
  return (
    <div style={{ marginTop: 8 }}>
      {editable && (
        <div className={css.chips} role="radiogroup" aria-label="목소리 빠르기">
          {pace.speeds.map((item) => (
            <button
              key={item.key}
              type="button"
              className="chip"
              role="radio"
              aria-checked={pace.speed === item.key}
              disabled={busy}
              onClick={() => run(() => shortformApi.voice.pace(sf, item.key))}
            >
              {item.text}
            </button>
          ))}
        </div>
      )}
      <p className="hint" style={{ margin: "6px 0 0" }}>
        {made
          ? `초당 ${(made.rate ?? 0) > 0 ? `${made.rate?.toFixed(1)}음절` : "빠르기 모름"} · 받은 소리는 ${secondsLabel(made.raw_seconds)}였어요`
          : sf.has_voice
            ? "아직 빠르기를 맞추지 않은 목소리예요. 누르면 바로 맞춰 들어 볼 수 있어요."
            : "[영상 만들기]를 누르면 이 빠르기로 맞춰요."}
        {made?.limited === "fast" && " · 더 빠르게 하면 어색해 여기까지만 맞췄어요"}
        {made?.limited === "slow" && " · 더 느리게 하면 어색해 여기까지만 맞췄어요"}
        {made?.note ? ` · ${made.note}` : ""}
      </p>
      {editable && sf.status === "final_review" && (
        <p className="notice warn">빠르기를 바꾸면 [영상 만들기]를 다시 눌러야 해요. 지금 영상은 새 영상이 나올 때까지 있어요.</p>
      )}
    </div>
  );
}

/** 소리(#147): 배경음·효과음 켜기, 배경음 고르기, 크기. 영상이 있으면 소리만 다시 섞는다(그림·움직임은 그대로). */
export function SoundCard({ sf, canEdit, busy, run }: StepProps) {
  const info = sf.sound;
  const [on, setOn] = useState(info?.on ?? true);
  const [bed, setBed] = useState(info?.bed ?? "auto");
  const [volume, setVolume] = useState(info?.volume ?? "normal");
  useEffect(() => {
    setOn(info?.on ?? true);
    setBed(info?.bed ?? "auto");
    setVolume(info?.volume ?? "normal");
  }, [info?.on, info?.bed, info?.volume]);
  if (!info) return null;
  const made = info.made;
  const editable = canEdit && !info.locked;
  const remix = sf.has_video && !sf.old_video; // 돌아가 고치는 중이면 고른 값만 남고 다음 영상에 들어간다
  const changed = on !== info.on || (on && (bed !== info.bed || volume !== info.volume));

  return (
    <section className="card" aria-labelledby="sound-heading">
      <h2 id="sound-heading">소리</h2>
      <p className="card-sub">
        {made?.on
          ? `배경음 ${made.bed_text ?? "없음"} · 효과음 ${made.count ?? 0}개${made.source === "fallback" ? "(장면이 바뀔 때만)" : ""}`
          : made
            ? "소리를 넣지 않은 영상이에요."
            : "장면에서 일어나는 일에 맞춰 효과음과 잔잔한 배경음을 넣어요. 말할 때는 저절로 작아져요."}
      </p>
      {made?.failed && <p className="notice warn">소리를 넣지 못했어요. 바꾸기를 눌러 다시 해 볼 수 있어요.</p>}
      {canEdit && info.locked && <p className="hint">{info.locked}</p>}
      {editable && (
        <>
          <label className="check-row">
            <input type="checkbox" checked={on} disabled={busy} onChange={(e) => setOn(e.target.checked)} />
            효과음·배경음 넣기
          </label>
          {on && (
            <>
              <Choices label="배경음" items={info.beds} value={bed} disabled={busy} onPick={setBed} />
              <Choices label="크기" items={info.volumes} value={volume} disabled={busy} onPick={setVolume} />
            </>
          )}
          {(changed || made?.failed) && (
            <div className="actions" style={{ marginTop: 10 }}>
              <Button kind="primary" disabled={busy} onClick={() => run(() => shortformApi.sound(sf, { on, bed, volume }))}>
                {remix ? "소리만 바꾸기" : "이렇게 넣기"}
              </Button>
            </div>
          )}
          {(changed || made?.failed) && remix && (
            <p className="hint">
              그림과 움직임은 그대로 두고 소리만 다시 섞어요.
              {sf.muse_voice?.result?.results.some((r) => r.variant === "with_voice") ? " 새 영상이 만들어지면 예전 목소리 판은 지워져요." : ""}
            </p>
          )}
        </>
      )}
    </section>
  );
}

/** 완성본 검수(#147): 첫 3초와 글·화면이 어긋난 장면(최대 3). 알리기만 하고 저절로 다시 만들지 않는다. */
export function FinalCheckCard({ sf, canEdit, busy, run, usage, go }: StepProps) {
  const review = sf.final_review;
  if (!review) return null;
  const first = review.opening;
  const texts = new Map(sf.scenes.map((s) => [s.n, plainText(s.text).replace(/\n/g, " ")]));
  const kinds = new Map(sf.visuals.map((v) => [v.n, v.kind]));
  const drawn = (n: number) => usage?.image_off === "" && (kinds.get(n) === "gen_image" || kinds.get(n) === "card");
  if (review.checking) {
    return (
      <section className="card" aria-labelledby="final-check-heading">
        <h2 id="final-check-heading">AI가 본 완성본</h2>
        <p className="card-sub" role="status">
          <span className="badge generating">보는 중</span> 글과 화면이 맞는지 보고 있어요. 기다리지 않고 승인해도 돼요.
        </p>
      </section>
    );
  }
  if (!review.items.length && !first?.still && first?.stay !== false && first?.stay !== true && !review.checked) {
    return (
      <section className="card" aria-labelledby="final-check-heading">
        <h2 id="final-check-heading">AI가 본 완성본</h2>
        <p className="card-sub">이번에는 보지 못했어요. 직접 한 번 봐 주세요.</p>
      </section>
    );
  }
  return (
    <section className="card" aria-labelledby="final-check-heading">
      <h2 id="final-check-heading">AI가 본 완성본</h2>
      {(first?.still || first?.stay === false) && (
        <p className="notice warn">
          첫 3초: {first.still ? "첫 1초 동안 화면이 거의 바뀌지 않아요." : ""} {first.stay === false ? first.why || "넘기지 않을 까닭이 약해요." : ""}
        </p>
      )}
      {first?.stay === true && !first.still && <p className="card-sub">첫 3초: {first.why || "넘기지 않을 까닭이 있어요."}</p>}
      {review.items.length === 0 ? (
        <p className="card-sub">{review.checked ? "글과 화면이 어긋난 장면을 찾지 못했어요." : "글과 화면이 맞는지는 이번에 보지 못했어요. 직접 봐 주세요."}</p>
      ) : (
        <>
          <p className="card-sub">글과 화면이 어긋나 보이는 장면이에요. 보고 괜찮으면 그대로 두세요.</p>
          <ol className={css.motionList}>
            {review.items.map((item) => (
              <li key={item.n}>
                <p className={css.motionText}>
                  {item.n}. {texts.get(item.n)}
                </p>
                <p className="muted small">
                  {secondsLabel(item.at)}쯤 · {item.why}
                </p>
                {canEdit && sf.status === "final_review" && (
                  <div className={css.motionPicks}>
                    {drawn(item.n) ? (
                      <ConfirmButton
                        label="이 장면 다시"
                        tone="cancel"
                        what={`장면 ${item.n}의 그림을 새로 그려요. 그린 뒤 [영상 만들기]를 다시 눌러야 해요. 지금 영상은 새 영상이 나올 때까지 있어요.`}
                        disabled={busy}
                        onConfirm={async () => {
                          if (await run(() => aiImageApi.redraw(sf, item.n))) go("visual");
                        }}
                      />
                    ) : (
                      <Button small grow={false} disabled={busy} onClick={() => go("visual")}>
                        그림·목소리 탭에서 바꾸기
                      </Button>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  );
}

/** [본보기로 기록](#147): 좋았던 편의 흐름과 솜씨를 다음 편 지시문에 짧게 보여 준다. */
export function ExampleCard({ sf, canEdit, onError }: StepProps) {
  const [list, setList] = useState<ShortformExamples | null>(null);
  const [working, setWorking] = useState(false);
  const open = canEdit && sf.status === "approved";
  useEffect(() => {
    if (!open) return;
    let live = true;
    shortformApi.examples
      .list()
      .then((data) => live && setList(data))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [open, sf.id]);
  if (!open || !list) return null;

  const key = `sf-${sf.id}`;
  const mine = list.items.some((item) => item.key === key);
  const full = !mine && list.recorded >= list.max;
  async function change(action: () => Promise<ShortformExamples>) {
    setWorking(true);
    try {
      setList(await action());
    } catch (e) {
      onError((e as Error).message);
    }
    setWorking(false);
  }

  return (
    <section className="card" aria-labelledby="example-heading">
      <h2 id="example-heading">본보기</h2>
      <p className="card-sub">이 편이 마음에 들면 기록해 두세요. 다음 편이 흐름과 솜씨를 따라 해요(물건과 문장은 베끼지 않아요).</p>
      <div className="actions">
        <Button disabled={working || full} onClick={() => change(() => shortformApi.examples.record(sf.id))}>
          {mine ? "본보기 새로 적기" : "본보기로 기록"}
        </Button>
      </div>
      {full && <p className="hint">{list.max}편까지 기록할 수 있어요. 아래에서 하나를 빼 주세요.</p>}
      <details className="fold" style={{ marginTop: 10 }}>
        <summary>
          기록한 본보기 {list.recorded}/{list.max}
        </summary>
        <ul className={css.motionList}>
          {list.items.map((item) => (
            <li key={item.key}>
              <p className={css.motionText}>{item.title}</p>
              <p className="muted small">
                장면 {item.scenes}개{item.built_in ? " · 처음부터 있는 것" : ""}
              </p>
              {item.can_remove && (
                <div className={css.motionPicks}>
                  <ConfirmButton
                    label="본보기에서 빼기"
                    confirmLabel="빼기"
                    tone="cancel"
                    what="다음 편부터 이 본보기를 따르지 않아요. 숏폼은 그대로 있어요."
                    disabled={working}
                    onConfirm={() => change(() => shortformApi.examples.remove(item.key))}
                  />
                </div>
              )}
            </li>
          ))}
        </ul>
      </details>
    </section>
  );
}
