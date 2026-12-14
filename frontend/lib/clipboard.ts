/** 화면 밖에 임시 요소를 만들어 선택한 뒤 예전 방식(execCommand)으로 복사한다. */
function copyViaSelection(fill: (holder: HTMLElement) => void): boolean {
  const holder = document.createElement("div");
  holder.contentEditable = "true";
  holder.style.position = "fixed";
  holder.style.left = "-9999px";
  holder.style.top = "0";
  holder.style.whiteSpace = "pre-wrap";
  // 다크 모드의 글자색, 배경색이 서식으로 함께 복사되지 않게 한다
  holder.style.color = "#000";
  holder.style.background = "#fff";
  fill(holder);
  document.body.appendChild(holder);

  const selection = window.getSelection();
  const range = document.createRange();
  range.selectNodeContents(holder);
  selection?.removeAllRanges();
  selection?.addRange(range);
  try {
    return document.execCommand("copy");
  } finally {
    selection?.removeAllRanges();
    holder.remove();
  }
}

/** 글자만 복사한다. */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  // http 주소(같은 와이파이의 휴대폰 등)에서는 clipboard API가 없다
  if (!copyViaSelection((holder) => (holder.textContent = text))) throw new Error("copy failed");
}

/**
 * 서식(HTML)과 일반 글자를 함께 복사한다. 붙여넣는 쪽이 서식을 받으면 HTML을, 아니면 글자를 쓴다.
 * 서식까지 복사했으면 true, 글자만 복사했으면 false.
 */
export async function copyRich(html: string, text: string): Promise<boolean> {
  if (navigator.clipboard?.write && typeof ClipboardItem !== "undefined") {
    try {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/html": new Blob([html], { type: "text/html" }),
          "text/plain": new Blob([text], { type: "text/plain" }),
        }),
      ]);
      return true;
    } catch {
      // 권한 거부 등. 아래 방식으로 다시 시도한다
    }
  }
  if (copyViaSelection((holder) => (holder.innerHTML = html))) return true;
  await copyText(text);
  return false;
}

/** 이 브라우저가 이미지를 클립보드에 넣을 수 있는지(ClipboardItem의 image/png). 서버 렌더링 중에는 false. */
export function canCopyImage(): boolean {
  try {
    if (typeof navigator === "undefined" || typeof ClipboardItem === "undefined" || !navigator.clipboard?.write) return false;
    return typeof ClipboardItem.supports === "function" ? ClipboardItem.supports("image/png") : true;
  } catch {
    return false;
  }
}

/** 주소의 사진을 PNG로 바꾼다(클립보드는 image/png만 안정적으로 받는다). */
async function fetchAsPng(url: string): Promise<Blob> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`사진을 받지 못했습니다 (${response.status})`);
  const bitmap = await createImageBitmap(await response.blob());
  const canvas = document.createElement("canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  canvas.getContext("2d")?.drawImage(bitmap, 0, 0);
  bitmap.close();
  return new Promise((resolve, reject) =>
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("png 변환 실패"))), "image/png"),
  );
}

/**
 * 사진 한 장을 이미지로 복사한다. 누른 직후에 clipboard.write를 불러야 하는 브라우저(사파리)를 위해
 * 사진 받기를 Promise로 넘긴다.
 */
export async function copyImage(url: string): Promise<void> {
  await navigator.clipboard.write([new ClipboardItem({ "image/png": fetchAsPng(url) })]);
}
