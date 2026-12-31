"""손 백업·되살리기 스크립트(scripts/server/export-data.sh·import-data.sh)가 자료를 덮어쓰지 않는지(#234).

진짜 Docker 대신 PATH 맨 앞의 가짜 `docker`가 불린 차례를 적고, 환경변수로 정한 대로 답한다.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "scripts"
# 컨테이너에서 돌리면 저장소의 scripts가 /scripts에 붙는다
SCRIPTS = (ROOT if ROOT.exists() else Path("/scripts")) / "server"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not SCRIPTS.exists() or not shutil.which("sha256sum"),
    reason="sh와 sha256sum이 있는 곳에서만",
)

FAKE_DOCKER = r"""#!/bin/sh
printf '%s\n' "$*" >> "$LOG"
case "$*" in
  "volume ls -q") [ "$FAIL" != volumes ] || exit 1; echo "$VOLUMES" ;;
  *"alpine ls -A /data") [ "$FAIL" != ls ] || exit 1; printf '%s' "$FILES" ;;
  *"ps --status"*) [ "$FAIL" != ps ] || exit 1; printf '%s\n' $RUNNING ;;
  *" ps -q "*) for s in "$@"; do :; done; echo "id-$s" ;;
  *"app.ops busy") [ "$FAIL" != busy ] || exit 1; echo "$BUSY" ;;
  *"from pg_tables"*) [ "$FAIL" != psql ] || exit 1; echo "$TABLES" ;;
  *"pg_restore -f"*) cat >/dev/null; [ "$FAIL" != check ] || exit 1 ;;
  *"pg_restore -U"*) cat >/dev/null; [ "$FAIL" != restore ] || exit 1 ;;
  *pg_dump*) echo half; [ "$FAIL" != dump ] || exit 1 ;;
  *"tar czf"*)
    [ "$FAIL" != tar ] || exit 1
    if [ "$FAIL" = term ]; then kill -TERM $PPID; exit 0; fi
    for a in "$@"; do case "$a" in *:/backup) out="${a%:/backup}" ;; esac; done
    tar czf "$out/uploads.tgz.part" -C "$EMPTY" . ;;
  *"tar xzf"*) [ "$FAIL" != untar ] || exit 1 ;;
  *version_num*) echo 0051 ;;
esac
exit 0
"""


@pytest.fixture
def run(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    (tmp_path / "empty").mkdir()
    log = tmp_path / "docker.log"

    def _run(script, target, **env):
        log.write_text("")
        base = {"VOLUMES": "blog-auto_uploads", "FILES": "", "TABLES": "0", "BUSY": "0",
                "RUNNING": "postgres backend worker", "FAIL": ""}
        result = subprocess.run(
            ["sh", str(SCRIPTS / script), str(target)], capture_output=True, text=True, timeout=60, cwd=tmp_path,
            env={"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "LOG": str(log),
                 "EMPTY": str(tmp_path / "empty"), **base, **env},
        )
        return result, log.read_text().splitlines()

    return _run


@pytest.fixture
def backup(tmp_path):
    folder = tmp_path / "backup"
    folder.mkdir()
    (folder / "db.dump").write_text("db")
    (folder / "uploads.tgz").write_text("files")
    sums = subprocess.run(["sha256sum", "db.dump", "uploads.tgz"], cwd=folder, capture_output=True, text=True,
                          check=True).stdout
    (folder / "SHA256SUMS").write_text(sums)
    return folder


def _index(calls, part):
    found = [i for i, call in enumerate(calls) if part in call]
    assert found, f"{part!r} 호출이 없음: {calls}"
    return found[0]


def _wrote(calls):
    """대상의 자료를 바꾸는 호출."""
    return [c for c in calls if re.search(r"pg_restore|tar xzf| stop backend| create backend", c)]


@pytest.mark.parametrize("env", [
    {"FILES": "a.jpg"}, {"TABLES": "39"}, {"TABLES": ""},
    {"FAIL": "volumes"}, {"FAIL": "ls"}, {"FAIL": "ps"}, {"FAIL": "psql"},
])
def test_import_changes_nothing_unless_target_is_known_empty(run, backup, env):
    result, calls = run("import-data.sh", backup, **env)
    assert result.returncode != 0
    assert "아무것도 바꾸지 않았어요" in result.stderr and "다음에 할 일" in result.stderr
    assert not _wrote(calls)


def test_import_stops_postgres_only_if_it_started_it(run, backup):
    _, calls = run("import-data.sh", backup, TABLES="1", RUNNING="backend")
    assert calls[-1].endswith("stop postgres")
    _, calls = run("import-data.sh", backup, TABLES="1")
    assert not [c for c in calls if " stop " in c]


def test_import_into_empty_target_restores_in_one_transaction(run, backup):
    result, calls = run("import-data.sh", backup, VOLUMES="")
    assert result.returncode == 0, result.stderr
    assert _index(calls, "from pg_tables") < _index(calls, "stop backend") < _index(calls, "pg_restore -U")
    assert _index(calls, "pg_restore -U") < _index(calls, "tar xzf")
    restore = calls[_index(calls, "pg_restore -U")]
    assert " -1 " in restore and "--exit-on-error" in restore and "--clean" not in restore


def test_import_does_not_add_files_when_db_restore_fails(run, backup):
    result, calls = run("import-data.sh", backup, FAIL="restore")
    assert result.returncode != 0
    assert not [c for c in calls if "tar xzf" in c]


def test_import_says_partial_when_files_fail(run, backup):
    result, _ = run("import-data.sh", backup, FAIL="untar")
    assert result.returncode != 0 and "일부만" in result.stderr


def test_export_refuses_non_empty_folder_without_touching_it(run, backup):
    before = {p.name: p.read_bytes() for p in backup.iterdir()}
    result, calls = run("export-data.sh", backup, FAIL="dump")
    assert result.returncode != 0 and "비어 있지 않아요" in result.stderr
    assert not calls
    assert {p.name: p.read_bytes() for p in backup.iterdir()} == before


@pytest.mark.parametrize("env", [{"BUSY": "2"}, {"FAIL": "busy"}, {"FAIL": "ps"}, {"VOLUMES": "other"}])
def test_export_stops_nothing_when_it_cannot_start(run, tmp_path, env):
    result, calls = run("export-data.sh", tmp_path / "out", **env)
    assert result.returncode != 0 and "다음에 할 일" in result.stderr
    assert not [c for c in calls if re.search(r" stop |^start |pg_dump", c)]


def test_export_order_and_result(run, tmp_path):
    out = tmp_path / "out"
    result, calls = run("export-data.sh", out)
    assert result.returncode == 0, result.stderr
    steps = ["app.ops busy", "stop backend worker", "pg_dump", "pg_restore -f", "tar czf", "start id-backend",
             "start id-worker"]
    assert [_index(calls, s) for s in steps] == sorted(_index(calls, s) for s in steps)
    assert sorted(p.name for p in out.iterdir()) == ["SHA256SUMS", "alembic_version.txt", "db.dump", "uploads.tgz"]


@pytest.mark.parametrize("fail", ["dump", "check", "tar", "term"])
def test_export_restarts_and_leaves_no_finished_backup_on_failure(run, tmp_path, fail):
    out = tmp_path / "out"
    result, calls = run("export-data.sh", out, FAIL=fail)
    assert result.returncode != 0 and "백업으로 쓰지 마세요" in result.stderr
    assert "start id-backend" in calls and "start id-worker" in calls
    assert not {"SHA256SUMS", "db.dump", "uploads.tgz"} & {p.name for p in out.iterdir()}


def test_export_restarts_only_what_was_running(run, tmp_path):
    result, calls = run("export-data.sh", tmp_path / "out", RUNNING="backend")
    assert result.returncode == 0, result.stderr
    assert [c for c in calls if c.startswith("start ")] == ["start id-backend"]
    assert _index(calls, "stop postgres") > _index(calls, "pg_dump")  # 꺼져 있던 DB는 다시 끈다


@pytest.mark.parametrize("script", ["export-data.sh", "import-data.sh"])
def test_scripts_never_delete(script):
    code = "\n".join(line for line in (SCRIPTS / script).read_text(encoding="utf-8").splitlines()
                     if not line.lstrip().startswith("#"))
    assert not re.search(r"(?<![-\w])rm\s|volume (rm|prune)|\bdown\b|--clean|dropdb|(?i:\bdrop )", code)
