import type { ButtonHTMLAttributes } from "react";

/**
 * 공통 버튼(docs/ui-rules.md). 종류는 셋:
 * - primary: 화면·카드에 하나뿐인 주 버튼(파랑)
 * - secondary: 보조(검은 테두리). 취소·멈추기·내려받기도 여기
 * - danger: 지우기(빨간 글자). 지우기는 바로 쓰지 말고 ConfirmButton으로 감싼다
 */
export type ButtonKind = "primary" | "secondary" | "danger";

export function buttonClass(kind: ButtonKind = "secondary", { small = false, grow = true } = {}): string {
  return ["btn", kind === "secondary" ? "" : kind, small ? "small" : "", grow ? "grow" : ""].filter(Boolean).join(" ");
}

export function Button({
  kind = "secondary",
  small,
  grow,
  className,
  type = "button",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: ButtonKind; small?: boolean; grow?: boolean }) {
  return <button type={type} className={[buttonClass(kind, { small, grow }), className].filter(Boolean).join(" ")} {...props} />;
}
