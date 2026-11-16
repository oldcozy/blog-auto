"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import styles from "@/components/Trials.module.css";
import { isNotFound, trialApi, type TrialImportItem, type TrialImportResult } from "@/lib/api";
import { copyText } from "@/lib/clipboard";
import { readJson, removeKey, writeJson } from "@/lib/storage";
import { buildBookmarklet, parseImportHash, parseLinkText } from "@/lib/trialImport";
import { TRIALS_TAB_KEY } from "@/lib/trialSequence";

/** 북마크릿으로 받은 목록을 가져오기 전까지 보관한다(로그인이 풀려 다녀와도 잃지 않게). */
const PENDING_KEY = "blog-auto:trials-import-pending";
const PENDING_HOURS = 24;

type Pending = { items: TrialImportItem[]; saved_at: number };

/**
 * 체험단 목록 가져오기. 무신사 체험단 목록 화면에서 북마크 "앱으로 보내기"를 누르면 이 화면이 `#d=<데이터>`로 열린다.
 * 서버는 무신사를 직접 읽지 않는다. 사용자가 보고 있는 화면의 링크만 넘어온다.
 */
export default function TrialImportPage() {
  const [origin, setOrigin] = useState("");
  const [items, setItems] = useState<TrialImportItem[] | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [hashError, setHashError] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<TrialImportResult | null>(null);
  const [touch, setTouch] = useState(false);

  useEffect(() => {
    setOrigin(window.location.origin);
    setTouch(window.matchMedia?.("(pointer: coarse)").matches ?? false);
    const parsed = parseImportHash(window.location.hash);
    if (parsed.kind !== "none") {
      // 처리한 뒤 주소 조각을 지운다(새로 고침·뒤로 가기에서 다시 뜨지 않게)
      window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
    }
    if (parsed.kind === "data") {
      writeJson(PENDING_KEY, { items: parsed.items, saved_at: Date.now() } satisfies Pending);
      setItems(parsed.items);
    } else if (parsed.kind === "empty") {
      setNotFound(true);
    } else if (parsed.kind === "error") {
      setHashError(parsed.message);
    } else {
      const pending = readJson<Pending>(PENDING_KEY);
      if (pending && Array.isArray(pending.items) && Date.now() - pending.saved_at < PENDING_HOURS * 3600000) {
        setItems(pending.items);
      } else if (pending) {
        removeKey(PENDING_KEY);
      }
    }
  }, []);

  async function runImport(list: TrialImportItem[], fromBookmarklet: boolean) {
    setBusy(true);
    setError("");
    setResult(null);
    try {
      const done = await trialApi.importTrials(list);
      setResult(done);
      if (fromBookmarklet) {
        removeKey(PENDING_KEY);
        setItems(null);
      }
      // 목록으로 가면 새로 들어온 것이 있는 추천 탭부터 보이게
      writeJson(TRIALS_TAB_KEY, "recommend");
      return true;
    } catch (e) {
      setError(isNotFound(e) ? "서버가 아직 가져오기를 지원하지 않아요. 서버를 새로 올린 뒤 다시 해 주세요." : (e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  function discard() {
    removeKey(PENDING_KEY);
    setItems(null);
  }

  const hasIncoming = Boolean(items?.length);

  return (
    <main>
      <div className="page-head">
        <h1>체험단 가져오기</h1>
        <p className="page-lead">무신사 체험단 목록 화면에서 보이는 체험단을 한 번에 이 앱으로 옮겨요.</p>
      </div>

      {notFound && (
        <div className="notice warn" role="status">
          <p>
            체험단 링크를 찾지 못했어요. 무신사 <strong>체험단 목록 화면</strong>에서 상품이 보이도록 아래로 조금 내린 뒤 북마크를 다시
            눌러 주세요.
          </p>
        </div>
      )}
      {hashError && <p className="notice error">{hashError}</p>}

      {result && <ImportResult result={result} />}
      {error && <p className="notice error">{error}</p>}

      {hasIncoming && items && (
        <section className="card" aria-labelledby="import-preview">
          <h2 id="import-preview">체험단 {items.length}개를 찾았어요</h2>
          <p className="card-sub">가져오면 내 규칙으로 추천·확인 필요·제외를 나눠요. 이미 있는 체험단은 비어 있던 정보만 채워요.</p>
          <ol className={styles.previewList}>
            {items.map((item) => (
              <li key={item.url}>
                {item.brand && <span className={styles.previewBrand}>{item.brand}</span>}
                <span>{item.title || item.url}</span>
              </li>
            ))}
          </ol>
          <div className="actions">
            <button type="button" className="btn primary grow" disabled={busy} onClick={() => runImport(items, true)}>
              {busy ? "가져오는 중…" : `${items.length}개 가져오기`}
            </button>
            <button type="button" className="btn" disabled={busy} onClick={discard}>
              버리기
            </button>
          </div>
        </section>
      )}

      <BookmarkletCard origin={origin} touch={touch} collapsed={hasIncoming || Boolean(result)} />
      <PasteCard busy={busy} onImport={(list) => runImport(list, false)} />

      <div className="actions" style={{ marginBottom: 24 }}>
        <Link href="/trials" className="btn grow">
          체험단 목록으로
        </Link>
      </div>
    </main>
  );
}

function ImportResult({ result }: { result: TrialImportResult }) {
  const existing = result.updated + result.skipped;
  return (
    <div className={`notice ${result.errors.length ? "warn" : "ok"}`} role="status">
      <p>
        새로 {result.added}개를 넣었어요.
        {existing > 0 && ` 이미 있던 ${existing}개는 그대로 두었어요${result.updated ? `(${result.updated}개는 빈 정보를 채움)` : ""}.`}
        {result.errors.length > 0 && ` 넣지 못한 것 ${result.errors.length}개:`}
      </p>
      {result.errors.length > 0 && (
        <ul className={styles.unmatched}>
          {result.errors.map((line, i) => (
            <li key={i}>{line}</li>
          ))}
        </ul>
      )}
      <div className="actions">
        <Link href="/trials" className="btn primary grow">
          체험단 목록으로
        </Link>
      </div>
    </div>
  );
}

/** 북마크 "앱으로 보내기" 만들기 안내. PC는 끌어다 놓기, 휴대폰은 코드 복사 후 북마크 주소 바꾸기. */
function BookmarkletCard({ origin, touch, collapsed }: { origin: string; touch: boolean; collapsed: boolean }) {
  const linkRef = useRef<HTMLAnchorElement>(null);
  const [copied, setCopied] = useState<"" | "ok" | "fail">("");
  const [clickedHere, setClickedHere] = useState(false);
  const code = origin ? buildBookmarklet(origin) : "";

  // React는 javascript: 주소를 href로 넣지 못하게 막아서 직접 넣는다
  useEffect(() => {
    if (linkRef.current && code) linkRef.current.setAttribute("href", code);
  }, [code]);

  async function copy() {
    try {
      await copyText(code);
      setCopied("ok");
    } catch {
      setCopied("fail");
    }
  }

  const pcSteps = (
    <ol className={styles.steps}>
      <li>
        아래 초록 버튼을 <strong>브라우저 북마크바로 끌어다 놓으세요.</strong> 북마크바가 안 보이면 Ctrl+Shift+B(맥은 ⌘+Shift+B).
      </li>
      <li>무신사 체험단 목록 화면을 열고 상품이 보이게 내린 뒤, 북마크바의 &apos;앱으로 보내기&apos;를 누르세요.</li>
      <li>이 화면이 새 탭으로 열리면 [가져오기]를 누르면 끝이에요.</li>
    </ol>
  );
  const phoneSteps = (
    <ol className={styles.steps}>
      <li>아래 [코드 복사]를 누르세요.</li>
      <li>
        아무 페이지에서나 북마크(즐겨찾기)를 하나 추가하고, 북마크 편집에서 이름을 <strong>앱으로 보내기</strong>, 주소(URL)를{" "}
        <strong>복사한 코드로 바꿔</strong> 저장하세요.
      </li>
      <li>
        무신사 체험단 목록 화면에서 주소창에 &apos;앱으로 보내기&apos;를 입력해 나오는 북마크를 누르세요(크롬). 사파리는 북마크 목록에서
        누르면 돼요.
      </li>
    </ol>
  );

  const body = (
    <>
      <p className="card-sub">
        한 번만 만들어 두면 돼요. 북마크는 지금 보고 있는 무신사 화면의 체험단 링크·이름·사진만 모아 이 앱으로 넘겨요. 무신사에 따로 접속하거나
        신청하지 않아요.
      </p>
      <div className={styles.bookmarkletRow}>
        <a
          ref={linkRef}
          className={`btn primary ${styles.bookmarklet}`}
          draggable
          onClick={(event) => {
            event.preventDefault();
            setClickedHere(true);
          }}
          aria-describedby="bookmarklet-help"
        >
          ★ 앱으로 보내기
        </a>
        <button type="button" className="btn" disabled={!code} onClick={copy}>
          {copied === "ok" ? "복사했어요 ✓" : "코드 복사"}
        </button>
      </div>
      {clickedHere && (
        <p className="notice warn" id="bookmarklet-help">
          여기서 누르는 버튼이 아니에요. 북마크바로 끌어다 놓거나(PC), 코드를 복사해 북마크 주소로 넣어 주세요(휴대폰).
        </p>
      )}
      {copied === "fail" && <p className="notice error">복사하지 못했어요. 아래 &apos;코드 보기&apos;에서 길게 눌러 직접 복사해 주세요.</p>}
      <details className="fold" open={!touch}>
        <summary>PC에서 만들기</summary>
        {pcSteps}
      </details>
      <details className="fold" open={touch}>
        <summary>휴대폰에서 만들기</summary>
        {phoneSteps}
      </details>
      <details className="fold">
        <summary>코드 보기</summary>
        <pre className={styles.instruction}>{code}</pre>
        <p className="hint">이 앱 주소({origin})로 보내는 코드예요. 앱 주소가 바뀌면 북마크를 새로 만드세요.</p>
      </details>
    </>
  );

  if (collapsed) {
    return (
      <section className="card">
        <details>
          <summary>
            <strong>북마크 &apos;앱으로 보내기&apos; 만들기</strong>
          </summary>
          {body}
        </details>
      </section>
    );
  }
  return (
    <section className="card" aria-labelledby="bookmarklet-heading">
      <h2 id="bookmarklet-heading">북마크 &apos;앱으로 보내기&apos; 만들기</h2>
      {body}
    </section>
  );
}

/** 대안: 체험단 링크를 여러 줄 붙여넣기. */
function PasteCard({ busy, onImport }: { busy: boolean; onImport: (items: TrialImportItem[]) => Promise<boolean> }) {
  const [text, setText] = useState("");
  const found = parseLinkText(text);

  return (
    <section className="card" aria-labelledby="import-paste">
      <h2 id="import-paste">링크 붙여넣기</h2>
      <p className="card-sub">북마크를 쓰기 어려우면 체험단 주소를 한 줄에 하나씩 붙여넣으세요. 이름·사진은 비어 있게 들어와요.</p>
      <label htmlFor="import-links" className="sr-only">
        체험단 주소들
      </label>
      <textarea
        id="import-links"
        rows={5}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={"https://www.musinsa.com/preuser/events/12345\nhttps://www.musinsa.com/preuser/events/12346"}
        disabled={busy}
      />
      <div className="actions">
        <button
          type="button"
          className="btn primary grow"
          disabled={busy || found.length === 0}
          onClick={async () => {
            if (await onImport(found)) setText("");
          }}
        >
          {busy ? "가져오는 중…" : found.length ? `링크 ${found.length}개 가져오기` : "링크를 붙여넣으세요"}
        </button>
      </div>
    </section>
  );
}
