/**
 * 올리기 한 번에 붙이는 요청 번호(#282). crypto.randomUUID는 http 주소(localhost 아님)에는 없어서
 * 어디서나 되는 getRandomValues를 쓴다.
 */
export function newRequestId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
