# 인스타 릴스에 올리기: 계정 연결(#262)과 공개로 올리기(#266)

계정을 연결하고, 최종 승인한 숏폼을 사용자가 마지막 확인에서 누르면 릴스로 **공개로** 올린다. 설계와 근거는 이슈 #251, 유튜브 쪽은 `shortform-upload.md`. **실제 메타로는 아직 한 번도 해 보지 않았다**(가짜 메타로만 시험).
코드: `backend/app/social/`의 `instagram.py`·`meta_login.py`·`meta.py`(연결), `reels.py`·`ig_runner.py`·`uploads.py`(올리기), 화면 `frontend/app/account/InstagramConnect.tsx`·`InstagramSteps.tsx`, `frontend/app/shortform/[id]/InstagramUpload.tsx`, 시험 `backend/tests/test_social_instagram.py`·`test_social_instagram_upload.py`·`test_social_migration.py`(가짜 메타 `tests/fake_meta.py`).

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
2. 인스타 계정이 프로페셔널 계정(크리에이터나 비즈니스)인지 본다. 아니면 인스타 앱 설정에서 프로페셔널 계정으로 바꾼다.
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
코드를 되돌리기 **전에** `alembic downgrade 0052`(순서를 바꾸면 예전 코드가 0053을 몰라 시작할 때 멈춘다). 칸 둘만 없어지고 유튜브 연결과 올린 기록은 그대로다. 인스타 줄은 남지만 예전 코드는 읽지 않는다.

올리기(#266)만 되돌릴 때는 리비전이 없어 코드만 되돌리면 된다. 올리던 편은 그 자리에 멈추고 저절로 공개되지 않는다(게시를 부르기 전이면 올라간 것이 없고, 부른 뒤면 인스타 앱에서 본다). 메타 쪽 권한까지 거두려면 되돌리기 전에 [연결 끊기]를 누른다.

## C(통합 로그인)로 바꿀 때 고칠 곳
| 고칠 곳 | 무엇을 |
|---|---|
| `social/meta_login.py` | **이 파일만 갈아 끼운다.** `App`·`Link`·`NotLinked`, `consent_url`·`link`·`look`·`revoke`·`posting_token`의 이름과 뜻은 그대로. `secret`에 담는 것도 이 파일만 안다(예전 것은 읽지 못해 "다시 연결"이 된다) |
| `account/InstagramSteps.tsx`, `InstagramConnect.tsx`의 `RESULTS`, 이 문서 | 준비 순서와 말(페이지 대신 비즈니스 포트폴리오, DM 권한) |
| `tests/fake_meta.py` | 바뀐 호출 |

그대로 쓰는 것: `meta.py`(부르기·오류 나누기), `instagram.py`(앱 값·state·저장·하루 확인), API, 표, 올리기(`reels.py`·`ig_runner.py`).

## 올리는 순서 (#266)
숏폼 → [올리기] 탭 → "인스타 릴스" 칸. 유튜브 칸과 차례와 말이 같다(같은 부품 `UploadCard.tsx`, 다른 것만 `InstagramUpload.tsx`).

1. 설명과 해시태그를 고친다. 저절로 저장된다. 제목 칸은 없다(인스타에 없음). 'AI로 만든 영상이라고 표시'는 기본 켬.
2. [올리기 전에 확인] → 계정·영상·글을 보고 [인스타에 공개로 올리기]. **누르면 공개된다.** 그 전에는 인스타에 아무것도 보내지 않는다.
3. 올리는 중 → 살펴보는 중(인스타가 영상을 처리, 보통 몇 분) → 올라감. 화면을 닫아도 된다.
4. "올라갔는지 끝내 확인하지 못했어요"가 나오면 인스타 앱에서 내 릴스를 본다. 정말 없을 때만 영상을 내려받아 직접 올린다.

한도: 설명 2,200자(해시태그까지, UTF-16 단위), 해시태그 30개, @ 20개. 넘으면 막는다. 5개 넘는 해시태그와 빈 설명은 알려만 준다. 한 편은 한 번만 올리고, 올라간 편의 글은 앱에서 바꾸지 않는다.

## 첫 편을 올린 뒤에 볼 것
화면에도 한 번 나온다(그 계정에 앱으로 처음 올린 편).

1. **남에게도 보이는지**: 로그아웃한 브라우저로 릴스 주소를 연다. 심사받지 않은 앱이 올린 것이 남에게 보이는지는 문서로 확인하지 못했다. 안 보이면 더 올리지 말고 알린다.
2. **프로필 격자에도 보이는지**: `share_to_feed`를 보내지 않는다(바로 보내기 문서는 "그 밖의 값은 지원하지 않는다"고 하고 다른 문서에는 있다). 그래서 화면도 어디에 보이는지 말하지 않는다.
3. **AI 표시가 붙었는지**: 답에서 읽히면 화면이 말해 준다. "읽지 못했어요"면 인스타 앱에서 본다.

되돌리는 법: 올린 릴스는 **인스타 앱에서** 지우거나 보관한다(앱에는 지우기가 없다). 지워도 써봄은 올린 편으로 기억해 다시 올리지 않는다. 다시 올리려면 내려받아 직접 올린다.

## 상태와 두 번 올리지 않는 방법 (`ig_runner.py`)
`draft` → `queued` → `uploading`(컨테이너 만들기, 파일 보내기) → `processing` → 게시 → `done`. 옆길 `checking`·`failed`·`unknown`은 유튜브와 뜻이 같다.

1. 공개되는 호출은 `media_publish` 하나이고, 부르는 곳은 `_publish` 한 군데다. `processing`이고 `final_sent`가 거짓인 줄을 한 번에 바꾼 쪽만 부른다. 거절되거나 답이 없어도 다시 부르지 않는다.
2. `final_sent`를 저장한 **뒤에** 부른다. 그 전의 끊김·재시작은 올라간 것이 없으므로 새 컨테이너로 처음부터 한다(세 번까지, 누른 뒤 2시간 안).
3. 게시 직전에 다시 본다: 최종 승인, 같은 영상, 같은 계정, 누른 뒤 2시간 안.
4. 게시의 답을 잃으면 `checking`: 컨테이너가 `PUBLISHED`면 `done`, `ERROR`·`EXPIRED`면 `failed`, 10분이 지나도 `FINISHED`·`IN_PROGRESS`면 `failed`, 2시간 물어도 답이 없거나 연결이 풀리면 `unknown`.
5. 게시를 부른 적이 있는 편을 다시 누르면 **지난 컨테이너부터 묻는다**. `PUBLISHED`면 그것으로 `done`(고친 글은 안 들어갔다고 알림), `EXPIRED`·`ERROR`면 새로 시작. 답이 없거나 아직 남아 있으면 새로 만들지 않고 `failed`(컨테이너는 24시간 뒤 사라진다. 그래서 "하루가 지난 뒤부터"). 그때 쓰던 계정이 아니면 물을 수 없어 막는다.
6. `unknown`에서 온 [다시 확인하기]는 읽기만 하고 `done`이나 `unknown`으로만 끝난다(`uploads.LOOK_ONLY`, 유튜브와 같다).

- 기다릴 때는 서 있지 않고 `next_check_at`을 적고 나간다. 줄(`runner.tick`)은 유튜브와 인스타를 번갈아 보므로 한쪽이 기다리거나 실패해도 다른 쪽이 간다. 다만 스레드는 하나라 파일을 보내는 동안(한 번)은 차례를 기다린다.
- 칸은 유튜브와 같은 `shortform_uploads`다. `session_enc`에 컨테이너 번호(암호화, 올라갈 때까지 남김. [연결 끊기]도 지우지 않는다), `visibility`에 `public`·`public_ai`(AI 표시 확인)·`no_caption`·`no_ai_label`·`no_both`·`missing`·`earlier`.
- 토큰은 `meta_login.posting_token`이 준다. 올리기 쪽은 그것이 무슨 토큰인지 모른다. 영상을 받는 주소(`rupload.facebook.com`)는 `META_GRAPH_BASE`에서 만들고, 메타가 답에 주는 주소는 쓰지 않는다.
- 로그: `upload_*`(`service: instagram`), `upload_ai_label`의 `state`는 `on`·`off`·`none`. 메타 오류는 번호만 남는다.

## 확인하지 못한 것
- 실제 메타는 한 번도 부르지 않았다: 새 앱에서 페이스북 로그인이 열리는지, Access 뒤에서 로그인이 돌아오는지, 자료 접근 기한이 실제로 붙는지.
- 올리기에서 문서로 확인하지 못한 것: 심사 없는 앱이 올린 릴스가 남에게도 보이는지, 게시가 거절된 뒤 컨테이너 상태가 무엇으로 바뀌는지, `is_ai_generated`를 읽을 수 있는지.
- 문서끼리 어긋나는 것: 하루 한도가 100편(content-publishing)과 50편(media_publish)으로 다르다. 앱은 세지 않고 메타의 거절(2207042)을 보여 준다.
- 앱 시크릿이 틀렸을 때 오는 번호(1·101로 보았다)는 문서에 없다. 다르면 "연결하지 못했어요"로 나온다.
- 앱 열쇠(`앱 ID|앱 시크릿`)를 `Authorization` 머리글로 보내는 것. 문서의 예는 주소에 넣는다. 거절되면 연결할 때 바로 `app`으로 나온다.

## 근거 (2026-12-31 확인, `developers.facebook.com`)
`documentation/facebook-login/guides/advanced/manual-flow`(06-30), `…/facebook-login-for-business`(11-19), `…/guides/access-tokens/get-long-lived`(06-30), `…/auth-vs-data`(06-30), `…/guides/permissions/request-revoke`(03-03), `documentation/instagram-platform/instagram-api-with-facebook-login/get-started`(06-30), `…/create-an-instagram-app`(2025-05-14), `documentation/development/create-an-app`(2025-09-16), `…/register`(2024-09-19), `…/build-and-test/app-roles`(2025-09-08), `docs/graph-api/reference/debug_token`, `docs/graph-api/guides/error-handling`.
올리기: `documentation/instagram-platform/content-publishing`(10-20), `…/content-publishing/resumable-uploads`(03-15), `…/instagram-graph-api/reference/ig-user/media`(09-28)·`ig-user/media_publish`(09-28)·`ig-container`(2024-07-23)·`error-codes`(06-02), `…/reference/instagram-media`(12-11).
