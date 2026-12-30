"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { shortformApi } from "@/lib/api";
import { DraftKept, DraftNotice, useDraft, usePanelFocus } from "@/lib/draft";

import { DraftClear } from "./DraftClear";
import type { StepProps } from "./common";

const STAGES = ["script_review", "voice_wait", "final_review"];
const TITLE_MAX = 100;

/** 제목만 고치기(#167): 대본 확인·그림과 목소리 고르기·영상 확인에서. 아무것도 다시 만들지 않는다. */
export function TitleEdit({ sf, canEdit, busy, run }: Pick<StepProps, "sf" | "canEdit" | "busy" | "run">) {
  const [open, setOpen] = useState(false);
  const title = useDraft(`${sf.id}:title`, sf.title, TITLE_MAX);
  const panel = usePanelFocus<HTMLFormElement>(open, "title-open");
  if (!canEdit || !STAGES.includes(sf.status) || sf.script_topic || !sf.scenes.length) return null;
  if (!open) {
    return (
      <div className="actions" style={{ margin: "0 0 8px" }}>
        <Button id="title-open" small grow={false} disabled={busy} onClick={() => setOpen(true)}>
          제목 고치기
        </Button>
        <DraftKept draft={title} />
      </div>
    );
  }
  return (
    <form
      ref={panel}
      style={{ marginBottom: 12 }}
      onSubmit={async (e) => {
        e.preventDefault();
        if (!(await run(() => shortformApi.editTitle(sf, title.text)))) return;
        setOpen(false);
        title.clear();
      }}
    >
      <label htmlFor="shortform-title" className="sr-only">
        제목
      </label>
      <input id="shortform-title" type="text" disabled={busy} {...title.input} />
      <DraftNotice draft={title} />
      <p className="hint" style={{ margin: "4px 0 0" }}>
        제목만 바뀌어요. 영상에는 제목 글자가 없어서 다시 만들 것이 없고, 설명란은 새 제목을 따라가요.
        {/* 직접 쓴 담백하게 대본에는 찾아 둔 사실이 없어 그 단추가 없다(#211) */}
        {(sf.script_mood === "absurd" || (sf.research.claims ?? []).length > 0) && (
          <>
            {" "}
            묻는 것이 크게 달라지면 대본 탭의 [
            {sf.script_mood === "absurd" ? "대본 다시 쓰기" : "대본만 다시 쓰기"}]를 권해요.
          </>
        )}
      </p>
      <div className="actions" style={{ marginTop: 8 }}>
        <Button small type="submit" disabled={busy || !title.text.trim() || title.text.trim() === sf.title}>
          저장
        </Button>
        <Button
          small
          type="button"
          disabled={busy}
          onClick={() => setOpen(false)}
        >
          닫기
        </Button>
        <DraftClear fields={[[title, sf.title]]} inputId="shortform-title" disabled={busy} />
      </div>
    </form>
  );
}
