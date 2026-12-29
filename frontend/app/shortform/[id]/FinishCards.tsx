"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { shortformApi, type Shortform, type ShortformExamples } from "@/lib/api";

import css from "../shortform.module.css";
import { isDoll, ownPicture, plainText, secondsLabel } from "../shortformText";
import { aiImageApi } from "./aiImages";
import type { StepProps } from "./common";
import { RemakeScene } from "./DollCard";
import { jumpTo } from "./StepAction";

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
      {made?.failed && <p className="notice warn">소리를 넣지 못했어요.{editable ? ` [${remix ? "소리만 바꾸기" : "이렇게 넣기"}]를 눌러 다시 해 볼 수 있어요.` : ""}</p>}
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
              <Button disabled={busy} onClick={() => run(() => shortformApi.sound(sf, { on, bed, volume }))}>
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

const FIX_DOING = {
  todo: "글과 화면이 크게 어긋난 장면을 찾아 한 번 고쳐 보고 있어요. 지금 영상이 괜찮으면 기다리지 않아도 돼요.",
  making: "어긋난 장면을 고쳐 영상을 다시 만들고 있어요. 예전 영상은 그대로 남아 있어요.",
  judge: "고친 영상이에요. 예전 영상과 견줘 나빠졌으면 예전 것으로 돌아가요.",
};

/** 스스로 고치기(#160): 무엇을 왜 고쳤는지, 어느 영상을 쓰는지. */
function SelfFix({ sf }: { sf: Shortform }) {
  const fix = sf.final_review?.fix;
  if (!fix) return null;
  const doing = fix.state !== "done";
  return (
    <div className={doing || fix.result === "new" ? "notice" : "notice warn"} role="status">
      <p>
        {doing ? (
          <>
            <span className="badge generating">고치는 중</span> {FIX_DOING[fix.state as keyof typeof FIX_DOING]}
          </>
        ) : (
          `${fix.note}.`
        )}
      </p>
      {fix.result !== "none" && (
        <ul>
          {fix.scenes.map((scene) => (
            <li key={scene.n}>
              장면 {scene.n}
              {scene.how && ` (${scene.how === "picture" ? "그림" : scene.how === "scene" ? "장면" : "움직임"} 다시)`}: {(fix.state === "judge" || fix.result === "new") && "고치기 전 "}
              {scene.why}
            </li>
          ))}
        </ul>
      )}
      {fix.why && <p className="muted small">견준 이유: {fix.why}</p>}
    </div>
  );
}

/** 완성본 검수(#147): 첫 3초와 글·화면이 어긋난 장면(최대 3). 심한 것은 서버가 한 번 스스로 고치고, 나머지는 알리기만 한다. */
export function FinalCheckCard({ sf, canEdit, busy, run, usage, go }: StepProps) {
  const review = sf.final_review;
  if (!review) return null;
  const first = review.opening;
  const texts = new Map(sf.scenes.map((s) => [s.n, plainText(s.text).replace(/\n/g, " ")]));
  const kinds = new Map(sf.visuals.map((v) => [v.n, v.kind]));
  const own = (n: number) => ownPicture(sf, n); // 직접 넣은 그림의 장면은 여기서 다시 짤 수 없다. [빼기]가 있는 그림·목소리 탭으로 보낸다(#186)
  const drawn = (n: number) => usage?.image_off === "" && (kinds.get(n) === "gen_image" || kinds.get(n) === "card");
  if (review.checking) {
    return (
      <section className="card" aria-labelledby="final-check-heading">
        <h2 id="final-check-heading">AI가 본 완성본</h2>
        <p className="card-sub" role="status">
          <span className="badge generating">보는 중</span> 글과 화면이 맞는지 보고 있어요. 기다리지 않고 다음으로 넘어가도 돼요.
        </p>
        <SelfFix sf={sf} />
      </section>
    );
  }
  if (review.fix?.state === "making") {
    return (
      <section className="card" aria-labelledby="final-check-heading">
        <h2 id="final-check-heading">AI가 본 완성본</h2>
        <SelfFix sf={sf} />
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
      <SelfFix sf={sf} />
      {(first?.still || first?.stay === false) && (
        <p className="notice warn">
          첫 3초: {first.still ? "첫 1초 동안 화면이 거의 바뀌지 않아요." : ""} {first.stay === false ? first.why || "넘기지 않을 이유가 약해요." : ""}
        </p>
      )}
      {first?.stay === true && !first.still && <p className="card-sub">첫 3초: {first.why || "넘기지 않을 이유가 있어요."}</p>}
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
                    {isDoll(sf) && !own(item.n) ? (
                      <RemakeScene sf={sf} n={item.n} busy={busy} run={run} />
                    ) : drawn(item.n) && !own(item.n) ? (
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
                      <Button
                        small
                        grow={false}
                        disabled={busy}
                        onClick={async () => {
                          if (await run(() => shortformApi.back(sf, "voice"))) window.setTimeout(() => jumpTo(`visual-row-${item.n}`), 0);
                        }}
                      >
                        그림 고치기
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

/** [본보기로 기록](#147): 좋았던 편의 흐름과 솜씨를 다음 편 지시문에 짧게 보여 준다. 가끔만 쓰므로 맨 아래에 접어 둔다(#205). */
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
    <details className="card">
      <summary>본보기</summary>
      <p className="card-sub">이 편이 마음에 들면 기록해 두세요. 다음 편이 흐름과 솜씨를 따라 해요(물건과 문장은 베끼지 않아요).</p>
      <div className="actions">
        <Button disabled={working || full} onClick={() => change(() => shortformApi.examples.record(sf.id))}>
          {mine ? "본보기 새로 적기" : "본보기로 기록"}
        </Button>
      </div>
      {full && <p className="hint">{list.max}편까지 기록할 수 있어요. 아래에서 하나를 빼 주세요.</p>}
      <h3 style={{ margin: "16px 0 0" }}>
        기록한 본보기 {list.recorded}/{list.max}
      </h3>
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
  );
}
