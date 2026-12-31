# 인스타 릴스에 올리기 ①: 계정 연결 (#262, #221의 2단계)

지금 있는 것은 **연결까지**다. 올리는 코드는 없다(다음 배정). 설계와 근거는 이슈 #251, 유튜브 쪽은 `shortform-upload.md`.
코드: `backend/app/social/`의 `instagram.py`·`meta_login.py`·`meta.py`, 화면 `frontend/app/account/InstagramConnect.tsx`·`InstagramSteps.tsx`, 시험 `backend/tests/test_social_instagram.py`·`test_social_migration.py`(가짜 메타 `tests/fake_meta.py`).

## 메타 앱을 만들면 가장 먼저 볼 것
새로 만든 메타 앱에서 이 길이 열리는지는 **아직 확인하지 못했다**(문서에 닫혔다는 말은 없지만 "기존 페이지 연결용"이라고 적혀 있다). 앱을 만들자마자 아래 셋을 본다.

1. **Instagram**에 **API setup with Facebook login**(페이스북 로그인으로 설정)이 있는지
2. **Facebook Login for Business**(비즈니스용 페이스북 로그인)가 있는지
3. 구성을 만들 때 권한 넷이 모두 나오는지: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`

**하나라도 없으면 거기서 멈추고 알린다.** 다른 방법(통합 로그인, 아래 "C로 바꿀 때")으로 바꿔야 한다.

## 처음 한 번 (30~60분, 돈은 들지 않음)
화면 이름은 메타 문서의 영어 이름이다. 한국어로 보이거나 조금 다를 수 있다. 값은 채팅·이슈·메모에 남기지 않는다.

**내 계정 준비**(연결하는 사람마다)
1. 페이스북 계정을 만든다. 2단계 인증을 켜 둔다(페이지가 요구하는데 없으면 올리기가 실패할 수 있다).
2. 인스타 계정이 프로페셔널 계정(크리에이터나 비즈니스)인지 본다.
3. 페이스북에서 페이지를 하나 만든다. 이름만 있으면 되고 글은 올리지 않아도 된다.
4. 페이지 설정의 Linked accounts(연결된 계정)에서 인스타 계정을 연결한다. *메뉴 이름은 확인하지 못했다.*

**메타 앱 만들기**(관리자)

5. `developers.facebook.com/async/registration`에서 메타 개발자로 등록한다(약관, 전화번호와 메일 확인).
6. `developers.facebook.com/apps/creation/`에서 앱을 만든다. Use cases(쓰임새)는 **Other**, 종류는 **Business**. 앱 이름에 Facebook·Instagram 같은 메타 상표는 넣지 않는다. 비즈니스 포트폴리오는 연결하지 않는다("I don't want to connect a business portfolio yet").
7. Instagram → **API setup with Facebook login**, **Facebook Login for Business**를 더한다. → 위 "가장 먼저 볼 것"
8. Facebook Login for Business → **Settings** → **Valid OAuth Redirect URIs**에 써봄의 **돌아올 주소**를 붙여 넣고 저장한다(계정 관리 → 인스타 연결 → 메타 앱 값 → [돌아올 주소 복사]).
9. Facebook Login for Business → **Configurations** → **Create configuration** → 토큰 **User access token** → 자산 **Pages**·**Instagram accounts** → 권한 넷 → 나온 **Configuration ID**(구성 ID).
10. App settings → **Basic**의 **App ID**(앱 ID)와 **App secret**(앱 시크릿).
11. 써봄 계정 관리 → 인스타 연결 → 메타 앱 값에 셋을 넣고 [메타 앱 값 저장].
12. [인스타 연결] → 페이스북 화면에서 만든 페이지와 인스타 계정을 고르고 모두 허락한다. "연결됨 @이름"이 나오면 끝이다.

- 앱을 Live로 바꾸기, App Review(심사), 비즈니스 인증은 하지 않는다. 앱에 역할이 있는 사람만 자기 계정을 연결할 수 있다.
- 두 번째 사람은 1~4를 자기 계정으로 하고, 관리자가 앱의 App roles에서 **Tester**로 초대한 뒤(받아들여야 한다) 12를 한다.
- 메타 화면이 웹훅·Deauthorize·Data deletion 주소를 꼭 넣으라고 하면 멈추고 알린다. 메타가 우리 서버를 부르는 주소라 Cloudflare Access에 막힌다.

## 돌아왔을 때 나오는 말
| 결과(`?instagram=`) | 언제 | 할 일 |
|---|---|---|
| `connected` | 연결됨 | 없음 |
| `denied` | 페이스북 화면에서 취소 | 다시 누른다 |
| `scope` | 권한 넷 가운데 빠진 것이 있음 | 모두 허락. 계속되면 구성의 권한을 본다 |
| `nopage` | 페이지가 없거나 페이스북 화면에서 고르지 않음 | 순서 3 |
| `nolink` | 페이지는 있는데 인스타가 연결되지 않음 | 순서 4 |
| `many` | 인스타가 연결된 페이지가 둘 이상 | 하나만 고른다(앱이 대신 고르지 않는다) |
| `app` | 메타가 앱 ID·앱 시크릿을 안 받음 | 관리자가 다시 넣는다 |
| `expired` | 10분이 지남, 두 번 씀, 다른 사람이 시작한 것 | 다시 누른다 |
| `network`·`failed` | 메타에 닿지 못함, 그 밖의 거절 | 로그 `social connect refused`의 번호를 본다 |

처음 연결이 안 되면 받은 권한을 메타에서 거둔다(다음에 처음부터 다시 고르게). 쓰던 연결이 있으면 거두지 않고 그대로 둔다.

## 연결이 끝나는 날
- 저장하는 페이지 토큰은 문서상 끝나는 날이 없다. 다만 **자료 접근 기한 90일**이 따로 있어 석 달쯤마다 [인스타 다시 연결]이 필요할 수 있다(실제로 붙는지는 모름). 메타가 날짜를 주면 "○월 ○일까지"로 보이고, 7일 전부터 미리 알린다.
- 워커가 하루 한 번 **읽기만** 한다: 토큰이 살아 있는지, 끝나는 날, 계정 이름. 저절로 늘리지는 못한다(사용자가 페이스북 화면을 다시 지나야 한다).
- "풀림"으로 바꾸는 것은 메타가 토큰이 끝났다거나(190·102, `is_valid: false`) 권한이 없다고(10·200~299) 답한 때만이다. 닿지 못함·바쁨·앱 시크릿이 틀림은 풀린 것이 아니라서 그대로 두고 한 시간쯤 뒤 다시 본다.

## 표와 비밀값이 지나가는 길
유튜브와 같은 표에 `platform='instagram'` 줄로 들어간다. 리비전 **0053**은 칸 둘만 더한다: `social_apps.config_id`(구성 ID, 비밀 아님), `social_accounts.token_expires_at`(없으면 null).

- 받음: 앱 시크릿은 관리자 화면에서, 토큰은 메타에서 서버로 바로 온다. code는 브라우저가 돌아오는 주소에 한 번 실린다.
- 저장: `client_secret_enc`(앱 시크릿), `token_enc`(페이지 토큰·페이지 id·페이스북 사용자 id 한 덩어리). `vault.py`로 암호화하고 줄마다 자리 이름을 묶는다. 사용자 토큰과 code는 저장하지 않는다. `verifier_enc`는 비운다(PKCE 대신 `state`와 앱 시크릿).
- 씀: 토큰은 `Authorization` 머리글로 보낸다. 문서가 주소에 넣으라는 둘(code 바꾸기, `debug_token`의 `input_token`)만 주소에 들어가고, httpx 주소 로그는 끄고 `logs.py`가 한 번 더 가린다. 메타 오류는 번호만 남긴다.
- 지움: [연결 끊기]는 메타에 권한 철회를 부르고 줄을 지운다. 메타가 답하지 않아도 우리 것은 지우고, 페이스북 설정에서 직접 지우라고 알린다.

## 되돌리기
코드를 되돌리기 **전에** `alembic downgrade 0052`(순서를 바꾸면 예전 코드가 0053을 몰라 시작할 때 멈춘다). 칸 둘만 없어지고 유튜브 연결과 올린 기록은 그대로다. 인스타 줄은 남지만 예전 코드는 읽지 않는다. 메타 쪽 권한까지 거두려면 되돌리기 전에 [연결 끊기]를 누른다.

## C(통합 로그인)로 바꿀 때 고칠 곳
| 고칠 곳 | 무엇을 |
|---|---|
| `social/meta_login.py` | **이 파일만 갈아 끼운다.** `App`·`Link`·`NotLinked`, `consent_url`·`link`·`look`·`revoke`의 이름과 뜻은 그대로. `secret`에 담는 것도 이 파일만 안다(예전 것은 읽지 못해 "다시 연결"이 된다) |
| `account/InstagramSteps.tsx`, `InstagramConnect.tsx`의 `RESULTS`, 이 문서 | 준비 순서와 말(페이지 대신 비즈니스 포트폴리오, DM 권한) |
| `tests/fake_meta.py` | 바뀐 호출 |

그대로 쓰는 것: `meta.py`(부르기·오류 나누기), `instagram.py`(앱 값·state·저장·하루 확인), API, 표, 다음 배정의 올리기.

## 올리기(②)를 만들 때
- 토큰은 `secret` 덩어리 안에 있으니 `meta_login.py`에 "지금 쓸 토큰"을 돌려주는 함수를 더해 쓴다. 다른 파일에서 풀어 보지 않는다.
- [연결 끊기]는 지금 `shortform_uploads`를 건드리지 않는다(유튜브는 `session_enc`를 지운다). 인스타의 컨테이너 id는 올라갔는지 물을 근거라 남기는 쪽이 설계(#251)다.
- `tests/conftest.py`의 "진짜를 부르지 않는다" 목록에 `META_AUTH_URL`·`META_GRAPH_BASE`를 더한다(#262에서는 그 파일을 고칠 수 없어 시험 안에서만 막았다).

## 확인하지 못한 것
- 실제 메타는 한 번도 부르지 않았다: 새 앱에서 페이스북 로그인이 열리는지, Access 뒤에서 로그인이 돌아오는지, 자료 접근 기한이 실제로 붙는지.
- 앱 시크릿이 틀렸을 때 오는 번호(1·101로 보았다)는 문서에 없다. 다르면 "연결하지 못했어요"로 나온다.
- 앱 열쇠(`앱 ID|앱 시크릿`)를 `Authorization` 머리글로 보내는 것. 문서의 예는 주소에 넣는다. 거절되면 연결할 때 바로 `app`으로 나온다.

## 근거 (2026-12-31 확인, `developers.facebook.com`)
`documentation/facebook-login/guides/advanced/manual-flow`(06-30), `…/facebook-login-for-business`(11-19), `…/guides/access-tokens/get-long-lived`(06-30), `…/auth-vs-data`(06-30), `…/guides/permissions/request-revoke`(03-03), `documentation/instagram-platform/instagram-api-with-facebook-login/get-started`(06-30), `…/create-an-instagram-app`(2025-05-14), `documentation/development/create-an-app`(2025-09-16), `…/register`(2024-09-19), `…/build-and-test/app-roles`(2025-09-08), `docs/graph-api/reference/debug_token`, `docs/graph-api/guides/error-handling`.
