"use client";

import { useEffect, useRef, useState } from "react";

import { isNotFound, trialApi, type TrialDaily, type TrialDailyDay } from "@/lib/api";

import styles from "./Trials.module.css";

const timeLabel = (iso: string) => {
  const at = new Date(iso);
  const time = at.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false });
  const sameDay = at.toDateString() === new Date().toDateString();
  return sameDay ? time : `${at.getMonth() + 1}/${at.getDate()} ${time}`;
};

/** "11/17(화)" */
const dayLabel = (date: string) => {
  const [y, m, d] = date.split("-").map(Number);
  const weekday = "일월화수목금토"[new Date(y, m - 1, d).getDay()];
  return `${m}/${d}(${weekday})`;
};

const isActive = (day: TrialDailyDay | undefined) => day?.status === "queued" || day?.status === "running";

/** 그날 새로 올라온 수를 셀 수 있는지(본 번호를 기록한 고르기가 있음). 예전 서버(recorded 없음)는 센 것으로 본다. */
const isRecorded = (day: TrialDailyDay) => day.recorded !== false;

function newText(day: TrialDailyDay) {
  if (day.baseline) return `처음 기록(열려 있던 ${day.new}개)`;
  if (!isRecorded(day)) return "기록 전";
  return `${day.new}개`;
}

type Props = {
  /** [AI Pick 보기]: AI Pick 탭으로 옮긴다. */
  onShowCandidates: () => void;
  /** 바뀌면 다시 읽는다(설정 저장, 고르기 끝남 등). */
  refreshKey?: unknown;
};

/**
 * 매일 체험단 소식(docs/tasks/trials-daily.md): 오늘 새로 올라온 체험단 수와 AI가 고른 수, 최근 7일 표.
 * 하루 한 번 자동 고르기(신청 없음)가 만든다. 예전 서버(소식 API 없음)면 아무것도 보이지 않는다.
 */
export function TrialDailyPanel({ onShowCandidates, refreshKey }: Props) {
  const [data, setData] = useState<TrialDaily | null>(null);
  const [missing, setMissing] = useState(false);
  const refreshRef = useRef<() => void>(() => {});

  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      clearTimeout(timer);
      let active = false;
      try {
        const next = await trialApi.daily(7);
        if (stopped) return;
        setData(next);
        active = isActive(next.today);
      } catch (e) {
        if (!stopped && isNotFound(e)) setMissing(true);
      } finally {
        if (!stopped) timer = setTimeout(refresh, active ? 10000 : 60000);
      }
    }
    refreshRef.current = () => void refresh();
    void refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, []);

  useEffect(() => {
    refreshRef.current();
  }, [refreshKey]);

  if (missing || !data) return null;
  const today = data.today;
  const active = isActive(today);
  const hasToday = today.status !== "none";

  let line: string;
  // 홈 '오늘 새로'와 같은 말(처음 기록·훑는 중·아직 안 훑음·기록 전, backend routes.new_today_stat)
  if (active && today.pick_ids.length && !today.picked && !today.new) line = "오늘 새로: 훑는 중(Aside가 고르는 중)";
  else if (hasToday) {
    const scanned = typeof today.scanned === "number" ? ` · 목록 ${today.scanned}개 훑음` : "";
    const open = typeof today.scanned === "number" ? Math.max(today.scanned, today.new) : today.new;
    // 고르기 완료 문구(backend picks.headline)와 같은 두 줄. 첫 기록 날은 한 줄
    line = today.baseline
      ? `처음 기록이라 새로 올라온 수는 내일부터 나와요 · 열려 있는 전체 ${open}건 중 ${today.picked}건 골랐어요`
      : isRecorded(today) && typeof today.picked_new === "number"
        ? `${today.since || "지난 기록 이후"} 새로 올라온 체험단 ${today.new}건 · 그중 ${today.picked_new}건 골랐어요\n` +
          `(열려 있는 전체 ${typeof today.scanned === "number" ? today.scanned : "?"}건 · 오늘 후보로 담은 것 ${today.picked}건)`
        : isRecorded(today)
          ? `새로 올라온 ${today.new}개 · AI가 고른 ${today.picked}개${scanned}`
          : `오늘 새로: 기록 전(다음 고르기부터 셈) · AI가 고른 ${today.picked}개${scanned}`;
  }
  else line = "오늘 새로: 아직 안 훑음(오늘 고르기가 돌면 셈)";

  let next = "";
  if (!data.has_aside_profile) next = "Aside 프로필이 연결되면 매일 소식을 모아요.";
  else if (data.prompt_source === "none") next = data.no_prompt_message || "취향 문구를 한 번 적고 고르기를 돌리면 매일 소식이 시작돼요";
  else if (!data.auto_pick) next = "매일 자동 고르기가 꺼져 있어요. 체험단 설정에서 켤 수 있어요.";
  else if (data.login_lost) next = "무신사 로그인이 풀려 자동 고르기를 멈췄어요. 다시 로그인한 뒤 위의 [다시 로그인했어요]를 눌러 주세요.";
  else if (data.challenge_blocked) next = "무신사 보안 확인에 막혀 자동 고르기를 쉬고 있어요. 체크를 통과한 뒤 위의 [체크 통과했어요]를 눌러 주세요.";
  else if (data.next_daily_at && !active)
    next = data.next_daily_retry
      ? `앞선 자동 고르기가 실패해 ${timeLabel(data.next_daily_at)} 이후 한 번 더 골라요(PC·연결기·Aside 무신사 로그인이 켜져 있을 때)`
      : `다음 자동 고르기 ${timeLabel(data.next_daily_at)} 이후(PC·연결기·Aside 무신사 로그인이 켜져 있을 때)`;

  return (
    <section className={styles.checkBox} aria-label="매일 체험단 소식" aria-live="polite">
      <div className={styles.checkHead}>
        <p>
          <strong>매일 체험단 소식</strong>
          <br />
          <span className={styles.dailyLine} style={{ whiteSpace: "pre-line" }}>{line}</span>
        </p>
        {today.picked > 0 && (
          <button type="button" className="btn small" onClick={onShowCandidates}>
            AI Pick 보기
          </button>
        )}
      </div>
      <div className={styles.checkLines}>
        {active && <p>오늘 소식을 모으는 중이에요. Aside가 체험단 목록을 훑고 있어요.</p>}
        {today.status === "failed" && today.message && <p className="warn-text">{today.message}</p>}
        {next && <p>{next}</p>}
      </div>
      <details className={styles.more}>
        <summary>최근 7일</summary>
        <table className={styles.dailyTable}>
          <thead>
            <tr>
              <th scope="col">날짜</th>
              <th scope="col">새로</th>
              <th scope="col">AI 고름</th>
            </tr>
          </thead>
          <tbody>
            {data.days.map((day) => (
              <tr key={day.date}>
                <td>{dayLabel(day.date)}</td>
                <td>{day.status === "none" && !day.new ? "-" : newText(day)}</td>
                <td>{day.status === "none" && !day.picked ? "-" : `${day.picked}개`}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="hint" style={{ margin: "4px 0 0" }}>
          &apos;새로&apos;는 그날 Aside가 처음 본 체험단 수예요. 기록을 시작한 날은 그때 열려 있던 수예요.
        </p>
      </details>
    </section>
  );
}
