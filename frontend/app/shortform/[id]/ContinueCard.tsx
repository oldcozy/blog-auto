"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { SHORTFORM_LIMITS, shortformApi } from "@/lib/api";
import { DraftNotice, useDraft } from "@/lib/draft";

import type { StepProps } from "./common";

/** [이어서 만들기](#180): 병맛 편의 등장인물과 마지막 상황을 이어받은 새 편을 만들어 그 편으로 간다. 이 편은 그대로 둔다. */
export function ContinueCard({ sf, canEdit, busy, onError }: Pick<StepProps, "sf" | "canEdit" | "busy" | "onError">) {
  const router = useRouter();
  const seed = useDraft(`${sf.id}:continue`, "", SHORTFORM_LIMITS.seedMax);
  const [making, setMaking] = useState(false);
  if (!canEdit || !sf.can_continue) return null;

  async function make() {
    setMaking(true);
    onError("");
    try {
      const next = await shortformApi.continueStory(sf.id, seed.text.trim());
      seed.clear();
      router.push(`/shortform/${next.id}`);
    } catch (e) {
      onError((e as Error).message);
      setMaking(false);
    }
  }

  return (
    <section className="card" aria-labelledby="continue-heading">
      <h2 id="continue-heading">다음 이야기</h2>
      <p className="card-sub">같은 주인공과 이웃이 나오고, 이 편이 끝난 상황에서 시작하는 새 편을 만들어요. 이 편은 그대로 있어요.</p>
      <label htmlFor="continue-seed">이번에 벌어질 일(선택)</label>
      <input
        id="continue-seed"
        type="text"
        placeholder="비워 두면 AI가 이어서 지어요"
        {...seed.input}
      />
      <DraftNotice draft={seed} />
      <div className="actions" style={{ marginTop: 12 }}>
        <Button disabled={busy || making} onClick={make}>
          {making ? "만드는 중…" : "이어서 만들기"}
        </Button>
      </div>
    </section>
  );
}

/** 주제를 새로 정할 때(#183): 앞 편과 이어 쓸지. 끊어도 [시작]을 누르기 전에는 바뀌지 않는다. */
export function LinkChoice({ sf, cut, busy, onChange }: Pick<StepProps, "sf" | "busy"> & { cut: boolean; onChange: (cut: boolean) => void }) {
  if (!sf.continues) return null;
  return (
    <div className="actions" style={{ marginTop: 12, alignItems: "center" }}>
      <span style={{ overflowWrap: "anywhere" }} role="status">
        {cut ? (
          "앞 편과 잇지 않고 새 이야기로 써요."
        ) : (
          <>
            앞 편과 이어짐: <Link href={`/shortform/${sf.continues.id}`}>“{sf.continues.title}”</Link>
          </>
        )}
      </span>
      <Button small disabled={busy} onClick={() => onChange(!cut)}>
        {cut ? "다시 잇기" : "앞 편과 끊기"}
      </Button>
    </div>
  );
}

/** 이어서 만든 편이면 앞 편으로 가는 한 줄. */
export function ContinuesLine({ sf }: Pick<StepProps, "sf">) {
  if (!sf.continues || (sf.mood !== "absurd" && sf.script_mood !== "absurd")) return null;
  return (
    <p className="hint">
      <Link href={`/shortform/${sf.continues.id}`}>“{sf.continues.title}”</Link>에서 이어지는 이야기예요.
    </p>
  );
}
