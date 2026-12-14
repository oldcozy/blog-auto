"""init_db(alembic upgrade head): 새 DB, Alembic 도입 전 create_all로 만든 DB, 동시 실행."""

import pytest
import threading
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from app.db import ALEMBIC_INI, init_db


def _head() -> str:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_current_head()


def _version(engine) -> str:
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def _photo_columns(engine) -> set[str]:
    return {column["name"] for column in inspect(engine).get_columns("photos")}


def _make_pre_alembic_db(engine) -> None:
    """Alembic 도입 전 코드(create_all)로 만든 것과 같은 DB: 초기 스키마 테이블만 있고 alembic_version은 없다."""
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0001")
        conn.execute(text("DROP TABLE alembic_version"))
        conn.execute(
            text(
                "INSERT INTO posts (id, status, place, impression, highlights, direction, title, body, tags, error,"
                " created_at, updated_at) VALUES (1, 'draft', '', '', '', '', '옛 글', '', '[]', '',"
                " '2026-11-01 00:00:00', '2026-11-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO photos (post_id, position, filename, original_name, width, height, caption)"
                " VALUES (1, 1, '1/1.jpg', 'a.jpg', 10, 10, '옛 설명')"
            )
        )


def test_init_db_creates_fresh_db_at_head(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'sub' / 'fresh.db'}")
    init_db(engine)
    assert _version(engine) == _head()
    assert {"posts", "photos", "style_samples"} <= set(inspect(engine).get_table_names())
    assert "note" in _photo_columns(engine)

    init_db(engine)  # 두 번 불러도 아무 일 없다
    assert _version(engine) == _head()


def test_init_db_stamps_existing_create_all_db(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    _make_pre_alembic_db(engine)
    assert "alembic_version" not in inspect(engine).get_table_names()
    assert "note" not in _photo_columns(engine)

    init_db(engine)

    assert _version(engine) == _head()
    assert "note" in _photo_columns(engine)
    with engine.connect() as conn:
        row = conn.execute(text("SELECT caption, note FROM photos")).one()
    assert tuple(row) == ("옛 설명", "")  # 기존 행은 그대로 두고 빈 메모로 채운다


def test_init_db_is_safe_when_backend_and_worker_start_together(tmp_path: Path):
    db_file = tmp_path / "race.db"
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def start():
        # 백엔드와 워커는 각자 엔진을 만든다
        engine = create_engine(f"sqlite:///{db_file}")
        try:
            barrier.wait()
            init_db(engine)
        except BaseException as exc:  # noqa: BLE001  테스트에서 모아서 확인한다
            errors.append(exc)
        finally:
            engine.dispose()

    threads = [threading.Thread(target=start) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    engine = create_engine(f"sqlite:///{db_file}")
    assert _version(engine) == _head()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM alembic_version")).scalar_one() == 1


def test_migrations_match_models(tmp_path: Path):
    """마이그레이션으로 만든 스키마와 models.py가 어긋나지 않는다(리비전을 빠뜨리면 실패)."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.db import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'diff.db'}")
    init_db(engine)
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []


def test_reference_title_migration_upgrades_and_downgrades(tmp_path: Path):
    """0007: posts.reference_title 추가(기존 행은 빈 문자열)와 되돌리기."""
    engine = create_engine(f"sqlite:///{tmp_path / 'ref.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True

    def _post_columns() -> set[str]:
        return {column["name"] for column in inspect(engine).get_columns("posts")}

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0006")
        conn.execute(
            text(
                "INSERT INTO posts (id, status, place, impression, highlights, direction, title, body, tags, error,"
                " created_at, updated_at) VALUES (1, 'draft', '', '', '', '', '옛 글', '', '[]', '',"
                " '2026-11-01 00:00:00', '2026-11-01 00:00:00')"
            )
        )
    assert "reference_title" not in _post_columns()

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0007")
    assert "reference_title" in _post_columns()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT reference_title FROM posts WHERE id = 1")).scalar_one() == ""

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0006")
    assert "reference_title" not in _post_columns()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title FROM posts WHERE id = 1")).scalar_one() == "옛 글"


def test_worker_state_migration_upgrades_and_downgrades(tmp_path: Path):
    """0008: worker_state 테이블 추가와 되돌리기."""
    engine = create_engine(f"sqlite:///{tmp_path / 'worker.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0007")
    assert "worker_state" not in inspect(engine).get_table_names()

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0008")
    columns = {column["name"] for column in inspect(engine).get_columns("worker_state")}
    assert columns == {"id", "last_seen_at", "state", "message", "post_id"}
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO worker_state (id, last_seen_at) VALUES (1, '2026-11-13 00:00:00')"))
        row = conn.execute(text("SELECT state, message, post_id FROM worker_state")).one()
    assert tuple(row) == ("idle", "", None)

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0007")
    assert "worker_state" not in inspect(engine).get_table_names()


def test_post_versions_migration_upgrades_and_downgrades(tmp_path: Path):
    """0009: post_versions 테이블(posts 외래 키, post_id 인덱스) 추가와 되돌리기. 기존 글은 그대로."""
    engine = create_engine(f"sqlite:///{tmp_path / 'versions.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0008")
        conn.execute(
            text(
                "INSERT INTO posts (id, status, place, impression, highlights, direction, title, body, tags, error,"
                " created_at, updated_at) VALUES (1, 'draft', '', '', '', '', '옛 글', '본문', '[]', '',"
                " '2026-11-01 00:00:00', '2026-11-01 00:00:00')"
            )
        )
    assert "post_versions" not in inspect(engine).get_table_names()

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0009")
    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("post_versions")}
    assert columns == {"id", "post_id", "title", "body", "tags", "reason", "created_at"}
    assert [fk["referred_table"] for fk in inspector.get_foreign_keys("post_versions")] == ["posts"]
    assert inspector.get_foreign_keys("post_versions")[0]["options"].get("ondelete") == "CASCADE"
    assert {ix["name"] for ix in inspector.get_indexes("post_versions")} == {"ix_post_versions_post_id"}
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO post_versions (post_id, title, body, tags, reason, created_at)"
                " VALUES (1, '옛 글', '본문', '[]', '직접 수정 전', '2026-11-13 00:00:00')"
            )
        )

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0008")
    assert "post_versions" not in inspect(engine).get_table_names()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title FROM posts WHERE id = 1")).scalar_one() == "옛 글"


def test_collections_migration_upgrades_and_downgrades(tmp_path: Path):
    """0010: collections, collection_items 테이블(외래 키 CASCADE, 인덱스) 추가와 되돌리기. 기존 글은 그대로."""
    engine = create_engine(f"sqlite:///{tmp_path / 'collections.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0009")
        conn.execute(
            text(
                "INSERT INTO posts (id, status, place, impression, highlights, direction, title, body, tags, error,"
                " created_at, updated_at) VALUES (1, 'draft', '', '', '', '', '옛 글', '본문', '[]', '',"
                " '2026-11-01 00:00:00', '2026-11-01 00:00:00')"
            )
        )
    assert "collections" not in inspect(engine).get_table_names()

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0010")
    inspector = inspect(engine)
    assert {column["name"] for column in inspector.get_columns("collections")} == {
        "id", "title", "status", "error", "cards", "caption", "hashtags", "card_style", "created_at", "updated_at",
    }
    item_columns = {column["name"]: column for column in inspector.get_columns("collection_items")}
    assert set(item_columns) == {"id", "collection_id", "post_id", "position", "photo_id"}
    assert item_columns["photo_id"]["nullable"] is True
    fks = {fk["referred_table"]: fk["options"].get("ondelete") for fk in inspector.get_foreign_keys("collection_items")}
    assert fks == {"collections": "CASCADE", "posts": "CASCADE"}
    assert {ix["name"] for ix in inspector.get_indexes("collection_items")} == {
        "ix_collection_items_collection_id", "ix_collection_items_post_id",
    }
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO collections (id, title, status, error, cards, caption, hashtags, card_style,"
                " created_at, updated_at) VALUES (1, '모음', 'queued', '', '{}', '', '[]', '',"
                " '2026-11-15 00:00:00', '2026-11-15 00:00:00')"
            )
        )
        conn.execute(text("INSERT INTO collection_items (collection_id, post_id, position) VALUES (1, 1, 1)"))

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0009")
    tables = set(inspect(engine).get_table_names())
    assert "collections" not in tables and "collection_items" not in tables
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title FROM posts WHERE id = 1")).scalar_one() == "옛 글"


def test_insta_brand_migration_upgrades_and_downgrades(tmp_path: Path):
    """0011: insta_brand 테이블, collections.issue, collection_items.extra_photo_ids 추가와 되돌리기. 기존 모음은 그대로."""
    engine = create_engine(f"sqlite:///{tmp_path / 'brand.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0010")
        conn.execute(
            text(
                "INSERT INTO posts (id, status, place, impression, highlights, direction, title, body, tags, error,"
                " created_at, updated_at) VALUES (1, 'draft', '', '', '', '', '옛 글', '', '[]', '',"
                " '2026-11-01 00:00:00', '2026-11-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO collections (id, title, status, error, cards, caption, hashtags, card_style,"
                " created_at, updated_at) VALUES (1, '옛 모음', 'draft', '', '{}', '', '[]', '',"
                " '2026-11-01 00:00:00', '2026-11-01 00:00:00')"
            )
        )
        conn.execute(
            text("INSERT INTO collection_items (id, collection_id, post_id, position) VALUES (1, 1, 1, 1)")
        )
    assert "insta_brand" not in inspect(engine).get_table_names()

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0011")
    columns = {column["name"] for column in inspect(engine).get_columns("insta_brand")}
    assert columns == {"id", "handle", "accent", "default_style", "next_issue", "fixed_hashtags", "caption_footer"}
    with engine.begin() as conn:
        assert conn.execute(text("SELECT issue FROM collections WHERE id = 1")).scalar_one() is None
        assert conn.execute(text("SELECT extra_photo_ids FROM collection_items WHERE id = 1")).scalar_one() == "[]"
        conn.execute(text("INSERT INTO insta_brand (id) VALUES (1)"))
        row = conn.execute(
            text("SELECT handle, accent, default_style, next_issue, fixed_hashtags, caption_footer FROM insta_brand")
        ).one()
    assert tuple(row) == ("", "#F5BA28", "magazine", 1, "[]", "")

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0010")
    assert "insta_brand" not in inspect(engine).get_table_names()
    assert "issue" not in {column["name"] for column in inspect(engine).get_columns("collections")}
    assert "extra_photo_ids" not in {column["name"] for column in inspect(engine).get_columns("collection_items")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title FROM collections WHERE id = 1")).scalar_one() == "옛 모음"
        assert conn.execute(text("SELECT post_id FROM collection_items WHERE id = 1")).scalar_one() == 1


def test_post_options_migration_upgrades_and_downgrades(tmp_path: Path):
    """0012: posts.extra_request, photos.blur_faces/faces_found 추가, decor_style 길이 60. 되돌리면 긴 컨셉은 첫 참고 글로."""
    engine = create_engine(f"sqlite:///{tmp_path / 'options.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0011")
        conn.execute(
            text(
                "INSERT INTO posts (id, status, place, impression, highlights, direction, title, body, tags, error,"
                " created_at, updated_at) VALUES (1, 'draft', '', '', '', '', '옛 글', '', '[]', '',"
                " '2026-11-01 00:00:00', '2026-11-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO photos (id, post_id, position, filename, original_name, width, height, caption)"
                " VALUES (1, 1, 1, '1/1.jpg', 'a.jpg', 10, 10, '')"
            )
        )

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0012")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT extra_request, decor_style FROM posts WHERE id = 1")).one() == ("", "naver")
        row = conn.execute(text("SELECT blur_faces, faces_found FROM photos WHERE id = 1")).one()
        assert (bool(row[0]), row[1]) == (False, None)
        conn.execute(text("UPDATE posts SET decor_style = 'ref:123456789,23,4' WHERE id = 1"))
    columns = {column["name"]: column for column in inspect(engine).get_columns("posts")}
    assert columns["decor_style"]["type"].length == 60

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0011")
    assert "extra_request" not in {column["name"] for column in inspect(engine).get_columns("posts")}
    assert not {"blur_faces", "faces_found"} & _photo_columns(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title, decor_style FROM posts WHERE id = 1")).one() == ("옛 글", "ref:123456789")


def test_trials_migration_upgrades_and_downgrades(tmp_path: Path):
    """0013: trials(유일 키, posts 외래 키 SET NULL, status 인덱스), trial_settings 추가와 되돌리기. 기존 글은 그대로."""
    engine = create_engine(f"sqlite:///{tmp_path / 'trials.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0012")
        conn.execute(
            text(
                "INSERT INTO posts (id, status, place, impression, highlights, direction, title, body, tags, error,"
                " created_at, updated_at) VALUES (1, 'draft', '', '', '', '', '옛 글', '', '[]', '',"
                " '2026-11-01 00:00:00', '2026-11-01 00:00:00')"
            )
        )
    assert "trials" not in inspect(engine).get_table_names()

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0013")
    inspector = inspect(engine)
    assert {column["name"] for column in inspector.get_columns("trials")} == {
        "id", "source", "source_key", "url", "title", "brand", "image_url", "option_hint", "apply_start",
        "apply_end", "announce_at", "status", "options", "note", "last_error", "applied_at", "post_id",
        "created_at", "updated_at",
    }
    fks = inspector.get_foreign_keys("trials")
    assert [(fk["referred_table"], fk["options"].get("ondelete")) for fk in fks] == [("posts", "SET NULL")]
    assert [uc["column_names"] for uc in inspector.get_unique_constraints("trials")] == [["source", "source_key"]]
    assert {ix["name"] for ix in inspector.get_indexes("trials")} == {"ix_trials_status"}
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO trials (source, source_key, url, title, created_at, updated_at)"
                " VALUES ('manual', 'https://a.com/', 'https://a.com/', '상품', '2026-11-16 00:00:00', '2026-11-16 00:00:00')"
            )
        )
        row = conn.execute(text("SELECT status, brand, options, note, last_error, post_id FROM trials")).one()
        assert tuple(row) == ("new", "", "", "", "", None)
        conn.execute(text("INSERT INTO trial_settings (id) VALUES (1)"))
        row = conn.execute(
            text("SELECT default_options, auto_refresh, refresh_minutes, last_refreshed_at, last_refresh_error FROM trial_settings")
        ).one()
        assert (row[0], bool(row[1]), row[2], row[3], row[4]) == ("", False, 60, None, "")

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0012")
    tables = set(inspect(engine).get_table_names())
    assert "trials" not in tables and "trial_settings" not in tables
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title FROM posts WHERE id = 1")).scalar_one() == "옛 글"


def test_trial_rules_migration_upgrades_and_downgrades(tmp_path: Path):
    """0014: trial_settings.rules(JSON, 기본 {}) 추가와 되돌리기. 기존 설정 행은 그대로."""
    engine = create_engine(f"sqlite:///{tmp_path / 'trial_rules.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0013")
        conn.execute(text("INSERT INTO trial_settings (id, default_options) VALUES (1, '사이즈 M')"))

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0014")
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT default_options, rules FROM trial_settings")).one()) == ("사이즈 M", "{}")

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0013")
    assert "rules" not in {column["name"] for column in inspect(engine).get_columns("trial_settings")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT default_options FROM trial_settings")).scalar_one() == "사이즈 M"


def test_accounts_migration_upgrades_downgrades_and_keeps_data(tmp_path: Path):
    """0021: users·owner_id·계정 단위 유일 제약·마지막 신청 결과·옵션 기준. 기존 행은 주인 없음으로 그대로 남고 되돌려도 남는다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'accounts.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    now = "2026-11-16 00:00:00"

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0020")
        conn.execute(text(
            "INSERT INTO posts (id, status, place, impression, highlights, direction, title, body, tags, error,"
            " created_at, updated_at) VALUES (1, 'draft', '', '', '', '', '옛 글', '', '[]', '', :now, :now)"), {"now": now})
        conn.execute(text("INSERT INTO style_samples (id, title, body, created_at) VALUES (1, '샘플', '본문', :now)"),
                     {"now": now})
        conn.execute(text("INSERT INTO reference_styles (id, url, title, skeleton, created_at)"
                          " VALUES (1, 'https://blog.naver.com/a/1', '참고', '뼈대', :now)"), {"now": now})
        conn.execute(text("INSERT INTO insta_brand (id, handle) VALUES (1, '@old')"))
        conn.execute(text("INSERT INTO trials (source, source_key, url, title, status, created_at, updated_at)"
                          " VALUES ('musinsa', '7', 'https://www.musinsa.com/preuser/events/7', '상품', 'applied', :now, :now)"),
                     {"now": now})
        conn.execute(text("INSERT INTO trial_settings (id, delivery_request) VALUES (1, '경비실')"))

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0021")
    inspector = inspect(engine)
    assert "users" in inspector.get_table_names()
    for table in ("posts", "style_samples", "reference_styles", "collections", "insta_brand", "trials",
                  "trial_settings", "trial_picks", "trial_executions"):
        assert "owner_id" in {c["name"] for c in inspector.get_columns(table)}, table
    assert {uc["name"] for uc in inspector.get_unique_constraints("trials")} == {"uq_trials_owner_source_key"}
    assert {uc["name"] for uc in inspector.get_unique_constraints("reference_styles")} == {"uq_reference_styles_owner_url"}
    with engine.begin() as conn:
        assert conn.execute(text("SELECT title, owner_id FROM posts")).one() == ("옛 글", None)
        assert tuple(conn.execute(text(
            "SELECT status, owner_id, last_result_status, last_result_detail, last_result_session, last_result_at FROM trials"
        )).one()) == ("applied", None, "", "", "", None)
        assert tuple(conn.execute(text("SELECT delivery_request, option_criteria, owner_id FROM trial_settings")).one()) == (
            "경비실", "", None)
        assert conn.execute(text("SELECT handle FROM insta_brand")).scalar_one() == "@old"
        # 계정이 다르면 같은 체험단·같은 참고 글을 둘 수 있다
        conn.execute(text("INSERT INTO users (id, username, display_name, password_hash, created_at, updated_at)"
                          " VALUES (5, 'alice', '앨리스', 'x', :now, :now)"), {"now": now})
        conn.execute(text("INSERT INTO trials (owner_id, source, source_key, url, title, created_at, updated_at)"
                          " VALUES (5, 'musinsa', '7', 'https://www.musinsa.com/preuser/events/7', '상품', :now, :now)"),
                     {"now": now})
        conn.execute(text("DELETE FROM trials WHERE owner_id = 5"))
        conn.execute(text("DELETE FROM users"))

    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0020")
    inspector = inspect(engine)
    assert "users" not in inspector.get_table_names()
    assert "owner_id" not in {c["name"] for c in inspector.get_columns("posts")}
    assert "last_result_status" not in {c["name"] for c in inspector.get_columns("trials")}
    assert [uc["column_names"] for uc in inspector.get_unique_constraints("trials")] == [["source", "source_key"]]
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title FROM posts")).scalar_one() == "옛 글"
        assert conn.execute(text("SELECT status FROM trials")).scalar_one() == "applied"
        assert conn.execute(text("SELECT url FROM reference_styles")).scalar_one() == "https://blog.naver.com/a/1"

    with engine.begin() as conn:  # 다시 올려도 된다
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_trial_after_migration_upgrades_and_downgrades(tmp_path: Path):
    """0022: trials 받은 날·결과 확인 칸, trial_settings.auto_check(기본 켜짐), trial_checks. 되돌려도 체험단은 남는다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'after.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    now = "2026-11-16 00:00:00"
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0021")
        conn.execute(text("INSERT INTO trials (source, source_key, url, title, status, created_at, updated_at)"
                          " VALUES ('musinsa', '7', 'https://www.musinsa.com/preuser/events/7', '상품', 'applied', :now, :now)"),
                     {"now": now})
        conn.execute(text("INSERT INTO trial_settings (id, delivery_request) VALUES (1, '경비실')"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0022")
    inspector = inspect(engine)
    assert "trial_checks" in inspector.get_table_names()
    assert {"received_at", "result_checked_at", "result_note"} <= {c["name"] for c in inspector.get_columns("trials")}
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT status, received_at, result_note FROM trials")).one()) == ("applied", None, "")
        assert conn.execute(text("SELECT auto_check FROM trial_settings")).scalar_one() in (1, True)
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0021")
    inspector = inspect(engine)
    assert "trial_checks" not in inspector.get_table_names()
    assert "received_at" not in {c["name"] for c in inspector.get_columns("trials")}
    assert "auto_check" not in {c["name"] for c in inspector.get_columns("trial_settings")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM trials")).scalar_one() == "applied"
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_trial_exclude_criteria_migration_upgrades_and_downgrades(tmp_path: Path):
    """0023: trial_settings.exclude_criteria(기본 빈 값). 되돌려도 다른 설정은 남는다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'exclude.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0022")
        conn.execute(text("INSERT INTO trial_settings (id, delivery_request, option_criteria) VALUES (1, '경비실', '블랙')"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0023")
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT delivery_request, option_criteria, exclude_criteria FROM trial_settings")).one()) == (
            "경비실", "블랙", "")
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        conn.execute(text("UPDATE trial_settings SET exclude_criteria = '레깅스'"))
        command.downgrade(config, "0022")
    assert "exclude_criteria" not in {c["name"] for c in inspect(engine).get_columns("trial_settings")}
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT delivery_request, option_criteria FROM trial_settings")).one()) == ("경비실", "블랙")
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_trial_daily_pick_migration_upgrades_and_downgrades(tmp_path: Path):
    """0024: 자동 고르기 설정(기본 켜짐)·고르기 trigger(기본 manual)·trial_seen 표. 되돌리면 지워지고 나머지는 남는다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'daily.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0023")
        conn.execute(text("INSERT INTO trial_settings (id, delivery_request, exclude_criteria) VALUES (1, '경비실', '레깅스')"))
        conn.execute(text("INSERT INTO trial_picks (id, prompt, max_count, status, created_at, updated_at) "
                          "VALUES (1, '남자 상의', 30, 'done', '2026-11-17', '2026-11-17')"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0024")
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT auto_pick, auto_pick_prompt, exclude_criteria FROM trial_settings")).one()) == (
            1, "", "레깅스")
        assert conn.execute(text("SELECT trigger FROM trial_picks")).scalar_one() == "manual"
        conn.execute(text("INSERT INTO trial_seen (owner_id, source, source_key, first_seen_at, last_seen_at) "
                          "VALUES (NULL, 'musinsa', '50113', '2026-11-17', '2026-11-17')"))
        conn.commit()
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0023")
    insp = inspect(engine)
    assert "trial_seen" not in insp.get_table_names()
    assert "auto_pick" not in {c["name"] for c in insp.get_columns("trial_settings")}
    assert "trigger" not in {c["name"] for c in insp.get_columns("trial_picks")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT exclude_criteria FROM trial_settings")).scalar_one() == "레깅스"
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_product_reviews_migration_upgrades_and_downgrades(tmp_path: Path):
    """0025: 상품 후기·후기 사진·체형 정보 표. 되돌리면 지워지고 다른 표는 남는다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'reviews.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0025")
        conn.execute(text("INSERT INTO product_reviews (id, platform, product_name, created_at, updated_at) "
                          "VALUES (1, 'coupang', '무선 이어폰', '2026-11-17', '2026-11-17')"))
        conn.execute(text("INSERT INTO product_review_photos (review_id, position, filename) VALUES (1, 1, 'r/1.jpg')"))
    with engine.connect() as conn:
        row = conn.execute(text("SELECT status, kind, answers, draft FROM product_reviews")).one()
        assert (row[0], row[1], row[3]) == ("draft", "purchase", "")
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0024")
    tables = set(inspect(engine).get_table_names())
    assert not {"product_reviews", "product_review_photos", "review_settings"} & tables and "trials" in tables
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_review_sync_migration_upgrades_and_downgrades(tmp_path: Path):
    """0026: 후기 가져오기 칸(source_key 등)과 review_syncs. 같은 상품은 계정마다 한 번, 직접 만든 후기(키 없음)는 여러 개."""
    engine = create_engine(f"sqlite:///{tmp_path / 'sync.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0026")
        conn.execute(text("INSERT INTO users (id, username, display_name, password_hash, is_admin, disabled, created_at, updated_at) "
                          "VALUES (1, 'a', 'A', '', 1, 0, '2026-11-17', '2026-11-17')"))
        for i, key in enumerate(("A1", None, None), start=1):
            conn.execute(text("INSERT INTO product_reviews (id, owner_id, platform, source_key, created_at, updated_at) "
                              "VALUES (:i, 1, 'coupang', :k, '2026-11-17', '2026-11-17')"), {"i": i, "k": key})
    with pytest.raises(Exception):
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO product_reviews (id, owner_id, platform, source_key, created_at, updated_at) "
                              "VALUES (9, 1, 'coupang', 'A1', '2026-11-17', '2026-11-17')"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0025")
    insp = inspect(engine)
    assert "review_syncs" not in insp.get_table_names()
    assert "source_key" not in {c["name"] for c in insp.get_columns("product_reviews")}
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0027_peer_reviews(tmp_path):
    """0027: 다른 구매자 리뷰 칸. 기존 후기는 빈 목록, 되돌리면 칸이 지워진다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'peer.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0026")
        conn.execute(text("INSERT INTO users (id, username, display_name, password_hash, is_admin, disabled, created_at, updated_at) "
                          "VALUES (1, 'a', 'A', '', 1, 0, '2026-11-17', '2026-11-17')"))
        conn.execute(text("INSERT INTO product_reviews (id, owner_id, platform, created_at, updated_at) "
                          "VALUES (1, 1, 'coupang', '2026-11-17', '2026-11-17')"))
        command.upgrade(config, "0027")
        row = conn.execute(text("SELECT peer_reviews, peer_reviews_at FROM product_reviews WHERE id = 1")).one()
    assert row[0] == "[]" and row[1] is None
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0026")
    assert "peer_reviews" not in {c["name"] for c in inspect(engine).get_columns("product_reviews")}
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0028_product_info(tmp_path):
    """0028: 상품 정보 칸. 기존 후기는 빈 글자, 되돌리면 칸이 지워진다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'info.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0027")
        conn.execute(text("INSERT INTO users (id, username, display_name, password_hash, is_admin, disabled, created_at, updated_at) "
                          "VALUES (1, 'a', 'A', '', 1, 0, '2026-11-17', '2026-11-17')"))
        conn.execute(text("INSERT INTO product_reviews (id, owner_id, platform, created_at, updated_at) "
                          "VALUES (1, 1, 'coupang', '2026-11-17', '2026-11-17')"))
        command.upgrade(config, "0028")
        assert conn.execute(text("SELECT product_info FROM product_reviews WHERE id = 1")).scalar_one() == ""
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0027")
    assert "product_info" not in {c["name"] for c in inspect(engine).get_columns("product_reviews")}
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0030_cards_signature(tmp_path):
    """0030: 카드 서명·만든 때·장수. 기존 모음은 빈 서명·0장, 되돌리면 칸이 지워진다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'cards.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0029")
        conn.execute(text("INSERT INTO collections (id, title, status, error, cards, caption, hashtags, card_style, created_at, updated_at) "
                          "VALUES (1, 't', 'draft', '', '{}', '', '[]', '', '2026-11-18', '2026-11-18')"))
        command.upgrade(config, "0030")
        row = conn.execute(text("SELECT cards_signature, cards_rendered_at, cards_count FROM collections WHERE id = 1")).one()
    assert tuple(row) == ("", None, 0)
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0029")
    assert "cards_signature" not in {c["name"] for c in inspect(engine).get_columns("collections")}
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0030_cards_signature(tmp_path):
    """0030: 카드 서명·만든 때·장수. 기존 모음은 빈 서명·0장, 되돌리면 칸이 지워진다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'cards.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0029")
        conn.execute(text("INSERT INTO collections (id, title, status, error, cards, caption, hashtags, card_style, created_at, updated_at) "
                          "VALUES (1, 't', 'draft', '', '{}', '', '[]', '', '2026-11-18', '2026-11-18')"))
        command.upgrade(config, "0030")
        row = conn.execute(text("SELECT cards_signature, cards_rendered_at, cards_count FROM collections WHERE id = 1")).one()
    assert tuple(row) == ("", None, 0)
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0029")
    assert "cards_signature" not in {c["name"] for c in inspect(engine).get_columns("collections")}
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0031_service_logins(tmp_path):
    """0031: 로그인 상태 표와 계정 알림 메일. 기존 계정은 빈 메일, 되돌리면 표·칸이 지워진다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'logins.db'}")
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0030")
        conn.execute(text("INSERT INTO users (id, username, display_name, password_hash, is_admin, disabled, created_at, updated_at) "
                          "VALUES (1, 'a', 'A', '', 1, 0, '2026-11-18', '2026-11-18')"))
        command.upgrade(config, "0031")
        assert conn.execute(text("SELECT notify_email FROM users WHERE id = 1")).scalar_one() == ""
        conn.execute(text("INSERT INTO service_logins (owner_id, service) VALUES (1, 'musinsa')"))
        assert conn.execute(text("SELECT state, notify_count FROM service_logins")).one() == ("unknown", 0)
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0030")
    insp = inspect(engine)
    assert "service_logins" not in insp.get_table_names()
    assert "notify_email" not in {c["name"] for c in insp.get_columns("users")}
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


RATING_COLUMNS = ("rating_taste", "rating_value", "rating_mood", "rating_access")


def _check_0045(engine) -> None:
    """0045: 글 별점 칸 지우기(이슈 #29). 다른 칸·글은 그대로, 되돌리면 칸이 0으로 되살아난다."""
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0044")
        conn.execute(text(
            "INSERT INTO posts (id, status, place, impression, highlights, direction, title, body, tags, error,"
            " store_name, rating_taste, rating_access, created_at, updated_at) VALUES (1, 'draft', '', '', '', '',"
            " '옛 글', ':::rating\n맛: 좋음\n:::', '[]', '', '가게', 5, 3, '2026-11-01 00:00:00', '2026-11-01 00:00:00')"
        ))
        command.upgrade(config, "0045")
    columns = {c["name"] for c in inspect(engine).get_columns("posts")}
    assert not columns & set(RATING_COLUMNS) and {"store_name", "decor_style", "body"} <= columns
    with engine.connect() as conn:
        assert tuple(conn.execute(text("SELECT title, store_name FROM posts WHERE id = 1")).one()) == ("옛 글", "가게")
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0044")
    with engine.connect() as conn:
        row = conn.execute(text("SELECT " + ", ".join(RATING_COLUMNS) + ", store_name FROM posts WHERE id = 1")).one()
    assert tuple(row) == (0, 0, 0, 0, "가게")  # 지운 점수는 돌아오지 않는다
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0045_drop_post_ratings_sqlite(tmp_path):
    _check_0045(create_engine(f"sqlite:///{tmp_path / 'ratings.db'}"))


def test_0045_drop_post_ratings_postgres():
    """TEST_POSTGRES_URL(빈 DB, 예: postgresql+psycopg://t:t@localhost/t)이 있을 때만. 표를 모두 지우고 시작한다."""
    import os

    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL 없음")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    _check_0045(engine)


def _check_0046(engine) -> None:
    """0046: 가게 정보 AI 찾기 표(이슈 #34). 올리면 생기고 되돌리면 지워진다(다른 표는 그대로)."""
    config = Config(str(ALEMBIC_INI))
    config.attributes["from_app"] = True
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0045")
        assert "store_lookups" not in inspect(conn).get_table_names()
        command.upgrade(config, "0046")
        conn.execute(text(
            "INSERT INTO store_lookups (id, status, name, address, result, error, created_at, updated_at)"
            " VALUES (1, 'queued', '가게', '', '{}', '', '2026-12-14 00:00:00', '2026-12-14 00:00:00')"
        ))
    names = inspect(engine).get_table_names()
    assert "store_lookups" in names and "posts" in names
    columns = {c["name"] for c in inspect(engine).get_columns("store_lookups")}
    assert {"owner_id", "post_id", "status", "name", "address", "result", "error"} <= columns
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0045")
    assert "store_lookups" not in inspect(engine).get_table_names()
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    engine.dispose()


def test_0046_store_lookups_sqlite(tmp_path):
    _check_0046(create_engine(f"sqlite:///{tmp_path / 'store.db'}"))


def test_0046_store_lookups_postgres():
    """TEST_POSTGRES_URL(빈 DB)이 있을 때만. 표를 모두 지우고 시작한다."""
    import os

    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL 없음")
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    _check_0046(engine)
