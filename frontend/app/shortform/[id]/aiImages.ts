// 숏폼 AI 그림(이슈 #90): [AI 그림 모두 만들기]·[다시 그리기]. 서버 app/shortform/api.py make_missing_images·redraw_scene.
// 그림 제공자는 서버 설정(codex면 ChatGPT 구독 0원). 쓸 수 있는지는 usage.image_off가 비었는지로 본다.
import type { Shortform, ShortformAsset } from "@/lib/api";
import { json, request } from "@/lib/api/core";

const base = (sf: Pick<Shortform, "updated_at">) => ({ base_updated_at: sf.updated_at });

export const aiImageApi = {
  /** 그림·영상 조각이 빠진 장면(비었거나 만들기 실패)만 AI 그림으로 채운다 */
  missing: (sf: Shortform) => request<Shortform>(`/shortforms/${sf.id}/images`, json("POST", base(sf))),
  /** 그 장면을 AI 그림으로 새로 만든다(지금 것은 버림). 영상 확인에서 하면 승인 ③만 풀린다 */
  redraw: (sf: Shortform, n: number) => request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/redraw`, json("POST", base(sf))),
  /** [글자 빼고 그림만](#116): 카드 장면을 글자 없는 그림으로. 배경 그림이 있으면 그대로, 없으면 AI 그림을 새로 그린다 */
  pictureOnly: (sf: Shortform, n: number) =>
    request<Shortform>(`/shortforms/${sf.id}/scenes/${n}/picture-only`, json("POST", base(sf))),
  /** [AI 그림 전체 다시 그리기](#110): AI 그림 장면(실패 포함)과 글자 카드 장면(배경 그림, #114)을 모두 새로 그린다. 올린 것은 그대로. wish는 인형 편에서 바라는 것 한 줄(#185) */
  redrawAll: (sf: Shortform, wish = "") => request<Shortform>(`/shortforms/${sf.id}/images/redraw-all`, json("POST", { ...base(sf), wish })),
};

/** AI가 그리는 줄: AI 그림과 글자 카드(배경 그림, #114). */
const drawnByAi = (asset: ShortformAsset | undefined): boolean => asset?.kind === "gen_image" || asset?.kind === "card" || asset?.kind === "doll";

/** [AI 그림 전체 다시 그리기]가 새로 그릴 장면(서버 assets.ai_redrawable): 지금 붙은 것이 AI 그림이나 글자 카드(다 됐거나 실패)인 장면. */
export const aiRedrawable = (sf: Shortform): number[] =>
  sf.visuals
    .filter((v) => {
      const asset = v.asset_id === null ? undefined : sf.assets.find((a) => a.id === v.asset_id);
      return drawnByAi(asset) && (asset?.status === "done" || asset?.status === "failed");
    })
    .map((v) => v.n);

/** 장면(#114부터 글자 카드 포함)에 샷 계획(shot·setting)이 빠졌는지(서버 writer.needs_shot_plan). #107 전에 만든 예전 편. */
export const needsShotPlan = (sf: Shortform): boolean =>
  sf.scenes.some((s) => !s.visual?.shot || !s.visual?.setting?.trim());

const waiting = (asset: ShortformAsset): boolean => asset.status === "queued" || asset.status === "working";

/** 앞으로 만들 AI 그림 장수: 대기·만드는 중인 줄(글자 카드 배경, 속 그림 포함) + 앞 그림이 다 되면 이어서 만들 속 그림(#140). */
export const pendingImages = (sf: Shortform): number =>
  sf.assets.filter((a) => (drawnByAi(a) || a.kind === "gen_after") && waiting(a)).length +
  withReveal(sf, sf.assets.filter((a) => a.kind === "gen_image" && waiting(a)).map((a) => a.scene_no));

/** 이 장면들을 새로 그릴 때 함께 만들 속 그림 수(카드로 바꾼 장면에는 만들지 않는다). */
export const withReveal = (sf: Shortform, numbers: number[]): number =>
  sf.visuals.filter((v) => numbers.includes(v.n) && v.reveal && v.asset_kind !== "card").length;

/** [AI 그림 모두 만들기]가 채울 장면(서버 assets.missing_for_ai): 비었거나 AI 그림 만들기가 실패한 장면. 올린 것은 건드리지 않는다. */
export const aiFillable = (sf: Shortform): number[] =>
  sf.visuals
    .filter((v) => {
      if (v.asset_id === null) return true;
      const asset = sf.assets.find((a) => a.id === v.asset_id);
      return (asset?.kind === "gen_image" || asset?.kind === "doll") && asset.status === "failed";
    })
    .map((v) => v.n);
