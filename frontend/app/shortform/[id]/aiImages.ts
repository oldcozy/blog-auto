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
};

/** 만들 차례를 기다리거나 만드는 중인 AI 그림 줄. */
export const pendingImages = (sf: Shortform): ShortformAsset[] =>
  sf.assets.filter((a) => a.kind === "gen_image" && (a.status === "queued" || a.status === "working"));

/** [AI 그림 모두 만들기]가 채울 장면(서버 assets.missing_for_ai): 비었거나 AI 그림 만들기가 실패한 장면. 올린 것은 건드리지 않는다. */
export const aiFillable = (sf: Shortform): number[] =>
  sf.visuals
    .filter((v) => {
      if (v.asset_id === null) return true;
      const asset = sf.assets.find((a) => a.id === v.asset_id);
      return asset?.kind === "gen_image" && asset.status === "failed";
    })
    .map((v) => v.n);
