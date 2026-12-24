"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { SHORTFORM_LIMITS, shortformApi, type Shortform } from "@/lib/api";

import css from "../shortform.module.css";
import { plainText, visibleLength } from "../shortformText";
import type { StepProps } from "./common";

/** 띄어쓰기와 끝의 마침표만 다르면 같은 첫마디(서버 ai/story._same과 같다). */
const same = (a: string, b: string) => {
  const key = (text: string) => plainText(text).replace(/\s+/g, "").replace(/\.+$/, "");
  return key(a) === key(b);
};

/** 대본을 다시 쓰거나 되돌릴 수 있는 단계(서버 shortform/rewrite.STAGES와 같다). */
const STAGES: Shortform["status"][] = ["script_review", "voice_wait", "final_review"];

/** 대본이 통째로 바뀌면 무엇을 다시 해야 하는지. 이 편에 있는 것만 말한다. */
function whatChanges(sf: Shortform): string {
  const hasPictures = sf.assets.some((asset) => asset.status !== "rejected");
  const again = [hasPictures && "그림", (sf.has_voice || sf.narration?.reuse) && "목소리"].filter(Boolean).join("과 ");
  const parts = ["대본 승인을 다시 해야 해요."];
  if (again) parts.push(`글이 달라지면 ${again}도 새로 받아야 해요.`);
  if (sf.has_video) parts.push("만든 영상은 지워지고 새로 만들어야 해요.");
  return parts.join(" ");
}

/**
 * [대본만 다시 쓰기](이슈 #142): 찾아 둔 사실은 그대로 두고 대본과 사실 확인만 다시 한다. 첫마디 후보를 고르거나 직접 적으면 그
 * 첫마디로, 그냥 누르면 새 후보부터. 어느 쪽이든 누르면 무엇이 바뀌는지 먼저 보여 주고 한 번 더 눌러야 시작한다.
 * 바꾸기 전 대본은 하나 남아 [이전 대본으로 되돌리기]로 맞바꿀 수 있다.
 */
export function RewriteCard({ sf, canEdit, busy, run }: Pick<StepProps, "sf" | "canEdit" | "busy" | "run">) {
  // null: 닫힘, "": 새 첫마디부터, 그 밖: 고른 첫마디
  const [picked, setPicked] = useState<string | null>(null);
  const [own, setOwn] = useState("");
  const hooks = sf.research.story?.hooks ?? [];
  const editable = canEdit && STAGES.includes(sf.status) && (sf.research.claims ?? []).length > 0;
  const fixedOpening = Boolean(sf.options.opening);

  if (sf.rewriting) {
    if (!canEdit) return null;
    return (
      <section className="card" aria-labelledby="rewrite-heading">
        <h2 id="rewrite-heading">대본을 다시 쓰고 있어요</h2>
        <p className="card-sub">
          새 대본이 다 될 때까지 아래 대본과 그림·목소리·영상은 그대로 있어요. 잘 안 되면 예전 것을 계속 써요.
        </p>
        <Button small disabled={busy} onClick={() => run(() => shortformApi.stopRewrite(sf))}>
          다시 쓰기 그만두기
        </Button>
      </section>
    );
  }
  if (!editable && !hooks.length) return null;

  // 첫 문장을 두 그림으로 나눈 대본은 장면 1·2를 이은 말이 첫마디다
  const firsts = [sf.scenes[0].text, sf.scenes.slice(0, 2).map((s) => s.text).join(" ")];
  const length = visibleLength(own.trim());
  const over = length > SHORTFORM_LIMITS.textMax;

  return (
    <section className="card" aria-labelledby="rewrite-heading">
      <h2 id="rewrite-heading">{hooks.length ? "첫마디" : "대본 다시 쓰기"}</h2>
      <p className="card-sub">
        {!editable
          ? "AI가 낸 첫마디 후보예요."
          : hooks.length && !fixedOpening
            ? "다른 첫마디를 고르면 대본을 처음부터 다시 써요. 누르면 먼저 한 번 물어봐요."
            : "찾아 둔 사실은 그대로 두고 대본만 새로 써요."}
      </p>
      {hooks.length > 0 && (
        <ul className={css.pickList} aria-label="첫마디 후보">
          {hooks.map((hook) => {
            const now = firsts.some((first) => same(hook, first));
            const title = (
              <span className={css.pickTitle}>
                {hook} {now && <span className="badge approved">✓ 지금 첫마디</span>}
              </span>
            );
            return (
              <li key={hook}>
                {editable && !fixedOpening && !now ? (
                  <button type="button" className={css.pickRow} aria-pressed={picked === hook} disabled={busy} onClick={() => setPicked(hook)}>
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
      {editable && !fixedOpening && (
        <details className="fold">
          <summary>첫마디 직접 적기</summary>
          <label htmlFor="own-hook" className="sr-only">
            직접 적은 첫마디
          </label>
          <textarea id="own-hook" rows={2} value={own} placeholder="당연하다고 여긴 것을 뒤집는 한 문장" onChange={(e) => setOwn(e.target.value)} />
          <p className="hint" style={{ margin: "4px 0 0" }}>
            <span className={`char-count${over ? " over" : ""}`}>
              {length}/{SHORTFORM_LIMITS.textMax}자
            </span>{" "}
            · 사실 목록에 없는 숫자·이름을 넣으면 검증에서 빨강이 돼요.
          </p>
          <div className="actions" style={{ marginTop: 8 }}>
            <Button small disabled={busy || over || !length || firsts.some((first) => same(own, first))} onClick={() => setPicked(own.trim().replace(/\s+/g, " "))}>
              이 문장으로 고르기
            </Button>
          </div>
        </details>
      )}
      {editable && picked !== null && (
        <div className="confirm neutral" role="alertdialog" aria-label="대본만 다시 쓰기" style={{ marginTop: 12 }}>
          <p style={{ fontWeight: 800 }}>{picked ? `“${picked}”` : "새 첫마디로 대본을 다시 써요"}</p>
          <p>
            지금 대본이 새 대본으로 바뀌어요. {whatChanges(sf)}
          </p>
          <p>
            지금 대본은 하나 남겨 둬서 되돌릴 수 있어요{sf.previous_script ? "(그 전에 남겨 둔 대본과 거기 올린 그림·목소리는 지워져요)" : ""}. 조사는 다시 하지
            않아요(0원, 몇 분 걸려요).
          </p>
          <div className="actions">
            <Button
              kind="primary"
              small
              disabled={busy}
              onClick={async () => {
                if (await run(() => shortformApi.rewrite(sf, picked))) {
                  setPicked(null);
                  setOwn("");
                }
              }}
            >
              {picked ? "이 첫마디로 다시 쓰기" : "대본만 다시 쓰기"}
            </Button>
            <Button small disabled={busy} onClick={() => setPicked(null)}>
              그만두기
            </Button>
          </div>
        </div>
      )}
      {editable && picked === null && (
        <div className="actions" style={{ marginTop: 12 }}>
          <Button small disabled={busy} onClick={() => setPicked("")}>
            대본만 다시 쓰기
          </Button>
          {sf.previous_script && (
            <ConfirmButton
              label="이전 대본으로 되돌리기"
              tone="cancel"
              what={`“${sf.previous_script.first}”로 시작하는 대본(장면 ${sf.previous_script.scenes}개)과 지금 대본을 맞바꿔요. 그때 쓰던 그림과 목소리도 돌아와요. 대본 승인을 다시 해야 해요.${sf.has_video ? " 만든 영상은 지워지고 새로 만들어야 해요." : ""}`}
              disabled={busy}
              onConfirm={() => run(() => shortformApi.previousScript(sf))}
            />
          )}
        </div>
      )}
    </section>
  );
}
