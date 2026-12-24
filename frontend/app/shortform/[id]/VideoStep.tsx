"use client";

import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { shortformApi } from "@/lib/api";

import css from "../shortform.module.css";
import { colorCounts, secondsLabel } from "../shortformText";
import type { StepProps } from "./common";
import { FinalCheckCard, SoundCard } from "./FinishCards";
import { MotionCard } from "./MotionCard";
import { MuseVoiceCard } from "./MuseVoiceCard";

/** [그림·목소리로 돌아가기] 확인 문구(단계 띠의 그림·목소리 탭도 같은 문구, page.tsx). */
export const REOPEN_WHAT =
  "그림·목소리 고르기로 돌아가요. 지금 영상은 지워지고 승인 ③이 풀려요(대본 승인과 받은 목소리는 그대로). 그림을 바꾼 뒤 [영상 만들기]를 다시 눌러요.";

/** 영상: 미리 보기, 장면별 그림 움직임(#128), 뮤즈 목소리(목소리 없이 만든 영상, #95), 확인 목록(사실 색 요약·AI 표시), [최종 승인](③), [그림·목소리로 돌아가기](#110)·[대본으로 되돌리기]. */
export function VideoStep(props: StepProps) {
  const { sf, canEdit, busy, run, go } = props;
  const counts = colorCounts(sf.research.claims ?? []);
  const confirmed = (sf.research.claims ?? []).filter((c) => c.color === "yellow" && c.confirmed).length;
  const aiImages = sf.assets.filter((a) => a.ai_generated && a.status !== "rejected").length;
  const clipNotes = sf.has_video ? sf.visuals.flatMap((v) => v.video_plan?.notes ?? []) : [];
  const reviewing = sf.status === "final_review";

  return (
    <>
      <section className="card" aria-labelledby="video-heading">
        <h2 id="video-heading">완성 영상</h2>
        {sf.has_video ? (
          <>
            <video className={css.video} src={shortformApi.videoUrl(sf)} controls playsInline preload="metadata" />
            <p className="muted small" style={{ textAlign: "center", margin: 0 }}>
              {secondsLabel(sf.video_seconds)}
            </p>
          </>
        ) : (
          <p className="card-sub">
            아직 없어요.{" "}
            {sf.status === "voice_wait" && canEdit && (
              <button type="button" className="link-btn" style={{ padding: 0 }} onClick={() => go("visual")}>
                그림·목소리 탭에서 [영상 만들기]
              </button>
            )}
          </p>
        )}
      </section>

      {clipNotes.length > 0 && (
        <div className="notice warn" role="note">
          {clipNotes.map((note) => (
            <p key={note} style={{ margin: 0 }}>
              {note}
            </p>
          ))}
        </div>
      )}
      <FinalCheckCard {...props} />
      {sf.has_video && <SoundCard {...props} />}
      <MotionCard {...props} />
      <MuseVoiceCard {...props} />

      {sf.has_video && (
        <section className="card" aria-labelledby="check-heading">
          <h2 id="check-heading">확인 목록</h2>
          <ul className={css.checklist}>
            <li>
              사실: 초록 {counts.green} · 노랑 {counts.yellow}(직접 확인 {confirmed}) · 빨강 {counts.red}
            </li>
            <li>그림·영상 조각이 사실과 어긋나지 않는지 장면마다 봐 주세요.</li>
            <li>화면 속에 깨진 글자·이상한 간판·로고가 없는지 봐 주세요.</li>
            <li>
              AI 표시: Flow 영상 조각처럼 AI로 만든 장면이 있으면 설명란에 AI 표시가 들어가요. 유튜브는 &apos;변경되거나 합성된 콘텐츠&apos;를 켜요.
              {aiImages ? ` 써봄이 만든 AI 그림 ${aiImages}장.` : ""}
            </li>
          </ul>
          {reviewing && canEdit && (
            <>
              <div className="actions">
                <ConfirmButton
                  label="그림·목소리로 돌아가기"
                  tone="cancel"
                  what={REOPEN_WHAT}
                  disabled={busy}
                  onConfirm={async () => {
                    if (await run(() => shortformApi.reopenVisual(sf))) go("visual");
                  }}
                />
                <ConfirmButton
                  label="대본으로 되돌리기"
                  tone="cancel"
                  what="대본 확인으로 돌아가요. 승인 ②·③을 다시 해야 해요."
                  disabled={busy}
                  onConfirm={async () => {
                    if (await run(() => shortformApi.back(sf, "script"))) go("script");
                  }}
                />
              </div>
              <div className="actions" style={{ marginTop: 8 }}>
                <Button
                  kind="primary"
                  disabled={busy}
                  onClick={async () => {
                    if (await run(() => shortformApi.approveFinal(sf))) go("share");
                  }}
                >
                  최종 승인
                </Button>
              </div>
            </>
          )}
          {sf.final_approved_at && <p className="hint">최종 승인했어요. 올리기 탭에서 내려받고 설명란을 복사해요.</p>}
        </section>
      )}
    </>
  );
}
