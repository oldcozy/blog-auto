"use client";

import Link from "next/link";
import { useState } from "react";

import { NewLink } from "@/components/NewLink";
import { ScopeSwitch, useScope } from "@/components/ScopeSwitch";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { WorkerNotice } from "@/components/WorkerNotice";
import { api, isNotFound, shortformApi, type Shortform, type ShortformUsage, type WorkerStatus } from "@/lib/api";
import { usePolling } from "@/lib/poll";

import { plainText, secondsLabel, shortformName, statusBadge, workingLine } from "./shortformText";
import { UsageCard } from "./UsageCard";

import css from "./shortform.module.css";

const REFRESH_MS = 4000;
const SCOPE_KEY = "blog-auto:shortform-scope";

const dateLabel = (iso: string) =>
  new Date(iso).toLocaleString("ko-KR", { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

function excerpt(sf: Shortform): string {
  if (sf.working) return workingLine(sf);
  if (sf.error) return sf.error.split("\n")[0];
  const scenes = sf.scenes.map((s) => plainText(s.text)).slice(0, 2).join(" · ");
  return scenes || sf.topic || sf.seed || "아직 주제가 없어요.";
}

/** 그림 장면의 첫 파일(영상 조각만 있으면 빈 칸). */
function Thumb({ sf }: { sf: Shortform }) {
  const first = sf.visuals.find((v) => v.has_file && v.asset_kind !== "upload_video");
  if (!first) return <span className={css.thumb} aria-hidden="true" />;
  // eslint-disable-next-line @next/next/no-img-element
  return <img className={css.thumb} src={shortformApi.scene.fileUrl(sf.id, first.n, first.asset_id)} alt="" loading="lazy" />;
}

function ItemMenu({ sf, onDeleted, onError }: { sf: Shortform; onDeleted: (id: number) => void; onError: (message: string) => void }) {
  const busy = sf.working && !sf.status.endsWith("_queued"); // 서버는 하는 중일 때만 지우기를 막는다
  return (
    <div style={{ padding: "0 16px 12px" }}>
      <details>
        <summary className="iconSummary" aria-label={`${shortformName(sf)} 메뉴`}>⋯</summary>
        <div className="actions" style={{ marginTop: 8 }}>
          <ConfirmButton
            label="숏폼 지우기"
            what="대본·사실·올린 그림·목소리·영상이 모두 지워져요. 이미 쓴 돈 기록은 남아요."
            disabled={busy}
            onConfirm={async () => {
              await shortformApi.remove(sf.id);
              onDeleted(sf.id);
            }}
            onError={onError}
          />
          {busy && <p className="hint">만드는 중이에요. 그만둔 뒤 지울 수 있어요.</p>}
        </div>
      </details>
    </div>
  );
}

export default function ShortformListPage() {
  const [items, setItems] = useState<Shortform[] | null>(null);
  const [usage, setUsage] = useState<ShortformUsage | null>(null);
  const [usageFailed, setUsageFailed] = useState(false);
  const [error, setError] = useState("");
  const [menuError, setMenuError] = useState("");
  const [unsupported, setUnsupported] = useState(false);
  const [worker, setWorker] = useState<WorkerStatus | null>(null);
  const [scope, chooseScope] = useScope(SCOPE_KEY);

  usePolling(
    async (live) => {
      let data: Shortform[];
      // 사용량이 실패해도 목록은 보이게(사용량 칸만 "불러오지 못함")
      const usageRead = shortformApi.usage().then(
        (value) => value,
        () => null,
      );
      try {
        data = await shortformApi.list(scope ?? undefined);
      } catch (e) {
        if (!live()) return false;
        if (isNotFound(e)) {
          setUnsupported(true);
          setItems([]);
          return false;
        }
        setError((e as Error).message);
        throw e;
      }
      const used = await usageRead;
      const working = data.some((s) => s.working);
      const workerStatus = working ? await api.workerStatus() : null;
      if (!live()) return false;
      setItems(data);
      if (used) setUsage(used); // 한 번 실패해도 전에 읽은 값은 둔다
      setUsageFailed(used === null);
      setWorker(workerStatus);
      setError("");
      return working;
    },
    REFRESH_MS,
    { enabled: scope !== null, key: scope },
  );

  return (
    <main>
      <div className="page-head">
        <div className="page-head-row">
          <h1>숏폼</h1>
          <div className="page-head-actions">
            <NewLink href="/shortform/new" label="새 숏폼" short="새 숏폼" />
          </div>
        </div>
        <p className="page-lead">
          {scope === "all"
            ? "모든 사람의 숏폼이에요. 다른 사람 것은 이름이 붙고, 열어서 보거나 내려받기만 할 수 있어요."
            : "주제 한 줄로 시작해요. AI가 출처 있는 사실로 60초 대본을 쓰고, 세 번 확인해서 질 좋은 한 편을 만들어요."}
        </p>
      </div>
      {!unsupported && <UsageCard usage={usage} failed={usageFailed} />}
      {!unsupported && <ScopeSwitch scope={scope} onChange={chooseScope} labels={["전체", "내 숏폼"]} />}
      <WorkerNotice worker={worker} />
      {error && <p className="notice error">{error} 다시 연결하는 중…</p>}
      {!error && items === null && <p className="muted">불러오는 중…</p>}
      {unsupported && <p className="notice warn">서버가 아직 숏폼 기능을 지원하지 않아요. 서버를 새로 올린 뒤 다시 열어 주세요.</p>}
      {menuError && (
        <p className="notice error" role="alert">
          {menuError}
        </p>
      )}

      {!unsupported && items?.length === 0 && (
        <div className="card empty">
          <p>
            아직 숏폼이 없어요.
            <br />
            궁금한 주제 한 줄을 적으면 조사·대본·사실 확인까지 AI가 하고,
            <br />
            사람은 대본·영상을 확인해요.
          </p>
          <Link href="/shortform/new" className="btn primary">
            주제 적고 시작하기
          </Link>
        </div>
      )}

      {items && items.length > 0 && (
        <ul className="post-list">
          {items.map((sf) => (
            <li key={sf.id}>
              <Link href={`/shortform/${sf.id}`} className="post-row">
                <div className="info">
                  <div className="title">{shortformName(sf)}</div>
                  <div className="excerpt">{excerpt(sf)}</div>
                  <div className="meta">
                    <span className={`badge ${statusBadge(sf)}`}>{sf.status_label}</span>
                    {sf.can_edit && sf.next_action && <span className="badge draft">다음: {sf.next_action}</span>}
                    {!sf.can_edit && sf.owner && <span className="owner-tag">{sf.owner.display_name}</span>}
                    {sf.has_video && <span>영상 {secondsLabel(sf.video_seconds)}</span>}
                    {!sf.has_video && sf.scenes.length > 0 && <span>장면 {sf.scenes.length}개</span>}
                    <span>{dateLabel(sf.created_at)}</span>
                  </div>
                </div>
                <Thumb sf={sf} />
              </Link>
              {sf.can_edit && (
                <ItemMenu
                  sf={sf}
                  onDeleted={(id) => {
                    setMenuError("");
                    setItems((list) => list && list.filter((s) => s.id !== id));
                  }}
                  onError={setMenuError}
                />
              )}
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
