"use client";

import { useEffect, useState } from "react";

import { buttonClass } from "@/components/ui/Button";
import { isNotFound, shortformApi, type ShortformDescription } from "@/lib/api";
import { museResultUrl } from "@/lib/api/muse";
import { copyText } from "@/lib/clipboard";

import css from "../shortform.module.css";
import type { StepProps } from "./common";
import { ContinueCard } from "./ContinueCard";
import { ExampleCard } from "./FinishCards";
import { InstagramUpload } from "./InstagramUpload";
import { YoutubeUpload } from "./YoutubeUpload";

const PLACES: { key: keyof ShortformDescription; label: string }[] = [
  { key: "youtube", label: "유튜브 쇼츠" },
  { key: "instagram", label: "인스타 릴스" },
  { key: "naver", label: "네이버 클립" },
];

/** 올리기(최종 승인 뒤): 유튜브와 인스타는 앱에서 바로(YoutubeUpload·InstagramUpload, 주인만), 직접 올릴 때는 [영상 내려받기]와 설명란 복사. */
export function ShareStep(props: StepProps) {
  const { sf, onError, go } = props;
  const [description, setDescription] = useState<ShortformDescription | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "missing" | "error">("loading");
  const [copied, setCopied] = useState("");
  const open = Boolean(sf.final_approved_at) && sf.has_video;
  const museVoice = sf.muse_voice?.result?.results.find((r) => r.variant === "with_voice") ?? null;

  useEffect(() => {
    if (!open) return;
    let live = true;
    setState("loading");
    shortformApi
      .description(sf.id)
      .then((data) => {
        if (!live) return;
        setDescription(data);
        setState("ready");
      })
      .catch((e) => {
        if (live) setState(isNotFound(e) ? "missing" : "error");
      });
    return () => {
      live = false;
    };
  }, [open, sf.id, sf.updated_at]);

  async function copy(key: string, text: string) {
    try {
      await copyText(text);
      setCopied(key);
      setTimeout(() => setCopied(""), 2000);
    } catch {
      onError("복사하지 못했어요. 글자를 길게 눌러 직접 복사해 주세요.");
    }
  }

  if (!open) {
    return (
      <p className="notice" role="note">
        영상을 최종 승인하면 열려요.{" "}
        <button type="button" className="link-btn" style={{ padding: 0, color: "inherit" }} onClick={() => go("video")}>
          영상 탭으로
        </button>
      </p>
    );
  }

  return (
    <>
      {sf.can_edit && <YoutubeUpload key={`youtube-${sf.id}`} sf={sf} />}
      {sf.can_edit && <InstagramUpload key={`instagram-${sf.id}`} sf={sf} />}
      <section className="card" aria-labelledby="download-heading">
        <h2 id="download-heading">영상 내려받기</h2>
        <p className="notice warn" role="note" style={{ marginTop: 0 }}>
          유튜브에 직접 올릴 때는 &apos;변경되거나 합성된 콘텐츠&apos;를 켜 주세요.
        </p>
        <div className="actions">
          <a className={buttonClass(sf.can_edit ? "secondary" : "primary")} href={shortformApi.downloadUrl(sf.id)} download>
            영상 내려받기
          </a>
          {museVoice && (
            <a className={buttonClass()} href={museResultUrl(museVoice, true)} download>
              뮤즈 목소리 판 내려받기
            </a>
          )}
        </div>
        {!museVoice && !sf.has_voice && sf.can_edit && (
          <p className="hint">
            목소리 없이 만든 영상이에요. 영상 탭에서 뮤즈에게 목소리를 입힐 수 있어요(기다리지 않고 이 영상을 올려도 돼요).
          </p>
        )}
      </section>
      <section className="card" aria-labelledby="desc-heading">
        <h2 id="desc-heading">설명란</h2>
        {state === "loading" && <p className="muted">불러오는 중…</p>}
        {state === "missing" && <p className="card-sub">설명란 준비 중이에요. 서버에 설명란 기능이 들어오면 여기서 복사할 수 있어요.</p>}
        {state === "error" && <p className="notice error">설명란을 불러오지 못했어요. 잠시 뒤 다시 열어 주세요.</p>}
        {state === "ready" &&
          description &&
          PLACES.map((place) => (
            <div key={place.key} className={css.place}>
              <h3 style={{ margin: "0 0 6px" }}>{place.label}</h3>
              <textarea className={css.copyBox} readOnly value={description[place.key] ?? ""} aria-label={`${place.label} 설명란`} />
              <div className="actions" style={{ marginTop: 6 }}>
                <button type="button" className="btn small grow" disabled={!description[place.key]} onClick={() => copy(place.key, description[place.key])}>
                  {copied === place.key ? "복사했어요" : `${place.label} 설명 복사`}
                </button>
              </div>
            </div>
          ))}
      </section>
      <ContinueCard {...props} />
      {sf.script_mood !== "absurd" && <ExampleCard {...props} />}
    </>
  );
}
