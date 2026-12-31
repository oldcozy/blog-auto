"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { pickGreeting } from "@/components/home/greetings";
import styles from "@/components/home/Home.module.css";
import { NewLink } from "@/components/NewLink";
import { homeApi, loginsApi, type HomeArea, type HomeSummary, type HomeTodo, type ServiceLoginView } from "@/lib/api";
import { SHOW_TRIALS } from "@/lib/features";
import { useSession } from "@/lib/session";

/**
 * 홈 '한눈에 보기'(2026-11-17, docs/tasks/home.md). 오늘 할 일 + 기능별 요약 카드(블로그·클립·카드뉴스, 체험단은 SHOW_TRIALS일 때만).
 * 숫자·할 일은 기능마다 GET /api/home/<기능>이 주고, 모양은 여기 한 곳에서 그린다.
 * 예전 주소 /?pick=1(글 고르기)은 새 카드뉴스 화면으로 보낸다.
 */

type AreaState = { data: HomeSummary | null; error: boolean; loaded: boolean };

const TRIALS_AREA = {
  id: "trials" as HomeArea,
  title: "체험단",
  href: "/trials",
  action: (
    <Link href="/trials?tab=candidates" className="btn">
      AI Pick 보기
    </Link>
  ),
};

// 순서: 블로그 → 클립 → 카드뉴스. 체험단 칸은 SHOW_TRIALS(lib/features.ts)가 true일 때만 맨 앞에 붙는다
const AREAS: { id: HomeArea; title: string; href: string; action: React.ReactNode }[] = [
  ...(SHOW_TRIALS ? [TRIALS_AREA] : []),
  { id: "blog", title: "블로그", href: "/blog", action: <NewLink href="/new" label="새 글" /> },
  { id: "clips", title: "클립", href: "/clips", action: <NewLink href="/clips/new" label="새 클립" /> },
  {
    id: "cards",
    title: "카드뉴스",
    href: "/collections",
    action: <NewLink href="/collections/new" label="새 카드뉴스" />,
  },
];

// 할 일을 가져오는 곳: 카드가 있는 영역 + 숏폼(카드 없음)
const TODO_AREAS: HomeArea[] = [...AREAS.map((a) => a.id), "shortforms"];

const MAX_TODOS = 6;
const EMPTY: AreaState = { data: null, error: false, loaded: false };

function todayLabel() {
  return new Intl.DateTimeFormat("ko-KR", { month: "long", day: "numeric", weekday: "short", timeZone: "Asia/Seoul" }).format(
    new Date(),
  );
}

function dueLabel(days: number | null) {
  if (days === null) return null;
  if (days < 0) return { text: `${-days}일 지남`, tone: styles.dueOver };
  if (days === 0) return { text: "오늘", tone: styles.dueOver };
  return { text: `D-${days}`, tone: days <= 3 ? styles.dueSoon : "" };
}

/** 기능들의 할 일을 합쳐 급한 순서로: priority → 마감 남은 날(없으면 뒤). */
function mergeTodos(states: Record<HomeArea, AreaState>): HomeTodo[] {
  const all = TODO_AREAS.flatMap((id) => states[id].data?.todos ?? []);
  return all
    .sort((x, y) => x.priority - y.priority || (x.due_days ?? 999) - (y.due_days ?? 999))
    .slice(0, MAX_TODOS);
}

export default function HomePage() {
  const session = useSession();
  const [states, setStates] = useState<Record<HomeArea, AreaState>>({
    trials: EMPTY,
    blog: EMPTY,
    clips: EMPTY,
    cards: EMPTY,
    shortforms: EMPTY,
  });
  // 풀린 로그인(무신사·쿠팡·Codex). 못 읽으면 조용히 넘어간다
  const [lostLogins, setLostLogins] = useState<ServiceLoginView[]>([]);

  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("pick") === "1") {
      window.location.replace("/collections/new");
      return;
    }
    let cancelled = false;
    loginsApi.list().then(
      (data) => !cancelled && setLostLogins(data.items.filter((item) => item.state === "lost")),
      () => {},
    );
    for (const id of TODO_AREAS) {
      homeApi.summary(id).then(
        (data) => !cancelled && setStates((cur) => ({ ...cur, [id]: { data, error: false, loaded: true } })),
        () => !cancelled && setStates((cur) => ({ ...cur, [id]: { data: null, error: true, loaded: true } })),
      );
    }
    return () => {
      cancelled = true;
    };
  }, []);

  const name = session?.authenticated ? (session.user?.display_name ?? null) : null;
  // 열 때마다 무작위 인사. 서버 그림과 어긋나지 않게 화면에 붙은 뒤 고르고, 이름이 정해지면 한 번 다시 고른다
  const [greeting, setGreeting] = useState("");
  useEffect(() => {
    if (session) setGreeting(pickGreeting(name));
  }, [session, name]);
  const loaded = TODO_AREAS.every((id) => states[id].loaded);
  const todos = mergeTodos(states);

  return (
    <main>
      <div className={styles.hello}>
        <h1 aria-live="polite">{greeting || " "}</h1>
        <p className={styles.date}>{todayLabel()}</p>
      </div>

      {lostLogins.map((login) => (
        <div key={login.service} className="notice error" role="alert">
          <strong>{login.label} 로그인이 풀렸어요.</strong> 멈춘 작업: {login.pauses}.
          <br />
          {login.how} <Link href={login.href}>화면으로 가기 ›</Link>
        </div>
      ))}

      <section className="card" aria-labelledby="todo-heading">
        <h2 id="todo-heading" className={styles.sectionTitle}>
          오늘 할 일
        </h2>
        {!loaded && todos.length === 0 ? (
          <p className="muted">불러오는 중…</p>
        ) : todos.length === 0 ? (
          <p className={styles.allClear}>{SHOW_TRIALS ? "지금 급한 일은 없어요. 새 체험단 AI Pick이나 글을 둘러보세요." : "지금 급한 일은 없어요. 새 글이나 클립을 만들어 보세요."}</p>
        ) : (
          <ul className={styles.todos}>
            {todos.map((todo) => {
              const due = dueLabel(todo.due_days);
              return (
                <li key={todo.key} className={styles.todo}>
                  {due && <span className={`${styles.due} ${due.tone}`}>{due.text}</span>}
                  <div className={styles.todoMain}>
                    <p className={styles.todoTitle}>{todo.title}</p>
                    {todo.detail && <p className={styles.todoDetail}>{todo.detail}</p>}
                  </div>
                  <Link href={todo.href} className="btn small">
                    {todo.action}
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <div className={styles.grid}>
        {AREAS.map((area) => {
          const state = states[area.id];
          const stats = state.data?.stats ?? [];
          return (
            <section key={area.id} className={`card ${styles.area}`} aria-labelledby={`area-${area.id}`}>
              <div className={styles.areaHead}>
                <h2 id={`area-${area.id}`}>{area.title}</h2>
                <Link href={area.href}>전체 보기 ›</Link>
              </div>
              {state.error ? (
                <p className={styles.areaError}>요약을 불러오지 못했어요.</p>
              ) : stats.length > 0 ? (
                <ul className={styles.stats}>
                  {stats.map((stat) => {
                    const body = (
                      <>
                        <span className={styles.statValue}>{stat.value ?? "–"}</span>
                        <span className={styles.statLabel}>{stat.label}</span>
                        {stat.note && <span className={styles.statNote}>{stat.note}</span>}
                      </>
                    );
                    return (
                      <li key={stat.key}>
                        {stat.href ? (
                          <Link href={stat.href} className={styles.stat}>
                            {body}
                          </Link>
                        ) : (
                          <span className={styles.stat}>{body}</span>
                        )}
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <p className={styles.areaError}>{state.loaded ? "아직 요약이 없어요." : "불러오는 중…"}</p>
              )}
              <div className={styles.areaAction}>{area.action}</div>
            </section>
          );
        })}
      </div>
    </main>
  );
}
