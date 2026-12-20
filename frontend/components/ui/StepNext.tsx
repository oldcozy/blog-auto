import { Button } from "./Button";

/**
 * 단계 화면의 [다음: …] 버튼(docs/ui-rules.md "자리"). 그 탭 마지막 작업 카드의 맨 아래 줄에 넣는다
 * (화면 맨 아래 카드 밖에 혼자 두지 않는다). 기본은 보조 버튼, 그 탭에 주 버튼이 따로 없을 때만 primary.
 */
export function StepNext({ label, onClick, primary = false }: { label: string; onClick: () => void; primary?: boolean }) {
  return (
    <div className="actions step-next">
      <Button kind={primary ? "primary" : "secondary"} onClick={onClick}>
        다음: {label}
      </Button>
    </div>
  );
}
