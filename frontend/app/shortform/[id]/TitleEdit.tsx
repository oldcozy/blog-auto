"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { shortformApi } from "@/lib/api";

import type { StepProps } from "./common";

const STAGES = ["script_review", "voice_wait", "final_review"];
const TITLE_MAX = 100;

/** 제목만 고치기(#167): 대본 확인·그림과 목소리 고르기·영상 확인에서. 아무것도 다시 만들지 않는다. */
export function TitleEdit({ sf, canEdit, busy, run }: Pick<StepProps, "sf" | "canEdit" | "busy" | "run">) {
  const [title, setTitle] = useState<string | null>(null);
  if (!canEdit || !STAGES.includes(sf.status) || sf.script_topic || !sf.scenes.length) return null;
  if (title === null) {
    return (
      <div className="actions" style={{ margin: "0 0 8px" }}>
        <Button small grow={false} disabled={busy} onClick={() => setTitle(sf.title)}>
          제목 고치기
        </Button>
      </div>
    );
  }
  return (
    <form
      style={{ marginBottom: 12 }}
      onSubmit={async (e) => {
        e.preventDefault();
        if (await run(() => shortformApi.editTitle(sf, title))) setTitle(null);
      }}
    >
      <label htmlFor="shortform-title" className="sr-only">
        제목
      </label>
      <input id="shortform-title" type="text" value={title} maxLength={TITLE_MAX} disabled={busy} onChange={(e) => setTitle(e.target.value)} />
      <p className="hint" style={{ margin: "4px 0 0" }}>
        제목만 바뀌어요. 영상에는 제목 글자가 없어서 다시 만들 것이 없고, 설명란은 새 제목을 따라가요. 묻는 것이 크게 달라지면 [대본만 다시 쓰기]를
        권해요.
      </p>
      <div className="actions" style={{ marginTop: 8 }}>
        <Button kind="primary" small type="submit" disabled={busy || !title.trim() || title.trim() === sf.title}>
          저장
        </Button>
        <Button small type="button" disabled={busy} onClick={() => setTitle(null)}>
          그만두기
        </Button>
      </div>
    </form>
  );
}
