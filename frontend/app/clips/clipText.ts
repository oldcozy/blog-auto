import { isClipWorking, type Clip } from "@/lib/api";

/** 배지 색: 다른 목록과 같은 공용 이름(.badge.<상태>)을 빌려 쓴다. */
export function clipBadge(clip: Clip): string {
  if (clip.status === "done") return "approved";
  if (clip.status === "failed") return "failed";
  if (isClipWorking(clip.status)) return "generating";
  return "draft";
}

export function clipName(clip: Clip): string {
  return clip.post?.name || clip.post?.title || `클립 #${clip.id}`;
}
