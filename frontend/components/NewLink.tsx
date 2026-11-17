import Link from "next/link";

/**
 * 목록 화면 머리의 '새로 만들기' 주 버튼(+ 아이콘 + 이름). 새 글·새 카드뉴스가 같은 모양을 쓴다(2026-11-17).
 * 설정 버튼(SettingsLink)과 나란히 놓으면 이쪽이 주 동작(초록)이다. short는 좁은 휴대폰에서 줄여 보여 줄 이름.
 */
export function NewLink({ href, label, short }: { href: string; label: string; short?: string }) {
  return (
    <Link href={href} className="btn small primary new-link">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"
        strokeLinecap="round" aria-hidden="true">
        <path d="M12 5v14M5 12h14" />
      </svg>
      {short ? (
        <>
          <span className="new-link-full">{label}</span>
          <span className="new-link-short" aria-hidden="true">{short}</span>
        </>
      ) : (
        label
      )}
    </Link>
  );
}
