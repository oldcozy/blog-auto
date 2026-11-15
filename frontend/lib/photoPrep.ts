/**
 * 올리기 전에 큰 사진을 브라우저에서 줄인다(휴대폰 원본 여러 장을 그대로 보내면 느리고 실패하기 쉽다).
 * 긴 변을 MAX_SIDE로 맞춰 JPEG로 바꾼다. 이미 작은 사진, 움직이는 GIF, 브라우저가 못 여는 형식(HEIC 등)은
 * 원본 그대로 보낸다(서버가 변환한다). 캔버스로 다시 그리면 촬영 정보(GPS 등)는 빠진다. 서버도 한 번 더 지운다.
 */
const MAX_SIDE = 2000;
const QUALITY = 0.88;

/** <img>로 연다. 요즘 브라우저는 <img>와 drawImage에 사진의 회전 정보(EXIF 방향)를 반영한다. */
function openImage(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("열 수 없는 사진"));
    };
    img.src = url;
  });
}

export async function shrinkPhoto(file: File): Promise<File> {
  if (typeof document === "undefined" || file.type === "image/gif") return file;
  try {
    const img = await openImage(file);
    const width = img.naturalWidth;
    const height = img.naturalHeight;
    if (!width || !height) return file;
    const scale = MAX_SIDE / Math.max(width, height);
    if (scale >= 1) return file; // 이미 작은 사진

    const canvas = document.createElement("canvas");
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    const ctx = canvas.getContext("2d");
    if (!ctx) return file;
    ctx.fillStyle = "#fff"; // 투명한 PNG가 검게 되지 않게
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", QUALITY));
    // 휴대폰 메모리를 바로 돌려준다
    canvas.width = 0;
    canvas.height = 0;
    if (!blob || blob.size >= file.size) return file;
    const name = file.name.replace(/\.[^.]+$/, "") + ".jpg";
    return new File([blob], name, { type: "image/jpeg", lastModified: file.lastModified });
  } catch {
    return file;
  }
}

/** 사진을 한 장씩 차례로 줄인다(동시에 하면 휴대폰 메모리가 모자랄 수 있다). */
export async function shrinkPhotos(files: File[], onProgress?: (done: number, total: number) => void): Promise<File[]> {
  const out: File[] = [];
  for (const file of files) {
    onProgress?.(out.length, files.length);
    out.push(await shrinkPhoto(file));
  }
  onProgress?.(out.length, files.length);
  return out;
}
