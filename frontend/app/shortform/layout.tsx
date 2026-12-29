import type { ReactNode } from "react";

import css from "./shortform.module.css";

/** 숏폼 화면에만 쓰는 버튼 크기(shortform.module.css .screen). */
export default function Layout({ children }: { children: ReactNode }) {
  return <div className={css.screen}>{children}</div>;
}
