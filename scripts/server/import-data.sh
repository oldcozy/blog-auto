#!/bin/sh
# 집 PC → 서버 노트북 데이터 옮기기 2단계: 내보낸 폴더를 새 서버에 넣는다(docs/SERVER_SETUP.md 4절).
# 저장소 루트에서, 백엔드를 한 번도 띄우지 않은 새 서버에서 실행: sh scripts/server/import-data.sh <내보낸 폴더>
# 이미 데이터가 있는 DB를 덮어쓰므로 새 서버에서만 쓴다.
set -eu
PROJECT="${PROJECT:-blog-auto}"
IN="${1:?내보낸 폴더 경로를 주세요}"
IN_ABS="$(cd "$IN" && { pwd -W 2>/dev/null || pwd; })"  # Git Bash면 D:/… 형식
(cd "$IN" && sha256sum -c SHA256SUMS)

echo "백엔드·워커를 멈추고 DB만 띄운다"
docker compose -p "$PROJECT" stop backend worker frontend 2>/dev/null || true
docker compose -p "$PROJECT" up -d postgres
i=0
until docker compose -p "$PROJECT" exec -T postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; do
  i=$((i+1)); [ $i -gt 60 ] && { echo "DB가 뜨지 않아요"; exit 1; }; sleep 2
done

echo "DB 넣기"
docker compose -p "$PROJECT" exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --no-privileges' < "$IN/db.dump"

echo "업로드 사진 넣기"
docker compose -p "$PROJECT" create backend >/dev/null 2>&1 || true  # 볼륨이 없으면 만들어 두기
MSYS_NO_PATHCONV=1 docker run --rm -v "${PROJECT}_uploads:/data" -v "$IN_ABS:/backup:ro" alpine \
  sh -c 'tar xzf /backup/uploads.tgz -C /data'

echo "확인: 계정과 체험단 수"
docker compose -p "$PROJECT" exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select version_num from alembic_version" -c "select id, username, aside_profile from users order by id" -c "select owner_id, status, count(*) from trials group by 1,2 order by 1,2"'
echo "끝. 이제 docker compose up -d --build. 계정마다 Aside 프로필을 새 노트북 것으로 바꿔야 한다(SERVER_SETUP.md 6절)."
