#!/bin/sh
# 집 PC → 서버 노트북 데이터 옮기기 1단계: 지금 PC의 DB와 업로드 사진을 파일로 뺀다(docs/SERVER_SETUP.md 4절).
# 저장소 루트에서 실행: sh scripts/server/export-data.sh [내보낼 폴더]
# 내보내기 전에 연결기를 멈추고(작업 스케줄러 '블로그-auto 체험단 연결기' 사용 안 함) 진행 중인 Aside 작업이 없을 때 한다.
set -eu
PROJECT="${PROJECT:-blog-auto}"
OUT="${1:-../blog-auto-backup/server-move-$(date +%Y%m%d-%H%M)}"
mkdir -p "$OUT"
OUT_ABS="$(cd "$OUT" && { pwd -W 2>/dev/null || pwd; })"  # Git Bash면 D:/… 형식

echo "DB 내보내기 → $OUT/db.dump"
docker compose -p "$PROJECT" exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$OUT/db.dump"

echo "업로드 사진 내보내기 → $OUT/uploads.tgz"
MSYS_NO_PATHCONV=1 docker run --rm -v "${PROJECT}_uploads:/data:ro" -v "$OUT_ABS:/backup" alpine \
  tar czf /backup/uploads.tgz -C /data .

docker compose -p "$PROJECT" exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "select version_num from alembic_version"' > "$OUT/alembic_version.txt"
(cd "$OUT" && sha256sum db.dump uploads.tgz > SHA256SUMS && ls -la)
echo "끝. 이 폴더를 USB 등으로 노트북에 옮긴다(.env는 따로, 클라우드·메신저로 보내지 않는다)."
