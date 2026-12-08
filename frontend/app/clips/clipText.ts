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
