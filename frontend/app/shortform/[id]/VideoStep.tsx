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
import { StepAction } from "./StepAction";

/** 영상: 지금 할 일(저화질 초안이면 [고화질로 만들기], 아니면 [최종 승인], #208)과 미리 보기·확인 목록, 소리, 장면별 그림 움직임(#128), 뮤즈
 * 목소리(목소리 없이 만든 영상, #95). [그림 고치기]·[대본 고치기]는 한 번에 그 단계로 돌아간다([돌아가기 취소]로 이 영상까지 그대로 돌아온다). */
export function VideoStep(props: StepProps) {
  const { sf, canEdit, busy, run, go, dock } = props;
  const counts = colorCounts(sf.research.claims ?? []);
  const confirmed = (sf.research.claims ?? []).filter((c) => c.color === "yellow" && c.confirmed).length;
  const aiImages = sf.assets.filter((a) => a.ai_generated && a.status !== "rejected").length;
  const clipNotes = sf.has_video && !sf.old_video ? sf.visuals.flatMap((v) => v.video_plan?.notes ?? []) : [];
  const reviewing = sf.status === "final_review";
  // 초안 → 확정 → 고화질(#179)을 쓰는 편: 고화질을 만드는 동안 보이는 것도 초안이다. 초안을 만드는 동안 보이는 것은 고치기 전의 영상(#185)
  const stage = sf.finish?.stage ?? "";
  const draft = sf.has_video && (stage === "confirmed" || (stage === "draft" && !sf.old_video));

  const deciding = reviewing && canEdit && sf.has_video && !sf.old_video;
  const ready = draft ? Boolean(sf.finish?.can_confirm) : (sf.finish?.can_approve ?? true);

  const player = sf.has_video && (
    <>
      <video className={css.video} src={shortformApi.videoUrl(sf)} controls playsInline preload="metadata" />
      <p className="muted small" style={{ textAlign: "center", margin: 0 }}>
        {secondsLabel(sf.video_seconds)}
      </p>
    </>
  );
  const checklist = sf.has_video && !sf.old_video && (
    <details className="fold" open>
      <summary>{deciding ? "누르기 전에 볼 것" : "확인 목록"}</summary>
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
    </details>
  );

  return (
    <>
      {deciding ? (
        <StepAction
          busy={busy}
          dock={dock}
          todo={draft ? "초안 보고 고화질로 만들기" : "완성본 보고 최종 승인하기"}
          starts={
            draft
              ? `장면과 말이 맞는지 봐 주세요. 아직 완성본이 아니에요. 누르면 똑같은 장면을 고화질로 다시 그려요. 목소리와 자막은 그대로예요. 최종 승인${sf.has_voice ? "은" : "과 뮤즈 목소리 입히기는"} 고화질 영상에서 해요.`
              : "이 영상이 그대로 올라갈 완성본이에요. 승인하면 올리기로 넘어가요. 그 뒤에는 그림과 문장을 고칠 수 없어요."
          }
          blocked={ready ? undefined : { why: ["지금은 누를 수 없어요. 화면을 새로 고쳐 주세요."], short: "지금은 누를 수 없어요. 화면을 새로 고쳐 주세요." }}
          button={
            draft
              ? { label: "고화질로 만들기", press: () => run(() => shortformApi.highQuality(sf)) }
              : {
                  label: "최종 승인",
                  // 띠는 늘 손가락 밑에 있고 승인은 되돌리기 어렵다(장면 자료를 정리한다): 스친 것으로 승인되지 않게 묻는다
                  confirm: { what: "이 영상을 완성본으로 정할까요? 승인하면 그림과 문장을 고칠 수 없어요.", label: "최종 승인하기" },
                  press: async () => {
                    const done = await run(() => shortformApi.approveFinal(sf));
                    if (done) go("share");
                    return done;
                  },
                }
          }
        >
          {player}
          <div className="actions" style={{ marginTop: 12 }}>
            <Button disabled={busy} onClick={() => run(() => shortformApi.back(sf, "voice"))}>
              그림 고치기
            </Button>
            <Button disabled={busy} onClick={() => run(() => shortformApi.back(sf, "script"))}>
              대본 고치기
            </Button>
          </div>
          <p className="hint">고치러 가도 이 영상은 남아 있어요. 거기서 [돌아가기 취소]를 누르면 그대로 돌아와요.</p>
          {checklist}
        </StepAction>
      ) : (
        /* 만드는 중이고 보여 줄 영상이 없으면 맨 위 진행 칸만으로 충분하다(#205) */
        (sf.has_video || !sf.working) && (
          <section className="card" aria-labelledby="video-heading">
            <h2 id="video-heading">{draft ? "저화질 초안" : sf.old_video ? "예전 영상" : "완성 영상"}</h2>
            {draft && <p className="card-sub">{stage === "confirmed" ? "고화질을 만드는 동안 볼 수 있어요." : "장면과 말이 맞는지 보는 영상이에요."}</p>}
            {sf.old_video && stage !== "confirmed" && <p className="card-sub">고치기 전에 만든 영상이에요. 새 영상이 다 만들어지면 바뀌어요.</p>}
            {player || (
              <p className="card-sub">
                아직 없어요.{" "}
                {sf.status === "voice_wait" && canEdit && (
                  <button type="button" className="link-btn" style={{ padding: 0 }} onClick={() => go("visual")}>
                    그림·목소리 탭에서 만들기
                  </button>
                )}
              </p>
            )}
            {sf.final_approved_at && <p className="hint">최종 승인했어요. 올리기 탭에서 내려받고 설명란을 복사해요.</p>}
            {checklist}
          </section>
        )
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
    </>
  );
}
