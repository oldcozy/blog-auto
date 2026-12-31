import type { ReactNode } from "react";

const list = { paddingLeft: 24, margin: "4px 0 0" };

/** 화면에 나오는 영어 이름과 쉬운 뜻 */
function Name({ children, means }: { children: string; means?: string }) {
  return (
    <>
      <strong lang="en">{children}</strong>
      {means && `(${means})`}
    </>
  );
}

function Out({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

/** 처음 한 번 하는 준비(#262, 같은 순서의 자세한 글은 docs/tasks/instagram-upload.md). 관리자가 아니면 자기가 할 것만. */
export function InstagramSteps({ admin }: { admin: boolean }) {
  return (
    <details style={{ marginTop: 12 }}>
      <summary>준비 순서{admin ? " · 처음 한 번, 30~60분" : " · 처음 한 번"}</summary>
      <p className="hint">돈은 들지 않아요. 메뉴 이름은 조금 다르게 보일 수 있어요.</p>
      {admin && <h3 style={{ margin: "12px 0 0" }}>내 계정 준비</h3>}
      <ol style={list}>
        <li>
          <Out href="https://www.facebook.com/">페이스북</Out>에서 <strong>페이스북 계정 만들기</strong>. 2단계 인증도 켜 두세요.
        </li>
        <li>인스타 앱에서 내 계정이 프로페셔널 계정(크리에이터나 비즈니스)인지 확인하기. 아니면 인스타 앱 설정에서 프로페셔널 계정으로 바꾸기.</li>
        <li>페이스북에서 페이지 하나 만들기. 이름만 있으면 되고 글은 올리지 않아도 돼요.</li>
        <li>
          그 페이지에 인스타 계정 연결하기. 페이지 설정의 <Name means="연결된 계정">Linked accounts</Name>에 있어요.
        </li>
        {!admin && (
          <>
            <li>
              관리자에게 메타 앱의 <Name means="시험하는 사람">Tester</Name>로 초대해 달라고 하고, 페이스북에서 초대를 받아들이기.
            </li>
            <li>이 카드의 [인스타 연결]을 누르고, 페이스북 화면에서 만든 페이지와 인스타 계정을 골라 모두 허락하기.</li>
          </>
        )}
      </ol>
      {admin && (
        <>
          <h3 style={{ margin: "16px 0 0" }}>메타 앱 만들기</h3>
          <ol start={5} style={list}>
            <li>
              <Out href="https://developers.facebook.com/async/registration">메타 개발자로 등록하기</Out>. 약관에 동의하고 전화번호와 메일을 확인해요.
            </li>
            <li>
              <Out href="https://developers.facebook.com/apps/creation/">앱 만들기</Out>. 쓰임새는 <Name means="그 밖">Other</Name>, 종류는{" "}
              <Name means="비즈니스">Business</Name>를 골라요.
            </li>
            <li>
              앱 화면에서 <Name>Instagram</Name>의 <Name means="페이스북 로그인으로 설정">API setup with Facebook login</Name>과{" "}
              <Name means="비즈니스용 페이스북 로그인">Facebook Login for Business</Name>를 찾아 더하기.
              <span className="notice warn" style={{ display: "block", margin: "6px 0" }}>
                둘 중 하나라도 없으면 여기서 멈추고 알려 주세요. 다른 방법으로 바꿔야 해요.
              </span>
            </li>
            <li>
              <Name>Facebook Login for Business</Name> → <Name means="설정">Settings</Name>의{" "}
              <Name means="돌아올 주소">Valid OAuth Redirect URIs</Name>에 아래 &apos;메타 앱 값&apos;의 돌아올 주소를 붙여 넣고 저장하기.
            </li>
            <li>
              같은 메뉴의 <Name means="구성">Configurations</Name> → <Name means="구성 만들기">Create configuration</Name>. 이렇게 골라요.
              <ul style={{ paddingLeft: 18 }}>
                <li>
                  토큰 종류: <Name means="사용자 토큰">User access token</Name>
                </li>
                <li>
                  자산: <Name means="페이지">Pages</Name>, <Name means="인스타 계정">Instagram accounts</Name>
                </li>
                <li style={{ overflowWrap: "anywhere" }}>
                  권한 넷: instagram_basic, instagram_content_publish, pages_show_list, pages_read_engagement. 하나라도 없으면 멈추고 알려 주세요.
                </li>
              </ul>
              다 만들면 <Name means="구성 ID">Configuration ID</Name>가 나와요.
            </li>
            <li>
              <Name means="앱 설정">App settings</Name> → <Name means="기본">Basic</Name>에서 <Name means="앱 ID">App ID</Name>와{" "}
              <Name means="앱 시크릿">App secret</Name> 보기.
            </li>
            <li>아래 &apos;메타 앱 값&apos;에 세 값을 넣고 저장하기. 채팅이나 메모에는 남기지 마세요.</li>
            <li>[인스타 연결]을 누르고, 페이스북 화면에서 만든 페이지와 인스타 계정을 골라 모두 허락하기.</li>
          </ol>
          <p className="hint">
            앱을 공개(Live)로 바꾸기, 앱 심사(App Review), 비즈니스 인증은 하지 않아요. 다른 사람도 연결하려면 <span lang="en">App roles</span>(앱
            역할)에서 그 사람을 Tester로 초대해 주세요.
          </p>
        </>
      )}
    </details>
  );
}
