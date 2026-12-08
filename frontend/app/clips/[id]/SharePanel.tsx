"use client";

import { useEffect, useState } from "react";

import { clipApi, type Clip, type ClipSharePlace } from "@/lib/api";
import { copyText } from "@/lib/clipboard";

import { secondsLabel } from "../clipText";

const sizeLabel = (bytes: number) => (bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)}MB` : `${Math.round(bytes / 1024)}KB`);

const PROFILE_HINT = "링크는 프로필에 블로그 주소를 넣어 두세요.";

/** 올릴 곳마다 다른 것: 제목 칸이 있는지, 해시태그 몇 개가 알맞은지, 블로그 링크 도움말(8단계). */
const PLACES: { key: ClipSharePlace; label: string; title: boolean; tags: number; hint: string }[] = [
  { key: "youtube", label: "유튜브 쇼츠", title: true, tags: 5, hint: PROFILE_HINT },
  { key: "instagram", label: "인스타 릴스", title: false, tags: 5, hint: PROFILE_HINT },
  {
    key: "naver",
    label: "네이버 클립",
    title: true,
    tags: 10,
    hint: "네이버 클립 앱에서 올릴 때 '정보 스티커'의 블로그로 이 글을 연결하면 영상 위에 블로그 버튼을 띄울 수 있어요.",
  },
];

/** 제목은 글 제목(장소 | 문구) 그대로. 글이 지워졌으면 첫 줄 설명글. */
function titleOf(clip: Clip): string {
  const title = clip.post?.title || clip.caption.split("\n")[0] || "";
  return title.slice(0, 100);
}

/**
 * 올리기 단계: 영상 내려받기와 올릴 곳(유튜브 쇼츠·인스타 릴스·네이버 클립)마다 제목·설명·해시태그 복사.
 * 설명글·해시태그 고치기는 부르는 쪽(초안과 함께 저장)이 children으로 넣는다.
 */
export function SharePanel({
  clip,
  stale,
  onError,
  onMakeVideo,
  onSaved,
  children,
}: {
  clip: Clip;
  stale: boolean;
  onError: (message: string) => void;
  /** 영상이 없을 때 영상 단계로 가는 버튼(7단계: 영상은 마지막에 만든다). */
  onMakeVideo?: () => void;
  /** 글 주소를 저장한 뒤 새 클립(고치던 장면·설명글은 그대로 둔다). 없으면 주소 칸은 보기만. */
  onSaved?: (next: Clip) => void;
  children?: React.ReactNode;
}) {
  const [copied, setCopied] = useState("");
  const [blogUrl, setBlogUrl] = useState(clip.blog_url ?? "");
  const [savingUrl, setSavingUrl] = useState(false);
  const [urlMessage, setUrlMessage] = useState("");
  useEffect(() => setBlogUrl(clip.blog_url ?? ""), [clip.blog_url]);
  const urlChanged = blogUrl.trim() !== (clip.blog_url ?? "");

  async function saveUrl() {
    setSavingUrl(true);
    setUrlMessage("");
    try {
      const next = await clipApi.update(clip.id, { blog_url: blogUrl.trim() });
      onSaved?.(next);
      setUrlMessage(next.blog_url ? "저장했어요. 설명란에 같이 복사돼요." : "주소를 지웠어요.");
    } catch (e) {
      setUrlMessage((e as Error).message);
    } finally {
      setSavingUrl(false);
    }
  }

  async function copy(key: string, text: string) {
    try {
      await copyText(text);
      setCopied(key);
      setTimeout(() => setCopied(""), 2000);
    } catch {
      onError("복사하지 못했어요. 글자를 길게 눌러 직접 복사해 주세요.");
    }
  }

  const title = titleOf(clip);
  const tags = (count: number) => clip.hashtags.slice(0, count).map((t) => `#${t}`).join(" ");

  return (
    <>
      <section className="card" aria-labelledby="download-heading">
        <h2 id="download-heading">영상</h2>
        {clip.video_url ? (
          <>
            <p className="muted small" style={{ margin: "0 0 8px" }}>
              1080×1920 · {secondsLabel(clip.video_seconds)} · {sizeLabel(clip.video_bytes)}
            </p>
            <div className="actions">
              <a className="btn primary grow" href={clipApi.downloadUrl(clip.id)} download>
                내려받기(MP4)
              </a>
            </div>
            <p className="hint" style={{ marginTop: 8 }}>
              휴대폰에서는 사진 앱에 저장돼요. 각 앱에서 직접 올려요.
            </p>
          </>
        ) : (
          <>
            <p className="card-sub">영상을 먼저 만들어 주세요.</p>
            {onMakeVideo && (
              <div className="actions">
                <button type="button" className="btn primary grow" onClick={onMakeVideo}>
                  영상 만들러 가기
                </button>
              </div>
            )}
          </>
        )}
      </section>

      {clip.post && (
        <section className="card" aria-labelledby="blog-url-heading">
          <h2 id="blog-url-heading">네이버 블로그 글 주소</h2>
          <p className="card-sub">네이버에 올린 이 글의 주소를 붙여 두면 설명란에 링크가 같이 복사돼요.</p>
          <input
            type="url"
            inputMode="url"
            autoComplete="off"
            aria-labelledby="blog-url-heading"
            placeholder="https://blog.naver.com/..."
            value={blogUrl}
            maxLength={500}
            readOnly={!onSaved}
            onChange={(e) => {
              setBlogUrl(e.target.value);
              setUrlMessage("");
            }}
          />
          {onSaved && (
            <div className="actions" style={{ marginTop: 8 }}>
              <button type="button" className="btn small grow" disabled={!urlChanged || savingUrl} onClick={saveUrl}>
                {savingUrl ? "저장하는 중" : blogUrl.trim() || !clip.blog_url ? "주소 저장" : "주소 지우기"}
              </button>
            </div>
          )}
          {urlMessage && (
            <p className="hint" role="status" style={{ marginTop: 8 }}>
              {urlMessage}
            </p>
          )}
        </section>
      )}

      {children}

      <section className="card" aria-labelledby="places-heading">
        <h2 id="places-heading">올릴 곳</h2>
        {stale && <p className="hint">고친 설명글은 저장한 뒤 복사할 수 있어요.</p>}
        {!clip.caption.trim() && (
          <p className="hint" style={{ margin: "0 0 8px" }}>
            설명글이 비어 있어요. 위 [설명글·해시태그 고치기]에서 한 줄 요약을 적으면 같이 복사돼요.
          </p>
        )}
        {PLACES.map((place) => {
          const text = clip.share_texts?.[place.key] ?? clip.share_text;
          const desc = [text, tags(place.tags)].filter(Boolean).join("\n\n");
          return (
            <div key={place.key} style={{ padding: "10px 0", borderTop: "1px solid var(--border)" }}>
              <h3 style={{ margin: "0 0 4px" }}>{place.label}</h3>
              <p className="hint" style={{ margin: "0 0 8px" }}>
                {place.hint}
              </p>
              {text && (
                <p
                  className="muted small"
                  style={{ whiteSpace: "pre-line", margin: "0 0 8px", overflowWrap: "anywhere" }}
                  aria-label={`${place.label}에 복사될 설명`}
                >
                  {text}
                </p>
              )}
              <div className="actions">
                {place.title && (
                  <button type="button" className="btn small grow" disabled={!title || stale} onClick={() => copy(`${place.key}-title`, title)}>
                    {copied === `${place.key}-title` ? "복사했어요" : "제목"}
                  </button>
                )}
                <button type="button" className="btn small grow" disabled={!desc || stale} onClick={() => copy(`${place.key}-desc`, desc)}>
                  {copied === `${place.key}-desc` ? "복사했어요" : place.title ? "설명" : "설명+태그"}
                </button>
                {place.title && (
                  <button
                    type="button"
                    className="btn small grow"
                    disabled={!clip.hashtags.length || stale}
                    onClick={() => copy(`${place.key}-tags`, tags(place.tags))}
                  >
                    {copied === `${place.key}-tags` ? "복사했어요" : `해시태그 ${Math.min(place.tags, clip.hashtags.length)}개`}
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </section>
    </>
  );
}
