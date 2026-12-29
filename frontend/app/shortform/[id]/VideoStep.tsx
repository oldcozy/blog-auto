"use client";

import { Button } from "@/components/ui/Button";
import { shortformApi } from "@/lib/api";

import css from "../shortform.module.css";
import { colorCounts, isDoll, secondsLabel } from "../shortformText";
import type { StepProps } from "./common";
import { FinalCheckCard, SoundCard } from "./FinishCards";
import { DollCard } from "./DollCard";
import { MotionCard } from "./MotionCard";
import { MuseVoiceCard } from "./MuseVoiceCard";

/** 영상: 미리 보기, 장면별 그림 움직임(#128), 뮤즈 목소리(목소리 없이 만든 영상, #95), 확인 목록(사실 색 요약·AI 표시), [최종 승인]. 고치러 갈 때는 지난 단계 화면을 열고 거기서 돌아간다(StepBack, #145). */
export function VideoStep(props: StepProps) {
  const { sf, canEdit, busy, run, go } = props;
  const counts = colorCounts(sf.research.claims ?? []);
  const confirmed = (sf.research.claims ?? []).filter((c) => c.color === "yellow" && c.confirmed).length;
  const aiImages = sf.assets.filter((a) => a.ai_generated && a.status !== "rejected").length;
  const clipNotes = sf.has_video && !sf.old_video ? sf.visuals.flatMap((v) => v.video_plan?.notes ?? []) : [];
  const reviewing = sf.status === "final_review";
  // 초안 → 확정 → 고화질(#179)을 쓰는 편: 고화질을 만드는 동안 보이는 것도 초안이다. 초안을 만드는 동안 보이는 것은 고치기 전의 영상(#185)
  const stage = sf.finish?.stage ?? "";
  const draft = sf.has_video && (stage === "confirmed" || (stage === "draft" && !sf.old_video));

  return (
    <>
      {/* 만드는 중이고 보여 줄 영상이 없으면 맨 위 진행 칸만으로 충분하다(#205) */}
      {(sf.has_video || !sf.working) && (
        <section className="card" aria-labelledby="video-heading">
          <h2 id="video-heading">{draft ? "저화질 초안" : sf.old_video ? "예전 영상" : "완성 영상"}</h2>
          {draft && (
            <p className="card-sub">
              {stage === "confirmed" ? "고화질을 만드는 동안 볼 수 있어요." : `장면과 말이 맞는지 보는 영상이에요.${reviewing && canEdit ? " 괜찮으면 아래 [고화질로 만들기]를 눌러요." : ""}`}
            </p>
          )}
          {sf.old_video && stage !== "confirmed" && <p className="card-sub">고치기 전에 만든 영상이에요. 새 영상이 다 만들어지면 바뀌어요.</p>}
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
                  그림·목소리 탭에서 만들기
                </button>
              )}
            </p>
          )}
        </section>
      )}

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
      {isDoll(sf) ? <DollCard {...props} /> : <MotionCard {...props} />}
      <MuseVoiceCard {...props} />

      {sf.has_video && !sf.old_video && (
        <section className="card" aria-labelledby="check-heading">
          <h2 id="check-heading">확인 목록</h2>
          <ul className={css.checklist}>
            <li>
              {sf.script_mood === "absurd" ? "지어낸 이야기라 설명란에 한 줄로 알려요." : <>사실: 초록 {counts.green} · 노랑 {counts.yellow}(직접 확인 {confirmed}) · 빨강 {counts.red}</>}
            </li>
            <li>그림·영상 조각이 {sf.script_mood === "absurd" ? "읽는 말과" : "사실과"} 어긋나지 않는지 장면마다 봐 주세요.</li>
            <li>화면 속에 깨진 글자·이상한 간판·로고가 없는지 봐 주세요.</li>
            <li>
              AI 표시: AI로 만든 그림이나 영상 조각이 있으면 설명란에 AI 표시가 들어가요. 유튜브는 &apos;변경되거나 합성된 콘텐츠&apos;를 켜요.
              {aiImages ? ` 써봄이 만든 ${isDoll(sf) ? `인형 장면 ${aiImages}개` : `AI 그림 ${aiImages}장`}.` : ""}
            </li>
          </ul>
          {reviewing && canEdit && (
            <>
              <div className="actions">
                <Button disabled={busy} onClick={() => go("visual")}>
                  그림 고치기
                </Button>
                <Button disabled={busy} onClick={() => go("script")}>
                  대본 고치기
                </Button>
              </div>
              <div className="actions" style={{ marginTop: 8 }}>
                {draft ? (
                  <Button kind="primary" disabled={busy || !sf.finish?.can_confirm} onClick={() => run(() => shortformApi.highQuality(sf))}>
                    고화질로 만들기
                  </Button>
                ) : (
                  <Button
                    kind="primary"
                    disabled={busy}
                    onClick={async () => {
                      if (await run(() => shortformApi.approveFinal(sf))) go("share");
                    }}
                  >
                    최종 승인
                  </Button>
                )}
              </div>
              {draft && <p className="hint">초안과 똑같은 장면을 고화질로 다시 그려요. 목소리와 자막은 그대로예요. 최종 승인{sf.has_voice ? "은" : "과 뮤즈 목소리 입히기는"} 고화질 영상에서 해요.</p>}
            </>
          )}
          {sf.final_approved_at && <p className="hint">최종 승인했어요. 올리기 탭에서 내려받고 설명란을 복사해요.</p>}
        </section>
      )}
    </>
  );
}
