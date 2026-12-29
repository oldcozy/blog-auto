"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { SHORTFORM_LIMITS, shortformApi } from "@/lib/api";

import type { StepProps } from "./common";

/** [이어서 만들기](#180): 병맛 편의 등장인물과 마지막 상황을 이어받은 새 편을 만들어 그 편으로 간다. 이 편은 그대로 둔다. */
export function ContinueCard({ sf, canEdit, busy, onError }: Pick<StepProps, "sf" | "canEdit" | "busy" | "onError">) {
  const router = useRouter();
  const [seed, setSeed] = useState("");
  const [making, setMaking] = useState(false);
  if (!canEdit || !sf.can_continue) return null;

  async function make() {
    setMaking(true);
    onError("");
    try {
      const next = await shortformApi.continueStory(sf.id, seed.trim());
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
        value={seed}
        maxLength={SHORTFORM_LIMITS.seedMax}
        placeholder="비워 두면 AI가 이어서 지어요"
        onChange={(e) => setSeed(e.target.value)}
      />
      <div className="actions" style={{ marginTop: 12 }}>
        <Button disabled={busy || making} onClick={make}>
          {making ? "만드는 중…" : "이어서 만들기"}
        </Button>
      </div>
    </section>
  );
}

/** 이어서 만든 편이면 앞 편으로 가는 한 줄. */
export function ContinuesLine({ sf }: Pick<StepProps, "sf">) {
  if (!sf.continues) return null;
  return (
    <p className="hint">
      <Link href={`/shortform/${sf.continues.id}`}>“{sf.continues.title}”</Link>에서 이어지는 이야기예요.
    </p>
  );
}
