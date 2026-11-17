/**
 * 화면 밝기(2026-11-17): 자동(기기 설정) / 밝게 / 어둡게. 고른 값은 이 브라우저에 기억하고 <html data-theme>로 건다.
 * 처음 그리기 전에 layout.tsx의 작은 스크립트(THEME_BOOT)가 같은 값을 먼저 걸어 화면이 깜빡이지 않게 한다.
 */
export type ThemeChoice = "system" | "light" | "dark";

export const THEME_KEY = "sseobom:theme";

export function readTheme(): ThemeChoice {
  try {
    const saved = window.localStorage.getItem(THEME_KEY);
    return saved === "light" || saved === "dark" ? saved : "system";
  } catch {
    return "system";
  }
}

export function applyTheme(choice: ThemeChoice) {
  const root = document.documentElement;
  if (choice === "system") delete root.dataset.theme;
  else root.dataset.theme = choice;
  try {
    if (choice === "system") window.localStorage.removeItem(THEME_KEY);
    else window.localStorage.setItem(THEME_KEY, choice);
  } catch {
    // 저장이 막힌 브라우저면 이번 화면에만 적용
  }
}

/** 첫 그리기 전에 실행하는 스크립트(문자열). 저장된 값이 있으면 html에 data-theme를 건다. */
export const THEME_BOOT = `try{var t=localStorage.getItem("${THEME_KEY}");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;
