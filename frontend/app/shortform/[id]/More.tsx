"use client";

import { useId, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/Button";

import css from "../shortform.module.css";

/**
 * 버튼 줄 하나와 [더보기](#205). 자주 쓰는 버튼(shown)만 보이고 나머지(children)는 눌러 편다.
 * 접어도 안의 칸을 없애지 않고 숨기기만 한다: 적던 글과 열어 둔 확인 상자가 그대로 남는다. kept는 접혀 있을 때만 보이는 알림(적던 글이 있다는 말).
 */
export function More({ what, shown, kept, children }: { what: string; shown?: ReactNode; kept?: ReactNode; children?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <>
      <div className="actions" style={{ marginTop: 6 }}>
        {shown}
        {children && (
          <Button small grow={false} aria-label={`${what} ${open ? "접기" : "더보기"}`} aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
            {open ? "접기" : "더보기"}
          </Button>
        )}
        {!open && kept}
      </div>
      {children && (
        <div id={id} hidden={!open} className={css.more}>
          {children}
        </div>
      )}
    </>
  );
}
