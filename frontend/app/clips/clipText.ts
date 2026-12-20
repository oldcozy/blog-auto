import { isClipWorking, type Clip } from "@/lib/api";

/** 배지 색: 다른 목록과 같은 공용 이름(.badge.<상태>)을 빌려 쓴다. */
export function clipBadge(clip: Clip): string {
  if (clip.status === "done") return "approved";
  if (clip.status === "failed") return "failed";
  if (isClipWorking(clip.status)) return "generating";
  return "draft";
}

/** 쇼츠 자막형 위 제목('작은 줄\n큰 줄[\n큰 줄]', 서버 scenes.top_title_parts와 같은 규칙). 줄 바꿈이 없으면 큰 줄만. */
export function splitTopTitle(headline: string): { small: string; big: string } {
  const text = (headline ?? "").replaceAll("\r", "");
  if (!text.includes("\n")) return { small: "", big: text };
  const [small, ...rest] = text.split("\n");
  return { small, big: rest.join("\n") };
}

/** 작은 줄·큰 줄을 저장할 모양으로. 둘 다 비면 빈 값(위 제목을 그리지 않음). */
export function joinTopTitle(small: string, big: string): string {
  return small.trim() || big.trim() ? `${small}\n${big}` : "";
}

/** 정보형에서 보이는 위 제목: 쇼츠 모양이면 큰 줄만 한 줄로. */
export function infoHeadline(headline: string): string {
  return headline.includes("\n") ? splitTopTitle(headline).big.split("\n").join(" ").trim() : headline;
}

export function clipName(clip: Clip): string {
  return clip.post?.name || clip.post?.title || `클립 #${clip.id}`;
}

/** 화면에 보일 장면 글자: 강조(==)와 자막 끊는 표시(숫자 사이가 아닌 /)를 뺀다(서버 scenes.plain_text와 같은 규칙). */
export function plainSceneText(text: string): string {
  return (text ?? "")
    .replaceAll("==", "")
    .split("\n")
    .map((line) => line.replace(/(?<!\d)\/|\/(?!\d)/g, " ").split(/\s+/).filter(Boolean).join(" "))
    .join("\n");
}

/** 길이 표시(화면 어디서나 같은 형식): 30초 안은 소수 한 자리("2.5초"), 30초부터는 정수("32초"). */
export function secondsLabel(seconds: number): string {
  const value = Number(seconds) || 0;
  return value >= 30 ? `${Math.round(value)}초` : `${value.toFixed(1)}초`;
}

/**
 * 서버 오류 문구 나누기: 앞 문장("대본을 만들지 못했어요.")은 누구나 보고, 뒤(원인·명령 같은 기술 내용)는 관리자만 '자세히'로.
 * 서버(worker)는 늘 쉬운 앞 문장 + 원인 순으로 적는다.
 */
export function splitClipError(text: string): { head: string; detail: string } {
  const value = (text ?? "").trim();
  const match = value.match(/^(.+?(?:요|다)\.)\s*([\s\S]*)$/);
  if (!match) return { head: value, detail: "" };
  const [, head, rest] = match;
  const keep = rest.match(/^(?:지금 장면 표는 그대로예요\.|대본이 너무 길어요\. 글을 줄이거나 다른 스타일로 만들어 보세요\.)\s*/); // 쉬운 덧붙임은 앞 문장에 남긴다
  return keep ? { head: `${head} ${keep[0].trim()}`, detail: rest.slice(keep[0].length).trim() } : { head, detail: rest.trim() };
}

/** 실패 뒤 할 일 한 줄(앞 문장으로 어떤 일이 실패했는지 고른다). */
export function clipErrorHint(head: string): string {
  if (head.startsWith("대본")) return "잠시 뒤 [대본 만들기]나 [대본 다시 쓰기]를 다시 눌러 주세요. 계속되면 관리자에게 알려 주세요.";
  if (head.startsWith("영상")) return "잠시 뒤 [영상 만들기]를 다시 눌러 주세요. 계속되면 관리자에게 알려 주세요.";
  if (head.startsWith("목소리")) return "목소리 파일을 다시 올리거나 목소리 없이 만들어 주세요. 계속되면 관리자에게 알려 주세요.";
  return "잠시 뒤 다시 해 주세요. 계속되면 관리자에게 알려 주세요.";
}

/** 클립 지우기 확인 문구(목록 `⋯` 메뉴·상세 맨 아래가 같은 말). 뮤즈 영상·요청도 같이 지워진다(12-13 infra 결정). */
export function clipDeleteWhat(clip: Pick<Clip, "video_url" | "muse_video_count" | "muse">): string {
  const parts = [clip.video_url ? "클립과 써봄 영상이 지워져요." : "클립이 지워져요."];
  const muse = clip.muse_video_count ?? 0;
  if (muse > 0) parts.push(`뮤즈 영상 ${muse}개도 함께 지워져요.`);
  else if (clip.muse && clip.muse.status !== "cancelled") parts.push("뮤즈에게 맡긴 요청도 함께 지워져요.");
  parts.push("글은 그대로 남아요.");
  return parts.join(" ");
}

/** 서버가 지우기를 막는 상태(대본 쓰는 중·영상 만드는 중). 대기 중은 지울 수 있다. */
export const isClipBusy = (clip: Pick<Clip, "status">) => clip.status === "scripting" || clip.status === "rendering";
