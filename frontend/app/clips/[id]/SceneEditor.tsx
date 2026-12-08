import { CLIP_LIMITS, type ClipMedia, type ClipPhoto, type ClipScene, type ClipStyle } from "@/lib/api";

import css from "../clips.module.css";
import { plainSceneText, secondsLabel } from "../clipText";
import { mediaLabel } from "./MediaPanel";

/** 장면 그림 고르기 값: 글 사진 'p:번호', 직접 올린 소재 'm:id'. */
const sourceValue = (scene: ClipScene) => (scene.media != null ? `m:${scene.media}` : `p:${scene.photo ?? 1}`);

function sceneTag(index: number, count: number, style: ClipStyle): string {
  if (index === 0) {
    if (style === "story") return "첫 장면 · 가장 먹음직스러운 사진";
    return style === "info" ? "첫 장면 · 가게 소개" : "첫 장면 · 크게";
  }
  if (index === count - 1 && count > 1) {
    if (style === "story") return "마지막 장면 · 첫 장면 사진으로 끝나요";
    return style === "info"
      ? `마지막 장면 · 가게 정보 카드와 '${CLIP_LIMITS.tagline}'가 붙어요`
      : `마지막 장면 · '${CLIP_LIMITS.tagline}'가 붙어요`;
  }
  return `${index + 1}번째 장면`;
}

const PLACEHOLDER: Record<ClipStyle, string> = {
  story: "해설 한 구간(예: 창가 쪽 자리부터 / 보면)",
  basic: "자막(한 줄 16자 안팎, 최대 2줄)",
  shorts: "자막(한 줄 위주, 길어도 두 줄)",
  info: "자막(최대 2줄), 강조는 ==낱말==",
};

/** 장면 표 고치기: 사진, 자막, 길이, 순서, 빼기·더하기. readOnly면 보기만. */
export function SceneEditor({
  style,
  scenes,
  photos,
  media,
  readOnly,
  locked,
  onChange,
}: {
  style: ClipStyle;
  scenes: ClipScene[];
  photos: ClipPhoto[];
  media: ClipMedia[];
  readOnly: boolean;
  locked: boolean;
  onChange: (scenes: ClipScene[]) => void;
}) {
  const photoOf = (position?: number) => photos.find((p) => p.position === position);
  const usable = media.filter((m) => m.status !== "failed");
  const mediaOf = (id?: number) => media.find((m) => m.id === id);
  const mediaIndex = (id?: number) => media.findIndex((m) => m.id === id);

  function pickSource(index: number, value: string) {
    const [kind, raw] = value.split(":");
    const id = Number(raw);
    const { text, seconds } = scenes[index];
    onChange(
      scenes.map((scene, i) =>
        i !== index ? scene : kind === "m" ? { media: id, start: 0, text, seconds } : { photo: id, text, seconds },
      ),
    );
  }
  const total = scenes.reduce((sum, scene) => sum + (Number(scene.seconds) || 0), 0);
  const over = total > CLIP_LIMITS.totalMax;

  function patch(index: number, change: Partial<ClipScene>) {
    onChange(scenes.map((scene, i) => (i === index ? { ...scene, ...change } : scene)));
  }

  function move(index: number, by: number) {
    const next = [...scenes];
    const [item] = next.splice(index, 1);
    next.splice(index + by, 0, item);
    onChange(next);
  }

  function add() {
    const used = new Set(scenes.map((s) => s.photo).filter((n): n is number => n != null));
    const photo = photos.find((p) => !used.has(p.position))?.position ?? photos[0]?.position ?? 1;
    const next = [...scenes];
    next.splice(Math.max(scenes.length - 1, 0), 0, { photo, text: "", seconds: style === "shorts" || style === "story" ? 2.5 : 4 });
    onChange(next);
  }

  return (
    <>
      {scenes.length > 0 && (
      <p className="muted small" style={{ margin: "0 0 8px" }} aria-live="polite">
        장면 {scenes.length}개 · 모두 {secondsLabel(total)}
        {over
          ? ` · ${CLIP_LIMITS.totalMax}초를 넘어요`
          : style === "shorts" || style === "story"
            ? total > (style === "story" ? 30 : 35)
              ? style === "story"
                ? " · 해설형은 20~30초가 알맞아요"
                : " · 숏폼은 15~30초가 알맞아요"
              : ""
            : total < 20 && scenes.length
              ? " · 20~40초가 알맞아요"
              : ""}
      </p>
      )}
      {style === "story" && !readOnly && scenes.length > 0 && (
        <p className="muted small" style={{ margin: "0 0 8px" }}>
          &quot; / &quot;로 자막 끊을 곳을, ==낱말==로 색을 바꿔 보일 핵심어를 정할 수 있어요. 표시는 영상에 안 나와요.
        </p>
      )}
      <ol className={css.scenes}>
        {scenes.map((scene, index) => {
          const photo = scene.media == null ? photoOf(scene.photo) : undefined;
          const item = scene.media != null ? mediaOf(scene.media) : undefined;
          const thumb = photo?.url ?? item?.thumb_url;
          const isVideo = item?.kind === "video";
          return (
            <li key={index} className={css.scene}>
              {thumb ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  className={css.scenePhoto}
                  src={thumb}
                  alt={item ? mediaLabel(item, mediaIndex(item.id)) : `사진 ${scene.photo}`}
                  loading="lazy"
                />
              ) : (
                <span className={css.scenePhoto} aria-hidden="true" />
              )}
              <div className={css.sceneFields}>
                <span className={css.sceneTag}>{sceneTag(index, scenes.length, style)}</span>
                {readOnly ? (
                  <p style={{ margin: 0, whiteSpace: "pre-line" }}>{plainSceneText(scene.text) || "(자막 없음)"}</p>
                ) : (
                  <textarea
                    rows={style === "shorts" || style === "story" ? 3 : 2}
                    maxLength={style === "basic" ? CLIP_LIMITS.textMax : CLIP_LIMITS.textInputMax}
                    value={scene.text}
                    disabled={locked}
                    aria-label={`${index + 1}번째 장면 자막`}
                    placeholder={PLACEHOLDER[style]}
                    onChange={(e) => patch(index, { text: e.target.value })}
                  />
                )}
                <div className={css.sceneRow}>
                  {readOnly ? (
                    <span className="muted small">
                      {item ? mediaLabel(item, mediaIndex(item.id)) : `사진 ${scene.photo}`}
                      {isVideo ? ` · ${scene.start ?? 0}초부터` : ""} · {secondsLabel(scene.seconds)}
                    </span>
                  ) : (
                    <>
                      <select
                        value={sourceValue(scene)}
                        disabled={locked}
                        aria-label={`${index + 1}번째 장면 사진·영상`}
                        onChange={(e) => pickSource(index, e.target.value)}
                      >
                        {usable.length > 0 && (
                          <optgroup label="직접 찍은 영상·사진">
                            {usable.map((m) => (
                              <option key={m.id} value={`m:${m.id}`}>
                                {mediaLabel(m, mediaIndex(m.id))}
                                {m.status !== "ready" ? ` (${m.status_label})` : ""}
                              </option>
                            ))}
                          </optgroup>
                        )}
                        <optgroup label="글 사진">
                          {photos.map((p) => (
                            <option key={p.position} value={`p:${p.position}`}>
                              사진 {p.position}
                              {p.note ? ` · ${p.note.slice(0, 12)}` : ""}
                            </option>
                          ))}
                        </optgroup>
                        {scene.media != null && !item && <option value={sourceValue(scene)}>지운 영상·사진</option>}
                      </select>
                      {isVideo && (
                        <>
                          <input
                            className={css.seconds}
                            type="number"
                            inputMode="decimal"
                            min={0}
                            max={Math.max((item?.seconds || 60) - 1, 0)}
                            step={0.5}
                            value={scene.start ?? 0}
                            disabled={locked}
                            aria-label={`${index + 1}번째 장면 영상 시작 위치(초)`}
                            onChange={(e) => patch(index, { start: Number(e.target.value) })}
                          />
                          <span className="muted small">초부터</span>
                        </>
                      )}
                      <input
                        className={css.seconds}
                        type="number"
                        inputMode="decimal"
                        min={CLIP_LIMITS.secondsMin}
                        max={CLIP_LIMITS.secondsMax}
                        step={0.5}
                        value={scene.seconds}
                        disabled={locked}
                        aria-label={`${index + 1}번째 장면 길이(초)`}
                        onChange={(e) => patch(index, { seconds: Number(e.target.value) })}
                      />
                      <span className="muted small">초</span>
                      <button type="button" className="btn small" disabled={locked || index === 0} onClick={() => move(index, -1)} aria-label="위로">
                        ↑
                      </button>
                      <button
                        type="button"
                        className="btn small"
                        disabled={locked || index === scenes.length - 1}
                        onClick={() => move(index, 1)}
                        aria-label="아래로"
                      >
                        ↓
                      </button>
                      <button
                        type="button"
                        className="btn small danger"
                        disabled={locked || scenes.length <= 1}
                        onClick={() => onChange(scenes.filter((_, i) => i !== index))}
                      >
                        빼기
                      </button>
                    </>
                  )}
                </div>
              </div>
            </li>
          );
        })}
      </ol>
      {!readOnly && (
        <div className="actions">
          <button type="button" className="btn soft grow" disabled={locked || scenes.length >= CLIP_LIMITS.scenesMax} onClick={add}>
            장면 더하기
          </button>
        </div>
      )}
    </>
  );
}
