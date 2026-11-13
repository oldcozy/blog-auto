/**
 * 파일 공유(Web Share). 휴대폰에서 "사진에 저장"이나 다른 앱으로 넘길 때 쓴다.
 * 공유가 안 되는 환경(대부분의 PC 브라우저, http 주소)에서는 canShareFiles()가 false이고, 화면은 개별 저장을 보여준다.
 */

/** 이 브라우저가 이미지 파일 공유를 지원하는지. 서버 렌더링 중에는 false. */
export function canShareFiles(): boolean {
  try {
    if (typeof navigator === "undefined" || !navigator.canShare) return false;
    const probe = new File([new Uint8Array([0xff, 0xd8, 0xff])], "probe.jpg", { type: "image/jpeg" });
    return navigator.canShare({ files: [probe] });
  } catch {
    return false;
  }
}

/** 주소의 이미지를 파일로 받는다. */
export async function fetchAsFile(url: string, name: string): Promise<File> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`사진을 받지 못했습니다 (${response.status})`);
  const blob = await response.blob();
  return new File([blob], name, { type: blob.type || "image/jpeg" });
}

export type ShareResult = "shared" | "cancelled" | "needs-tap" | "unsupported";

/**
 * 파일을 공유한다. 파일을 받는 동안 브라우저가 "사용자가 누른 직후" 상태를 잃으면(아이폰 사파리) 공유가 거절되는데,
 * 그때는 "needs-tap"을 돌려준다. 화면은 받은 파일을 들고 있다가 한 번 더 누르게 하면 된다.
 */
export async function shareFiles(files: File[], title: string): Promise<ShareResult> {
  if (!navigator.canShare?.({ files })) return "unsupported";
  try {
    await navigator.share({ files, title });
    return "shared";
  } catch (e) {
    const name = (e as Error).name;
    if (name === "AbortError") return "cancelled";
    if (name === "NotAllowedError") return "needs-tap";
    throw e;
  }
}
