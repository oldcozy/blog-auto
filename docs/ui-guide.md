# 화면 공통 규칙 (2026-11-17)

기능 담당(블로그·카드뉴스·체험단)이 따로 화면을 만들어도 모양이 어긋나지 않도록, **여러 화면에 나오는 모양은 공용 부품·공용 클래스만 쓴다.** 공용에 없는 모양이 필요하면 자기 화면 안에서 새로 만들지 말고 메인에 요청한다(메인이 공용에 더한 뒤 쓴다). 공용 부품·`globals.css`는 메인 담당.

## 공용 부품 (`frontend/components/`)
| 부품 | 쓰는 곳 |
|---|---|
| `SettingsLink` | 목록 머리 오른쪽 설정 버튼(톱니 + 이름). 블로그 설정·카드뉴스 설정 |
| `NewLink` | 목록 머리 오른쪽 '새로 만들기' 주 버튼(+ 아이콘, 초록). 새 글·새 카드뉴스. `short`는 좁은 휴대폰용 짧은 이름. `SettingsLink`와 함께 `.page-head-actions` 안에 [설정] [새로 만들기] 순서로 |
| `ScopeSwitch` + `useScope` | 목록 범위 전체 / 내 것 |
| `WorkerNotice` | AI 워커 꺼짐·대기 안내 |
| `AppBar` | 상단 메뉴 |
| `TrialPager` | 쪽 넘기기(지금은 체험단 파일에 있음. 다른 화면에 필요해지면 메인이 `Pager`로 공용화) |

## 공용 클래스 (`frontend/app/globals.css`)
- 머리: `.page-head`, `.page-head-row`(제목 + 오른쪽 버튼), `.page-head-actions`(오른쪽 버튼 여러 개), `.page-lead`, `.back`
- 버튼: `.btn`, `.btn.primary`, `.btn.small`, `.link-btn`(글자 링크는 본문 안 보조 동작에만)
- 탭: `.tabs` + `.tab`(`aria-selected`, 개수는 `.count`)
- 상자: `.card`, `.card-head`, `.card-sub`, `.fold`(접기), `.notice`(`.warn` `.error`), `.confirm`
- 목록: `.post-list`, `.post-row`, `.badge.<상태>`, `.owner-tag`, `.empty`
- 기타: `.chip(s)`, `.hint`, `.muted`, `.dock`(하단 고정 막대), `.status-strip`

## 기능 CSS 모듈
`Trials.module.css`처럼 기능 안의 배치·간격만 둔다. 버튼·탭·체크박스·배지의 색·크기·모양을 기능 CSS에서 새로 정하지 않는다.

## 메인이 합칠 때 보는 것
화면을 바꾼 작업은 합치기 전에 새 버튼·탭·카드 모양을 따로 만들었는지 보고, 그렇다면 공용으로 옮기거나 담당에게 돌려보낸다.

## 색 (2026-11-17 써봄 디자인)
- 바탕 `--canvas`(따뜻한 종이), 글자 `--text`(먹색), 주 버튼 `--accent` = 써봄 남색 `--brand`. 화면 제목(h1)은 고운바탕(`--font-brand`).
- 기능별 포인트 색은 `body[data-area]`(AppBar가 주소로 정함)가 `--green`·`--green-ink`·`--green-wash`·`--green-text`를 바꾼다: 블로그 `--area-blog`(초록), 카드뉴스 `--area-cards`(장미), 체험단 `--area-trials`(먹). 기능 화면은 선택·체크·강조에 `--green*`만 쓰면 알아서 그 기능 색이 된다. 색 값을 직접 쓰지 않는다.
- 포인트 색 바탕 위 글자는 `#fff`가 아니라 `--green-text`(어두운 화면에서 바뀜).
- 블로그 본문 미리보기·카드뉴스 미리보기처럼 올릴 곳과 같아야 하는 화면은 이 색을 따르지 않는다.
- 되돌리기: `git tag design-before-sseobom`(이 디자인 바로 전).
