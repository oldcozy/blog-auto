#!/bin/sh
# 내보낸 폴더(export-data.sh)를 비어 있는 새 곳에 넣는다(docs/SERVER_SETUP.md 4절).
# 저장소 루트에서 실행: sh scripts/server/import-data.sh <내보낸 폴더>
# 대상 DB에 표가 하나라도 있거나 업로드 볼륨에 파일이 있으면 아무것도 바꾸지 않고 멈춘다.
# 덮어쓰기 옵션은 없다(서버 노트북 규칙). 이 스크립트는 파일·볼륨·DB를 지우지 않는다.
set -eu
PROJECT="${PROJECT:-blog-auto}"
IN="${1:?내보낸 폴더 경로를 주세요}"
IN_ABS="$(cd "$IN" && { pwd -W 2>/dev/null || pwd; })"  # Git Bash면 D:/… 형식

STARTED_PG=0   # 이 스크립트가 postgres를 켰는지(멈출 때 다시 끈다)
WRITING=0      # 넣기를 시작했는지(중간에 멈추면 안내)

finish() {
  code=$?
  trap - EXIT
  trap '' INT TERM HUP
  if [ "$code" -ne 0 ] && [ "$WRITING" = 1 ]; then
    echo "" >&2
    echo "넣는 중에 멈췄어요. 새 곳($PROJECT)에 일부만 들어갔을 수 있으니 여기서는 앱을 띄우지 마세요." >&2
    echo "아무것도 지우지 않았어요. 까닭을 고친 뒤 다른 새 이름으로 다시 하세요: PROJECT=${PROJECT}-2 sh scripts/server/import-data.sh \"$IN\"" >&2
  elif [ "$STARTED_PG" = 1 ] && [ "$code" -ne 0 ]; then
    docker compose -p "$PROJECT" stop postgres >/dev/null 2>&1 || true
  fi
  exit "$code"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

stop_here() {
  echo "" >&2
  echo "멈췄어요(아무것도 바꾸지 않았어요): $1" >&2
  echo "다음에 할 일: $2" >&2
  exit 1
}
NEW_PLACE="지금 자료는 그대로 두고 새 곳에 넣으세요: PROJECT=blog-auto-restore sh scripts/server/import-data.sh \"$IN\" (docs/SERVER_SETUP.md 4절)"
CHECK_DOCKER="Docker가 켜져 있는지, 저장소 루트에 .env가 있는지 확인하고 위의 오류를 본 뒤 다시 실행하세요."

(cd "$IN" && sha256sum -c SHA256SUMS) ||
  stop_here "내보낸 파일이 없거나 깨졌어요." "export-data.sh가 '끝'까지 간 폴더를 다시 가져오세요."

echo "대상이 비어 있는지 확인: $PROJECT"
# 업로드 볼륨(읽기만). 없으면 비어 있는 것이다.
volumes="$(docker volume ls -q)" || stop_here "Docker 볼륨 목록을 읽지 못했어요." "$CHECK_DOCKER"
if printf '%s\n' "$volumes" | grep -qx "${PROJECT}_uploads"; then
  files="$(MSYS_NO_PATHCONV=1 docker run --rm -v "${PROJECT}_uploads:/data:ro" alpine ls -A /data)" ||
    stop_here "업로드 볼륨(${PROJECT}_uploads)을 읽지 못했어요." "$CHECK_DOCKER"
  [ -z "$files" ] || stop_here "업로드 볼륨(${PROJECT}_uploads)에 이미 파일이 있어요. 쓰고 있는 곳 같아요." "$NEW_PLACE"
fi

# DB. 보려면 postgres는 떠 있어야 한다.
running="$(docker compose -p "$PROJECT" ps --status running --services)" ||
  stop_here "컨테이너 상태를 읽지 못했어요." "$CHECK_DOCKER"
printf '%s\n' "$running" | grep -qx postgres || STARTED_PG=1
docker compose -p "$PROJECT" up -d --no-recreate postgres ||
  stop_here "DB를 띄우지 못했어요." "$CHECK_DOCKER"
i=0
# -h 127.0.0.1: 처음 만들 때 잠깐 뜨는 준비용 DB(소켓만 연다)를 다 뜬 것으로 보지 않게
until docker compose -p "$PROJECT" exec -T postgres sh -c 'pg_isready -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; do
  i=$((i+1)); [ $i -gt 60 ] && stop_here "DB가 뜨지 않아요." "docker compose -p $PROJECT logs postgres 를 보세요."
  sleep 2
done
tables="$(docker compose -p "$PROJECT" exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "select count(*) from pg_tables where schemaname not in ('\''pg_catalog'\'', '\''information_schema'\'')"')" ||
  stop_here "DB를 읽지 못했어요." "$CHECK_DOCKER"
tables="$(printf '%s' "$tables" | tr -d '\r')"
[ "$tables" = 0 ] || stop_here "대상 DB에 이미 표가 있어요(${tables:-알 수 없음}개). 쓰고 있는 곳 같아요." "$NEW_PLACE"

echo "백엔드·워커를 멈춘다"
docker compose -p "$PROJECT" stop backend worker frontend

echo "DB 넣기(한 번에 다 되거나 하나도 안 들어간다)"
docker compose -p "$PROJECT" exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" -1 --exit-on-error --no-owner --no-privileges' < "$IN/db.dump" ||
  stop_here "DB를 넣지 못했어요. DB는 빈 채로예요." "위의 오류를 고친 뒤 다시 실행하세요."

echo "업로드 사진 넣기"
WRITING=1
docker compose -p "$PROJECT" create backend >/dev/null 2>&1 || true  # 볼륨이 없으면 만들어 두기
MSYS_NO_PATHCONV=1 docker run --rm -v "${PROJECT}_uploads:/data" -v "$IN_ABS:/backup:ro" alpine \
  tar xzf /backup/uploads.tgz -C /data

echo "확인: 계정과 체험단 수"
docker compose -p "$PROJECT" exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select version_num from alembic_version" -c "select id, username, aside_profile from users order by id" -c "select owner_id, status, count(*) from trials group by 1,2 order by 1,2"' ||
  echo "확인 조회는 건너뛰었어요(옛 덤프에는 없는 표·칸일 수 있어요). 자료는 다 들어갔어요."
WRITING=0
if [ "$PROJECT" = blog-auto ]; then
  echo "끝. 이제 docker compose up -d --build. 계정마다 Aside 프로필을 새 노트북 것으로 바꿔야 한다(SERVER_SETUP.md 6절)."
else
  # 쓰는 곳 옆에 되살린 것: 옛 대기 작업(글·체험단 신청)이 실제로 돌 수 있어 앱을 바로 띄우라고 하지 않는다
  echo "끝. 새 곳($PROJECT)에 넣었어요. 앱은 바로 띄우지 마세요(SERVER_SETUP.md 4절 '옛 덤프를 되살릴 때')."
  docker compose -p "$PROJECT" stop postgres
fi
