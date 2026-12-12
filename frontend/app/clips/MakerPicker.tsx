import Link from "next/link";

import { CLIP_MAKERS, type ClipMaker } from "@/lib/api";
import { MUSE_NOT_CONNECTED } from "@/lib/api/muse";

import css from "./clips.module.css";

/**
 * 만들 곳 고르기(뮤즈 3단계): 써봄 / 뮤즈. 스타일 고르기와 같은 한 줄 버튼 모양.
 * museBlocked: 뮤즈를 고를 수 없는 까닭(완성 글이 아님·스타일·열쇠 없음). 있으면 뮤즈 줄에 까닭을 보이고 막는다.
 * 이미 뮤즈를 고른 뒤 막히면(스타일을 바꾸는 등) 고른 채로 두고 까닭만 보인다(부르는 쪽이 주 버튼을 막는다).
 */
export function MakerPicker({
  value,
  onChange,
  disabled,
  museBlocked,
}: {
  value: ClipMaker;
  onChange: (maker: ClipMaker) => void;
  disabled?: boolean;
  museBlocked?: string;
}) {
  return (
    <>
    <ul className="post-list" aria-label="만들 곳">
      {CLIP_MAKERS.map((maker) => {
        const blocked = maker.key === "muse" ? museBlocked : undefined;
        return (
          <li key={maker.key}>
            <button
              type="button"
              className={`post-row ${css.pickRow}`}
              aria-pressed={value === maker.key}
              disabled={disabled || (Boolean(blocked) && value !== maker.key)}
              onClick={() => onChange(maker.key)}
            >
              <span className="info">
                <span className="title">
                  {maker.label}
                  {value === maker.key && <span className={css.picked}>✓ 고름</span>}
                </span>
                <span className="excerpt">{maker.summary}</span>
                {blocked && <span className="meta">{blocked}</span>}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
    {museBlocked === MUSE_NOT_CONNECTED && (
      <p className="hint" style={{ margin: "8px 0 0", overflowWrap: "anywhere" }}>
        <Link href="/account">계정 관리 &gt; 뮤즈 연결</Link>
      </p>
    )}
    </>
  );
}

/** 뮤즈를 고를 수 없는 까닭(없으면 빈 값). 화면 두 곳(/clips/new, 클립 화면)이 같이 쓴다. */
export function museBlockReason({
  postStatus,
  style,
  connected,
}: {
  postStatus: string | undefined;
  style: string;
  connected: boolean | null;
}): string {
  if (postStatus !== "approved" && postStatus !== "published") return "승인했거나 올린 글만 뮤즈에게 맡길 수 있어요";
  if (style !== "story" && style !== "shorts") return "해설형·쇼츠 자막형만 뮤즈에게 맡길 수 있어요";
  if (connected === false) return MUSE_NOT_CONNECTED;
  return "";
}
