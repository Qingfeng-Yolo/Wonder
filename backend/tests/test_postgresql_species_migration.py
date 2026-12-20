"""Opt in with WONDER_MIGRATION_TEST_DSN pointing at a disposable PostgreSQL DB.

Run from backend: python -m pytest tests/test_postgresql_species_migration.py
This fixture creates and drops uniquely named schemas. It does not read app settings.
"""

import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Json
import pytest


MIGRATION = Path(__file__).resolve().parents[2] / "db/migrations/001_fastapi_species_catalog.sql"
# Keep the fixture at the pre-migration table shape, independent of current ORM models.
LEGACY_DDL = """
CREATE TABLE observations (
    observation_id varchar(40) PRIMARY KEY,
    user_id varchar(100) NOT NULL DEFAULT 'user',
    device_id varchar(100) NOT NULL DEFAULT 'device',
    capture_id varchar(120) NOT NULL,
    status varchar(40) NOT NULL DEFAULT 'queued',
    species_id varchar(100), common_name varchar(200), scientific_name varchar(200),
    recognizer_provider varchar(80), agent_state json,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_observation_device_capture UNIQUE (device_id, capture_id)
);
CREATE TABLE garden_entries (
    garden_entry_id varchar(40) PRIMARY KEY,
    user_id varchar(100) NOT NULL DEFAULT 'user', species_id varchar(100) NOT NULL,
    common_name varchar(200) NOT NULL, scientific_name varchar(200),
    first_observation_id varchar(40) NOT NULL REFERENCES observations (observation_id),
    last_observed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_garden_user_species UNIQUE (user_id, species_id)
);
CREATE TABLE media (
    media_id varchar(40) PRIMARY KEY, object_key text NOT NULL,
    observation_id varchar(40) REFERENCES observations (observation_id)
);
CREATE TABLE agent_messages (
    message_id varchar(40) PRIMARY KEY, content text NOT NULL,
    observation_id varchar(40) NOT NULL REFERENCES observations (observation_id) ON DELETE CASCADE
);
"""


def set_search_path(conn, *schemas):
    conn.execute(sql.SQL("SET search_path TO {}, pg_catalog").format(
        sql.SQL(", ").join(map(sql.Identifier, schemas))
    ))


@pytest.fixture
def disposable_schemas():
    dsn = os.environ.get("WONDER_MIGRATION_TEST_DSN")
    if not dsn:
        pytest.skip("Set WONDER_MIGRATION_TEST_DSN only for a disposable PostgreSQL database")
    suffix = uuid4().hex
    legacy = f"FastAPI,{suffix}"
    wrong = f"migration_wrong_{suffix}"
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        created = []
        try:
            for schema in (legacy, wrong):
                conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                created.append(schema)
            set_search_path(conn, legacy)
            conn.execute(LEGACY_DDL)
            yield conn, legacy, wrong
        finally:
            conn.execute("ROLLBACK")
            for schema in reversed(created):
                conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def apply_migration(conn):
    try:
        conn.execute(MIGRATION.read_text(encoding="utf-8"))
    except psycopg.Error:
        conn.execute("ROLLBACK")
        raise


def insert_observation(conn, row_id, *, species_id=None, common_name=None, provider=None, state=None):
    conn.execute("""
        INSERT INTO observations (observation_id, capture_id, species_id, common_name, recognizer_provider, agent_state)
        VALUES (%s, %s, %s, %s, %s, %s)
    """, (row_id, row_id, species_id, common_name, provider, Json(state) if state is not None else None))


def test_migrates_legacy_ids_and_status_without_rewriting_history(disposable_schemas):
    conn, _, _ = disposable_schemas
    knowledge = {"status": "matched", "id": 2599, "common_name": "普通翠鸟",
                 "scientific_name": "Alcedo atthis", "summary": "主要吃魚。",
                 "source_url": "https://www.inaturalist.org/taxa/2599"}
    matched = {"recognition_input": {"name": "翠鸟"}, "recognition_status": "matched", "knowledge": knowledge}
    insert_observation(conn, "matched", species_id="inat_2599", provider="hardware", state=matched)
    insert_observation(conn, "unproven", species_id="inat_333", provider="hardware", state=matched)
    insert_observation(conn, "name-only", provider="hardware", state=matched)
    insert_observation(conn, "missing-provider", species_id="inat_888", state={
        "knowledge": {"id": 888, "status": "matched"}})
    insert_observation(conn, "summary-no-url", species_id="inat_999", provider="hardware", state={
        "knowledge": {"id": 999, "status": "matched", "summary": "No paired URL"}})
    insert_observation(conn, "url-no-summary", species_id="inat_999", provider="hardware", state={
        "knowledge": {"id": 999, "status": "matched", "source_url": "https://www.inaturalist.org/taxa/999"}})
    insert_observation(conn, "unmatched", provider="hardware", state={
        "recognition_input": {"name": "陌生的鸟"}, "recognition_status": "unmatched"})
    insert_observation(conn, "explicit-null", state={"recognition_input": {"name": None}})
    insert_observation(conn, "null-status", provider="mock", state={"recognition_status": None})
    insert_observation(conn, "old-queued")
    insert_observation(conn, "bad-shape", state=["recognition_status", "recognition_input"])
    insert_observation(conn, "out-of-bounds", state={
        "recognition_input": {"name": "鸟" * 121}, "recognition_status": "s" * 41})
    insert_observation(conn, "unreadable-json", species_id="inat_777", provider="hardware", state={
        "recognition_input": {"name": "\0"}, "knowledge": {"id": 777, "status": "matched"}})
    insert_observation(conn, "mock", species_id="bird_001", provider="mock", common_name="白头鹎")
    insert_observation(conn, "legacy", species_id="old id", common_name="保留旧名称")
    insert_observation(conn, "other-legacy", species_id="other old id", common_name="保留旧名称")
    conn.execute("""
        INSERT INTO garden_entries (garden_entry_id, species_id, common_name, first_observation_id) VALUES
            ('g1', 'inat_2599', '旧花园名称', 'matched'),
            ('g2', 'garden-only', '花园物种', 'old-queued'),
            ('g3', 'inat_555', '无可靠证据', 'old-queued');
        INSERT INTO media VALUES ('m1', 'media/fixture.jpg', 'matched');
        INSERT INTO agent_messages VALUES ('a1', 'Original message', 'matched');
    """)
    original_observations = conn.execute("""
        SELECT observation_id, species_id, common_name, agent_state::text, updated_at
        FROM observations ORDER BY observation_id
    """).fetchall()
    original_garden = conn.execute("SELECT * FROM garden_entries ORDER BY garden_entry_id").fetchall()

    apply_migration(conn)

    assert conn.execute("""
        SELECT species_id, common_name, scientific_name, category, source, external_id, summary, source_url
        FROM species ORDER BY species_id COLLATE "C"
    """).fetchall() == [
        ("bird_001", "白头鹎", None, "bird", "mock", None, None, None),
        ("garden-only", "花园物种", None, None, "legacy", None, None, None),
        ("inat_2599", "普通翠鸟", "Alcedo atthis", "bird", "inaturalist", "2599", "主要吃魚。", knowledge["source_url"]),
        ("inat_333", None, None, None, "legacy", None, None, None),
        ("inat_555", "无可靠证据", None, None, "legacy", None, None, None),
        ("inat_777", None, None, None, "legacy", None, None, None),
        ("inat_888", None, None, None, "legacy", None, None, None),
        ("inat_999", None, None, "bird", "inaturalist", "999", "No paired URL", None),
        ("old id", "保留旧名称", None, None, "legacy", None, None, None),
        ("other old id", "保留旧名称", None, None, "legacy", None, None, None),
    ]
    assert dict((row_id, (name, status)) for row_id, name, status in conn.execute(
        "SELECT observation_id, reported_name, recognition_status FROM observations"
    )) == {
        "matched": ("翠鸟", "matched"), "unproven": ("翠鸟", "matched"), "name-only": ("翠鸟", "matched"),
        "unmatched": ("陌生的鸟", "unmatched"), "explicit-null": (None, "pending"), "null-status": (None, None),
        "old-queued": (None, None), "bad-shape": (None, None), "out-of-bounds": (None, None),
        "unreadable-json": (None, "hardware"), "missing-provider": (None, None),
        "summary-no-url": (None, "hardware"), "url-no-summary": (None, "hardware"),
        "mock": (None, "mock"), "legacy": (None, None), "other-legacy": (None, None),
    }
    assert conn.execute("""
        SELECT observation_id, species_id, common_name, agent_state::text, updated_at
        FROM observations ORDER BY observation_id
    """).fetchall() == original_observations
    assert conn.execute("SELECT * FROM garden_entries ORDER BY garden_entry_id").fetchall() == original_garden
    assert conn.execute("SELECT * FROM media").fetchall() == [("m1", "media/fixture.jpg", "matched")]
    assert conn.execute("SELECT * FROM agent_messages").fetchall() == [("a1", "Original message", "matched")]

    with pytest.raises(psycopg.errors.ForeignKeyViolation) as err:
        insert_observation(conn, "bad-fk", species_id="missing")
    assert err.value.diag.constraint_name == "fk_observations_species_id"
    with pytest.raises(psycopg.errors.ForeignKeyViolation) as err:
        conn.execute("UPDATE garden_entries SET species_id = 'missing' WHERE garden_entry_id = 'g1'")
    assert err.value.diag.constraint_name == "fk_garden_entries_species_id"
    with pytest.raises(psycopg.errors.NotNullViolation):
        conn.execute("UPDATE garden_entries SET species_id = NULL WHERE garden_entry_id = 'g1'")
    with pytest.raises(psycopg.errors.UniqueViolation) as err:
        conn.execute("INSERT INTO species (species_id, source, external_id) VALUES ('another', 'inaturalist', '2599')")
    assert err.value.diag.constraint_name == "uq_species_source_external_id"
    insert_observation(conn, "allowed-null")
    with pytest.raises(psycopg.errors.RaiseException, match="refusing to rerun"):
        apply_migration(conn)


def test_fails_without_falling_through_or_changing_child_schema(disposable_schemas):
    conn, legacy, wrong = disposable_schemas
    set_search_path(conn, wrong, legacy)
    with pytest.raises(psycopg.errors.RaiseException, match="no search_path fallback"):
        apply_migration(conn)
    set_search_path(conn, f"missing_{uuid4().hex}", legacy)
    with pytest.raises(psycopg.errors.RaiseException, match="set search_path explicitly"):
        apply_migration(conn)

    set_search_path(conn, wrong)
    conn.execute("""
        CREATE TABLE observations (id bigint PRIMARY KEY, child_id bigint NOT NULL, selected_species_id bigint);
        CREATE TABLE garden_entries (id bigint PRIMARY KEY, species_id bigint NOT NULL);
        CREATE TABLE media (id bigint PRIMARY KEY);
        CREATE TABLE agent_messages (id bigint PRIMARY KEY);
        INSERT INTO observations VALUES (1, 2, NULL);
    """)
    with pytest.raises(psycopg.errors.RaiseException, match="legacy FastAPI ORM shape"):
        apply_migration(conn)
    assert conn.execute("SELECT * FROM observations").fetchall() == [(1, 2, None)]
    assert conn.execute("SELECT to_regclass('species')").fetchone() == (None,)
    set_search_path(conn, legacy)
    assert conn.execute("SELECT to_regclass('species')").fetchone() == (None,)

    # Simulate create_all having pre-created an empty catalog on a legacy schema.
    conn.execute("CREATE TABLE species (species_id varchar(100) PRIMARY KEY)")
    with pytest.raises(psycopg.errors.RaiseException, match="refusing to rerun"):
        apply_migration(conn)
    conn.execute("DROP TABLE species")

    # Force the final ALTER to fail and prove the earlier CREATE/ALTER rolled back.
    conn.execute("ALTER TABLE garden_entries ADD CONSTRAINT fk_garden_entries_species_id CHECK (true)")
    with pytest.raises(psycopg.errors.DuplicateObject):
        apply_migration(conn)
    assert conn.execute("SELECT to_regclass('species')").fetchone() == (None,)
    with pytest.raises(psycopg.errors.UndefinedColumn):
        conn.execute("SELECT reported_name FROM observations")
    conn.execute("ALTER TABLE garden_entries DROP CONSTRAINT fk_garden_entries_species_id")

    apply_migration(conn)
    assert conn.execute("SELECT count(*) FROM species").fetchone() == (0,)
