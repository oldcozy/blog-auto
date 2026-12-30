import { SHORTFORM_LIMITS, type ShortformMood } from "@/lib/api";

import { plainText, secondsLabel } from "./shortformText";

/*
 * 써 둔 대본(#211)을 누르기 전에 미리 세어 보여 준다. 나누는 규칙은 서버 shortform/paste.py와 같다: 한 줄이 장면 하나, 빈 줄은 건너뛰고
 * 줄 앞의 번호와 양끝 공백만 뗀다. 여기서는 알리기만 하고 글은 적은 그대로 보낸다(자르지 않는다).
 */
const NUMBER = /^(?:[0-9]{1,2}[.)](?![0-9.)])|[①-⑳㉑-㉟])\s*/;
const EDGE = /^[\s\u200b\ufeff\x1c-\x1f\x85]+|[\s\u200b\ufeff\x1c-\x1f\x85]+$/g;
const strip = (line: string) => line.replace(EDGE, "");
const CHARS_PER_SECOND = 7.2; // 서버 ai/shortform.CHARS_PER_SECOND
const TOLD = 5;

export const splitLines = (text: string): string[] =>
  text
    .replaceAll("\0", "")
    .split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/)
    .map((line) => strip(strip(line).replace(NUMBER, "")))
    .filter(Boolean);

const sceneSeconds = (line: string) => Math.max(1.5, Math.round((Array.from(plainText(line).replace(/\s/g, "")).length / CHARS_PER_SECOND) * 10) / 10);

export type PasteCheck = { count: number; time: string; tooLong: boolean; problems: string[] };

export function checkPaste(text: string, mood: ShortformMood): PasteCheck {
  const lines = splitLines(text);
  const lengths = lines.map((line) => Array.from(plainText(line)).length);
  const [low, high] = SHORTFORM_LIMITS.pasteLines[mood];
  const max = SHORTFORM_LIMITS.textMax;
  const long = lengths.flatMap((length, i) => (length > max ? [`${i + 1}번째 줄이 ${length}자예요. ${max}자까지 넣을 수 있어요.`] : []));
  const problems = long.slice(0, TOLD);
  if (long.length > TOLD) problems.push(`긴 줄이 ${long.length - TOLD}개 더 있어요.`);
  lengths.forEach((length, i) => length || problems.push(`${i + 1}번째 줄에 읽을 글이 없어요.`));
  if (lines.length > high) problems.push(`지금 ${lines.length}줄이에요. ${high}줄까지 넣을 수 있어요.`);
  if (lines.length && lines.length < low) problems.push(`지금 ${lines.length}줄이에요. ${low}줄부터 넣을 수 있어요.`);
  const seconds = lines.reduce((sum, line) => sum + sceneSeconds(line), 0);
  return { count: lines.length, time: secondsLabel(Math.round(seconds)), tooLong: seconds > SHORTFORM_LIMITS.secondsMax, problems };
}
