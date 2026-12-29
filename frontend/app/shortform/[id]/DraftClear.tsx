import { Button } from "@/components/ui/Button";
import type { Draft } from "@/lib/draft";

/**
 * [적던 글 지우기]: 글 적는 칸의 [닫기]는 적던 글을 남기므로(#205), 저장된 글로 되돌리는 길은 이것이다. 저장된 글과 다를 때만 보인다.
 * fields는 [적던 글, 저장된 글]. 칸에 넣지 않고 따로 보여 주는 글(draft.dropped)은 지우지 않으려고 clear() 대신 set()으로 되돌린다.
 */
export function DraftClear({ fields, inputId, disabled }: { fields: [Draft, string][]; inputId: string; disabled: boolean }) {
  if (!fields.some(([draft]) => draft.unsaved)) return null;
  return (
    <Button
      small
      type="button"
      disabled={disabled}
      onClick={() => {
        for (const [draft, saved] of fields) draft.set(saved);
        document.getElementById(inputId)?.focus(); // 이 버튼은 사라지므로 초점을 글 칸으로
      }}
    >
      적던 글 지우기
    </Button>
  );
}
