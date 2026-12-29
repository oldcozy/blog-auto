import Link from "next/link";

/** 까닭 글이 [Codex 다시 로그인]을 말하면 그 버튼이 있는 블로그 화면으로 가는 링크를 붙인다(이슈 #198). 숏폼 화면에는 그 버튼이 없다. */
export function LoginHint({ text }: { text: string }) {
  if (!text.includes("[Codex 다시 로그인]")) return null;
  return (
    <>
      {" "}
      <Link href="/blog">블로그 화면에서 다시 로그인하기</Link>
    </>
  );
}
