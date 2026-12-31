"use client";

import { useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { SHORTFORM_LIMITS, shortformApi, type Shortform, type ShortformMood } from "@/lib/api";
import { DraftKept, DraftNotice, useDraft, usePanelFocus } from "@/lib/draft";

import { moodLabel } from "../MoodPicker";
import { PasteFields } from "../PasteFields";
import { checkPaste } from "../pasteText";
import css from "../shortform.module.css";
import { plainText, visibleLength } from "../shortformText";
import type { StepProps } from "./common";
import { DraftClear } from "./DraftClear";
import { ChangeLines, changeLine } from "./StepBack";

/** 띄어쓰기와 끝의 마침표만 다르면 같은 첫마디(서버 ai/story._same과 같다). */
const same = (a: string, b: string) => {
  const key = (text: string) => plainText(text).replace(/\s+/g, "").replace(/\.+$/, "");
  return key(a) === key(b);
};

/** 대본을 다시 쓰거나 되돌릴 수 있는 단계(서버 shortform/rewrite.STAGES와 같다). */
const STAGES: Shortform["status"][] = ["script_review", "voice_wait", "final_review"];
/** 다시 조사하고 대본을 쓸 수 있는 단계(서버 rewrite.RESEARCH_STAGES): 완성한 편에서도(#159). */
const RESEARCH_STAGES: Shortform["status"][] = [...STAGES, "approved"];

/**
 * [대본만 다시 쓰기](이슈 #142): 찾아 둔 사실은 그대로 두고 대본과 사실 확인만 다시 한다. 첫마디 후보를 고르거나 직접 적으면 그
 * 첫마디로, 그냥 누르면 새 후보부터. 어느 쪽이든 누르면 무엇이 바뀌는지 먼저 보여 주고 한 번 더 눌러야 시작한다.
 * [다시 조사하고 대본 쓰기]는 조사부터 한 번에 하고, "꼭 넣을 이야기"는 두 단추에 같이 들어간다(#159).
 * 바꾸기 전 대본은 하나 남아 [이전 대본으로 되돌리기]로 맞바꿀 수 있고, 올린 그림·목소리가 든 더 예전 대본은 사람이 지울 때까지 남는다(#145).
 * 대본을 다 읽은 뒤에 고르는 것이라 대본 아래에 접어 둔다(#208). 접어도 적던 글은 남고 남아 있다고 보인다. 쓰는 중이면 접지 않는다.
 * 직접 쓴 대본이 있으면 [써 둔 대본 붙여 넣기]로 글자 그대로 바꿔 넣는다(#211).
 * 병맛 편(#180)에는 조사도 첫마디 고르기도 없어 [대본 다시 쓰기]만 있고, 어느 쪽이든 다른 분위기로 바꿔 쓸 수 있다.
 */
export function RewriteCard({ sf, canEdit, busy, run }: Pick<StepProps, "sf" | "canEdit" | "busy" | "run">) {
  // null: 닫힘, "": 새 첫마디부터, 그 밖: 고른 첫마디
  const [picked, setPicked] = useState<string | null>(null);
  const [switching, setSwitching] = useState(false); // 다른 분위기로 바꿔 쓰기를 묻는 중
  const ownDraft = useDraft(`${sf.id}:own-hook`);
  const own = ownDraft.text;
  const [ownOpen, setOwnOpen] = useState(false);
  useEffect(() => {
    if (ownDraft.restored) setOwnOpen(true);
  }, [ownDraft.restored]);
  const wish = useDraft(`${sf.id}:wish`, sf.options.wish ?? "", SHORTFORM_LIMITS.wishMax);
  const [opener, setOpener] = useState(""); // 확인 상자를 연 버튼: 닫으면 그리로 초점이 돌아간다
  const [pasting, setPasting] = useState(false); // 써 둔 대본을 붙여 넣는 칸(#211). 닫아도 적던 글은 남는다
  const script = useDraft(`${sf.id}:paste`);
  const scriptTitle = useDraft(`${sf.id}:paste-title`, sf.title, SHORTFORM_LIMITS.titleMax);
  const [scriptMood, setScriptMood] = useState<ShortformMood>(sf.script_mood);
  const check = checkPaste(script.text, scriptMood);
  const pasteBox = usePanelFocus<HTMLDivElement>(pasting, "paste-open");
  const pickedBox = usePanelFocus<HTMLDivElement>(picked !== null, opener);
  const switchBox = usePanelFocus<HTMLDivElement>(switching, "rewrite-switch");
  const pick = (from: string, hook: string) => {
    setOpener(from);
    setPicked(hook);
  };
  const sendWish = async (send: () => Promise<Shortform>) => {
    if (await run(send)) wish.clear();
  };
  const absurd = sf.script_mood === "absurd";
  const other = absurd ? "plain" : "absurd";
  const switchLabel = `${moodLabel(other)}${absurd ? "" : "으로"} 바꿔 쓰기`;
  const hooks = (absurd ? undefined : sf.research.story?.hooks) ?? [];
  const swappable = canEdit && STAGES.includes(sf.status); // 붙여 넣기·되돌리기는 찾아 둔 사실이 없어도 된다
  const editable = swappable && (absurd || (sf.research.claims ?? []).length > 0);
  const fixedOpening = Boolean(sf.options.opening);

  if (sf.rewriting) {
    if (!canEdit) return null;
    if (sf.pasted?.filling) {
      return (
        <section className="card" aria-labelledby="rewrite-heading">
          <h2 id="rewrite-heading">붙여 넣은 대본을 채우고 있어요</h2>
          <p className="card-sub">문장은 바꾸지 않아요. 장면마다 말하는 이와 그림 지시를 넣고 강조할 낱말만 골라요.</p>
          <Button small disabled={busy} onClick={() => run(() => shortformApi.stopRewrite(sf))}>
            그만 채우기
          </Button>
        </section>
      );
    }
    return (
      <section className="card" aria-labelledby="rewrite-heading">
        <h2 id="rewrite-heading">{sf.rewriting_change === "topic" ? "새 주제로 대본을 쓰고 있어요" : "대본을 다시 쓰고 있어요"}</h2>
        <p className="card-sub">
          새 대본이 다 될 때까지 지금 대본과 그림·목소리·영상은 그대로 있어요. 잘 안 되면 예전 것을 계속 써요.
        </p>
        <Button small disabled={busy} onClick={() => run(() => shortformApi.stopRewrite(sf))}>
          다시 쓰기 그만두기
        </Button>
      </section>
    );
  }
  const researchable = canEdit && RESEARCH_STAGES.includes(sf.status) && sf.scenes.length > 0;
  if (!editable && !researchable && !hooks.length) return null;
  const older = sf.older_scripts ?? [];

  // 첫 문장을 두 그림으로 나눈 대본은 장면 1·2를 이은 말이 첫마디다
  const firsts = [sf.scenes[0].text, sf.scenes.slice(0, 2).map((s) => s.text).join(" ")];
  const length = visibleLength(own.trim());
  const over = length > SHORTFORM_LIMITS.textMax;

  return (
    <details className="card">
      <summary>
        <span>더보기: {[hooks.length ? "첫마디" : "", researchable && !absurd ? "다시 조사" : "", "대본 다시 쓰기"].filter(Boolean).join("·")}</span>
        {editable && (ownDraft.unsaved || ownDraft.dropped) ? <DraftKept draft={ownDraft} /> : swappable && (script.unsaved || script.dropped) ? <DraftKept draft={script} /> : researchable && <DraftKept draft={wish} />}
      </summary>
      <p className="card-sub">
        {absurd
          ? "이야기를 처음부터 새로 지어요. 조사는 하지 않아요."
          : !editable
            ? hooks.length
              ? "AI가 낸 첫마디 후보예요."
              : "조사부터 다시 해서 대본을 새로 쓸 수 있어요."
            : hooks.length && !fixedOpening
              ? "다른 첫마디를 고르면 대본을 처음부터 다시 써요. 누르면 먼저 한 번 물어봐요."
              : "찾아 둔 사실은 그대로 두고 대본만 새로 써요."}
      </p>
      {hooks.length > 0 && (
        <ul className={css.pickList} aria-label="첫마디 후보">
          {hooks.map((hook, index) => {
            const now = firsts.some((first) => same(hook, first));
            const title = (
              <span className={css.pickTitle}>
                {hook} {now && <span className="badge approved">✓ 지금 첫마디</span>}
              </span>
            );
            return (
              <li key={hook}>
                {editable && !fixedOpening && !now ? (
                  <button id={`hook-${index}`} type="button" className={css.pickRow} aria-pressed={picked === hook} disabled={busy} onClick={() => pick(`hook-${index}`, hook)}>
                    {title}
                  </button>
                ) : (
                  <div className={css.pickRow} style={{ cursor: "default" }}>
                    {title}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {editable && !absurd && !fixedOpening && (
        <details className="fold" open={ownOpen} onToggle={(e) => setOwnOpen(e.currentTarget.open)}>
          <summary>첫마디 직접 적기</summary>
          <label htmlFor="own-hook" className="sr-only">
            직접 적은 첫마디
          </label>
          <textarea id="own-hook" rows={2} placeholder="당연하다고 여긴 것을 뒤집는 한 문장" {...ownDraft.input} />
          <DraftNotice draft={ownDraft} />
          <p className="hint" style={{ margin: "4px 0 0" }}>
            <span className={`char-count${over ? " over" : ""}`}>
              {length}/{SHORTFORM_LIMITS.textMax}자
            </span>{" "}
            · 사실 목록에 없는 숫자·이름을 넣으면 사실 확인에서 빨강이 돼요.
          </p>
          <div className="actions" style={{ marginTop: 8 }}>
            <Button id="own-pick" small disabled={busy || over || !length || firsts.some((first) => same(own, first))} onClick={() => pick("own-pick", own.trim().replace(/\s+/g, " "))}>
              이 문장으로 고르기
            </Button>
          </div>
        </details>
      )}
      {researchable && !pasting && (
        <div style={{ marginTop: 12 }}>
          <label htmlFor="wish">꼭 넣을 이야기(선택)</label>
          <textarea
            id="wish"
            rows={2}
            placeholder={absurd ? "예: 강아지가 회의에서 한 번 짖게 해 줘" : "예: 요즘 투명·하늘색 병 이야기를 끝에 넣어 줘"}
            aria-describedby="wish-hint"
            {...wish.input}
          />
          <DraftNotice draft={wish} />
          <p className="hint" id="wish-hint" style={{ margin: "4px 0 0" }}>
            아래 단추를 누를 때 같이 들어가요.{absurd ? "" : " 새로 찾아봐야 하는 이야기면 [다시 조사하고 대본 쓰기]를 눌러 주세요."}
          </p>
        </div>
      )}
      {editable && picked !== null && (
        <div className="confirm neutral" ref={pickedBox} tabIndex={-1} role="alertdialog" aria-label="대본만 다시 쓰기" style={{ marginTop: 12 }}>
          <p style={{ fontWeight: 800 }}>{picked ? `“${picked}”` : "새 첫마디로 대본을 다시 써요"}</p>
          <ChangeLines sf={sf} change="script" />
          <p>
            지금 대본은 이전 대본으로 남아서 되돌릴 수 있어요. 대본 승인은 다시 해야 해요. 조사는 다시 하지 않아요(0원, 몇 분 걸려요).
          </p>
          <div className="actions">
            <Button
              kind="primary"
              small
              disabled={busy}
              onClick={async () => {
                if (await run(() => shortformApi.rewrite(sf, picked, wish.text.trim()))) {
                  setPicked(null);
                  ownDraft.clear();
                  wish.clear();
                }
              }}
            >
              {picked ? "이 첫마디로 다시 쓰기" : "대본만 다시 쓰기"}
            </Button>
            <Button small disabled={busy} onClick={() => setPicked(null)}>
              닫기
            </Button>
          </div>
        </div>
      )}
      {swappable && pasting && picked === null && !switching && (
        <div className="confirm neutral" ref={pasteBox} tabIndex={-1} role="group" aria-label="써 둔 대본 붙여 넣기" style={{ marginTop: 12 }}>
          <PasteFields id="paste-script" script={script} title={scriptTitle} mood={scriptMood} check={check} disabled={busy} onMood={setScriptMood} />
          <div style={{ marginTop: 12 }}>
            <ChangeLines sf={sf} change="script" />
          </div>
          <p>문장은 바꾸지 않아요. 지금 대본은 이전 대본으로 남아서 되돌릴 수 있어요. 대본 승인은 다시 해야 해요(0원).</p>
          <div className="actions">
            <Button
              kind="primary"
              small
              disabled={busy || !check.count || check.problems.length > 0}
              onClick={async () => {
                if (!(await run(() => shortformApi.paste(sf, { text: script.text, title: scriptTitle.text.trim(), mood: scriptMood })))) return;
                setPasting(false);
                script.clear();
                scriptTitle.clear();
              }}
            >
              이 대본으로 바꾸기
            </Button>
            <Button small disabled={busy} onClick={() => setPasting(false)}>
              닫기
            </Button>
            <DraftClear fields={[[script, ""], [scriptTitle, sf.title]]} inputId="paste-script" disabled={busy} />
          </div>
        </div>
      )}
      {researchable && switching && picked === null && (
        <div className="confirm neutral" ref={switchBox} tabIndex={-1} role="alertdialog" aria-label={switchLabel} style={{ marginTop: 12 }}>
          <p style={{ fontWeight: 800 }}>
            {other === "absurd" ? "같은 주제로 지어낸 이야기를 써요" : "같은 주제를 조사해서 확인한 사실로 대본을 써요"}
          </p>
          <ChangeLines sf={sf} change="research" mood={other} />
          <p>
            지금 대본은 이전 대본으로 남아서 되돌릴 수 있어요. 대본 승인은 다시 해야 해요(0원, 몇 분 걸려요).
            {sf.status === "approved" ? " 새 대본이 나오면 최종 승인도 다시 해야 해요." : ""}
          </p>
          <div className="actions">
            <Button
              kind="primary"
              small
              disabled={busy}
              onClick={async () => {
                if (!(await run(() => shortformApi.rewrite(sf, "", wish.text.trim(), other)))) return;
                setSwitching(false);
                wish.clear();
              }}
            >
              {switchLabel}
            </Button>
            <Button small disabled={busy} onClick={() => setSwitching(false)}>
              닫기
            </Button>
          </div>
        </div>
      )}
      {researchable && picked === null && !switching && !pasting && (
        <div className="actions" style={{ marginTop: 12 }}>
          {absurd ? (
            <ConfirmButton
              label="대본 다시 쓰기"
              tone="cancel"
              what={`이야기를 새로 지어요(0원, 몇 분 걸려요). ${changeLine(sf, "script")} 지금 대본은 이전 대본으로 남아서 되돌릴 수 있어요. 대본 승인은 다시 해야 해요.${
                sf.has_video ? " 지금 영상은 새 영상이 다 만들어질 때까지 남아 있어요." : ""
              }${sf.status === "approved" ? " 새 대본이 나오면 최종 승인을 다시 해야 해요." : ""}`}
              disabled={busy}
              onConfirm={() => sendWish(() => shortformApi.rewrite(sf, "", wish.text.trim()))}
            />
          ) : (
            <>
              {editable && (
                <Button id="rewrite-open" small disabled={busy} onClick={() => pick("rewrite-open", "")}>
                  대본만 다시 쓰기
                </Button>
              )}
              <ConfirmButton
                label="다시 조사하고 대본 쓰기"
                tone="cancel"
                what={`조사부터 다시 해서 대본을 새로 써요(0원, 몇 분 걸려요). ${changeLine(sf, "research")} 지금 대본은 이전 대본으로 남아서 되돌릴 수 있어요.${
                  sf.has_video ? " 지금 영상은 새 영상이 다 만들어질 때까지 남아 있어요." : ""
                }${sf.status === "approved" ? " 새 대본이 나오면 최종 승인을 다시 해야 해요." : ""}`}
                disabled={busy}
                onConfirm={() => sendWish(() => shortformApi.research(sf, wish.text.trim()))}
              />
            </>
          )}
          <Button id="rewrite-switch" small disabled={busy} onClick={() => setSwitching(true)}>
            {switchLabel}
          </Button>
          {swappable && (
            <Button id="paste-open" small disabled={busy} onClick={() => setPasting(true)}>
              써 둔 대본 붙여 넣기
            </Button>
          )}
          {swappable && sf.previous_script && !(sf.previous_script.cut && sf.status === "script_review") && (
            <ConfirmButton
              label="이전 대본으로 되돌리기"
              tone="cancel"
              what={`“${sf.previous_script.first}”로 시작하는 대본(장면 ${sf.previous_script.scenes}개)과 지금 대본을 맞바꿔요. 그림과 목소리도 그 대본을 쓰던 때 것으로 돌아와요. 같이 쓰던 그림을 그사이 바꿨어도 그때 그림이 돌아와요. 대본 승인을 다시 해야 해요.`}
              disabled={busy}
              onConfirm={() => run(() => shortformApi.previousScript(sf))}
            />
          )}
        </div>
      )}
      {researchable && picked === null && !switching && !pasting && older.length > 0 && (
        <details className="fold">
          <summary>더 예전 대본 {older.length}개</summary>
          <p className="card-sub">손본 대본이나 올린 그림·목소리가 든 대본을 남겨 뒀어요. 손본 글만 있는 것은 3개가 차면 오래된 것부터 지워져요.</p>
          <ul className={css.motionList}>
            {older.map((one) => (
              <li key={one.key}>
                <p className={css.motionText}>{one.first}</p>
                <p className="muted small">
                  {[one.topic, `장면 ${one.scenes}개`, one.uploads ? `올린 그림·조각 ${one.uploads}개` : "", one.voice ? "목소리 있음" : ""].filter(Boolean).join(", ")}
                </p>
                <div className={css.motionPicks}>
                  {swappable && (
                    <ConfirmButton
                      label="이 대본으로 되돌리기"
                      tone="cancel"
                      what="지금 대본과 맞바꿔요. 그때 쓰던 그림과 목소리도 돌아와요. 대본 승인을 다시 해야 해요."
                      disabled={busy}
                      onConfirm={() => run(() => shortformApi.previousScript(sf, one.key))}
                    />
                  )}
                  <ConfirmButton
                    label="지우기"
                    what="이 대본과 여기에만 쓴 그림·영상 조각·목소리를 지워요. 다른 대본이 같이 쓰는 파일은 남아요."
                    disabled={busy}
                    onConfirm={() => run(() => shortformApi.removeOlderScript(sf, one.key))}
                  />
                </div>
              </li>
            ))}
          </ul>
        </details>
      )}
    </details>
  );
}
