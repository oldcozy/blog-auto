/**
 * 누른 결과(안내, 복사하는 곳)가 화면 밖에 있으면 보이는 곳으로 옮기고 초점도 함께 옮긴다.
 * 움직임 줄이기 설정이면 바로 옮긴다. 대상에는 tabIndex={-1}이 있어야 초점이 간다.
 */
export function reveal(element: HTMLElement | null, block: ScrollLogicalPosition = "center") {
  if (!element) return;
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  element.focus({ preventScroll: true });
  element.scrollIntoView({ behavior: still ? "auto" : "smooth", block });
}
