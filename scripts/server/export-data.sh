#!/bin/sh
# 지금 PC의 DB와 업로드 사진을 파일로 뺀다(docs/SERVER_SETUP.md 4절).
# 저장소 루트에서 실행: sh scripts/server/export-data.sh [내보낼 폴더]   (비어 있거나 없는 폴더만)
# 뜨는 동안 backend·worker를 멈추고, 끝나거나 실패하면 켜져 있던 것만 다시 켠다. 진행 중인 일이 있으면 그만둔다.
# 내보내기 전에 연결기를 멈춘다(작업 스케줄러 '블로그-auto 체험단 연결기' 사용 안 함).
# 이 스크립트는 파일·볼륨·DB를 지우지 않는다.
set -eu
PROJECT="${PROJECT:-blog-auto}"
OUT="${1:-../blog-auto-backup/server-move-$(date +%Y%m%d-%H%M%S)}"

WAS_RUNNING=""  # 멈추기 전에 켜져 있던 컨테이너 id(backend, worker 순)
STARTED_PG=0
DONE=0

stop_here() {
  echo "" >&2
  echo "멈췄어요: $1" >&2
  echo "다음에 할 일: $2" >&2
  exit 1
}
CHECK_DOCKER="Docker가 켜져 있는지, 저장소 루트에서 실행했는지 확인하고 위의 오류를 본 뒤 다시 실행하세요."

finish() {
  code=$?
  trap - EXIT
  trap '' INT TERM HUP
  # docker start는 그 컨테이너만 켠다(compose start는 꺼져 있던 의존 서비스까지 켤 수 있다)
  for id in $WAS_RUNNING; do
    docker start "$id" >/dev/null || {
      echo "다시 켜지 못한 컨테이너가 있어요. 직접 켜세요: docker start $id" >&2
      code=1
    }
  done
  [ "$STARTED_PG" = 0 ] || docker compose -p "$PROJECT" stop postgres >/dev/null 2>&1 || true
  if [ "$DONE" = 0 ]; then
    echo "내보내기가 끝나지 않았어요. 이 폴더($OUT)는 백업으로 쓰지 마세요. 다음에는 다른 폴더로 하세요." >&2
    [ "$code" -ne 0 ] || code=1
  fi
  exit "$code"
}

if [ -e "$OUT" ]; then
  [ -d "$OUT" ] || stop_here "$OUT 은 폴더가 아니에요." "없는 폴더 이름을 주세요."
  inside="$(ls -A "$OUT")" || stop_here "$OUT 폴더를 읽지 못했어요." "다른 폴더 이름을 주세요."
  [ -z "$inside" ] || stop_here "$OUT 폴더가 비어 있지 않아요(이전 백업을 덮어쓰지 않아요)." "다른 폴더 이름을 주세요."
fi

# 프로젝트 이름이 틀리면 빈 볼륨이 새로 생겨 '빈 백업'이 성공처럼 남는다
volumes="$(docker volume ls -q)" || stop_here "Docker 볼륨 목록을 읽지 못했어요." "$CHECK_DOCKER"
printf '%s\n' "$volumes" | grep -qx "${PROJECT}_uploads" ||
  stop_here "업로드 볼륨(${PROJECT}_uploads)이 없어요." "PROJECT 이름을 확인하세요(docker volume ls)."
running="$(docker compose -p "$PROJECT" ps --status running --status restarting --services)" ||
  stop_here "컨테이너 상태를 읽지 못했어요." "$CHECK_DOCKER"
is_running() { printf '%s\n' "$running" | grep -qx "$1"; }

# 진행 중인 일이 있으면 아무것도 멈추지 않고 그만둔다
for s in backend worker; do
  is_running "$s" || continue
  busy="$(docker compose -p "$PROJECT" exec -T "$s" python -m app.ops busy)" ||
    stop_here "진행 중인 일이 있는지 알 수 없어요." "$CHECK_DOCKER"
  busy="$(printf '%s' "$busy" | tr -d '\r')"
  [ "$busy" = 0 ] || stop_here "진행 중인 일이 있어요(${busy:-알 수 없음}개)." "일이 끝난 뒤 다시 실행하세요."
  break
done

ids=""
services=""
for s in backend worker; do
  is_running "$s" || continue
  id="$(docker compose -p "$PROJECT" ps -q "$s")" || stop_here "$s 컨테이너를 찾지 못했어요." "$CHECK_DOCKER"
  ids="$ids $id"
  services="$services $s"
done

mkdir -p "$OUT"
OUT_ABS="$(cd "$OUT" && { pwd -W 2>/dev/null || pwd; })"  # Git Bash면 D:/… 형식

trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
if [ -n "$services" ]; then
  echo "뜨는 동안 멈춤:$services"
  WAS_RUNNING="$ids"
  # shellcheck disable=SC2086  # 서비스 이름을 낱말로 나눠 넘긴다
  docker compose -p "$PROJECT" stop $services
fi
if ! is_running postgres; then
  STARTED_PG=1
  docker compose -p "$PROJECT" up -d --no-recreate postgres
  i=0
  until docker compose -p "$PROJECT" exec -T postgres sh -c 'pg_isready -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; do
    i=$((i+1)); [ $i -gt 60 ] && stop_here "DB가 뜨지 않아요." "docker compose -p $PROJECT logs postgres 를 보세요."
    sleep 2
  done
fi

# 임시 이름(.part)으로 쓰고 끝까지 읽어 본 뒤에 이름을 바꾼다. SHA256SUMS는 맨 마지막이라, 없으면 반쪽 폴더다.
echo "DB 내보내기 → $OUT/db.dump"
docker compose -p "$PROJECT" exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$OUT/db.dump.part"
docker compose -p "$PROJECT" exec -T postgres sh -c 'pg_restore -f /dev/null' < "$OUT/db.dump.part"

echo "업로드 사진 내보내기 → $OUT/uploads.tgz"
MSYS_NO_PATHCONV=1 docker run --rm -v "${PROJECT}_uploads:/data:ro" -v "$OUT_ABS:/backup" alpine \
  tar czf /backup/uploads.tgz.part -C /data .
tar tzf - < "$OUT/uploads.tgz.part" >/dev/null

docker compose -p "$PROJECT" exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "select version_num from alembic_version"' > "$OUT/alembic_version.txt"
mv "$OUT/db.dump.part" "$OUT/db.dump"
mv "$OUT/uploads.tgz.part" "$OUT/uploads.tgz"
(cd "$OUT" && sha256sum db.dump uploads.tgz > SHA256SUMS.part && mv SHA256SUMS.part SHA256SUMS && ls -la)
DONE=1
echo "끝. 이 폴더를 USB 등으로 옮긴다(.env는 따로, 클라우드·메신저로 보내지 않는다)."
