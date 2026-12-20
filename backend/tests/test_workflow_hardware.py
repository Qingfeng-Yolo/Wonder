import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker


API = "/api/v1"
IMAGE = b"isolated upload fixture"
_RUN_IN_CHILD = "WONDER_WORKFLOW_TEST_CHILD"


def run_workflow_hardware_in_isolation(tmp_path):
    # Keep the app's SQLite engine and settings out of the pytest process; the
    # separately opted-in PostgreSQL smoke fixture needs to configure them first.
    path = Path(__file__).resolve()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(path)],
        cwd=tmp_path, text=True, encoding="utf-8", capture_output=True, timeout=90,
        env={**os.environ, "PYTHONPATH": str(path.parents[1]), "PYTHONIOENCODING": "utf-8",
             "PYTEST_ADDOPTS": "", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
             "DATABASE_URL": "sqlite://", "REDIS_URL": "memory://", _RUN_IN_CHILD: "1"},
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def workflow_api(monkeypatch, tmp_path):
    from app import main
    from app.api.v1.endpoints import observations
    from app.core.config import settings
    from app.db.session import get_db
    from app.workflows.observation import service

    engine = create_engine(f"sqlite:///{(tmp_path / 'observations.db').as_posix()}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    session = sessionmaker(engine, expire_on_commit=False)
    queued = []
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(service, "SessionLocal", session)
    monkeypatch.setattr(observations, "_enqueue_observation", queued.append)
    for key, value in {
        "storage_backend": "local", "local_media_dir": str(tmp_path / "media"),
        "public_api_base_url": "http://testserver", "user_token": "test-token",
        "recognizer_provider": "mock",
    }.items():
        monkeypatch.setattr(settings, key, value)

    def get_test_db():
        with session() as db:
            yield db

    monkeypatch.setitem(main.app.dependency_overrides, get_db, get_test_db)
    try:
        with TestClient(main.app, headers={"Authorization": "Bearer test-token"}) as client:
            yield client, queued, service.process_observation, session
    finally:
        engine.dispose()


def response_data(response, status):
    assert response.status_code == status
    body = response.json()
    if status >= 400:
        assert body == {"code": status, "message": body["message"], "data": None}
        assert isinstance(body["message"], str) and body["message"].strip()
    else:
        assert body == {"code": 0, "message": "OK", "data": body["data"]}
    return body["data"]


def observation_payload(client, capture_id, **fields):
    capture = {"device_id": "mobile_demo_user", "capture_id": capture_id,
               "captured_at": datetime.now(timezone.utc).isoformat()}
    grant = response_data(client.post(f"{API}/demo/uploads", json={**capture, "media_type": "image",
                          "content_type": "image/png", "size_bytes": len(IMAGE)}), 201)
    request = client.build_request("PUT", grant["upload_url"], content=IMAGE)
    del request.headers["Authorization"]
    uploaded = client.send(request)
    assert uploaded.status_code == 204 and uploaded.content == b""
    return {**capture, "media_ids": [grant["media_id"]], **fields}


def create_observation(client, data):
    return response_data(client.post(f"{API}/demo/observations", json=data), 202)["observation_id"]


def garden(client):
    return response_data(client.get(f"{API}/garden"), 200)["items"]


@pytest.mark.parametrize("name,status", [("普通翠鸟", "matched"), ("翠花鸟", "unmatched"), ("同名候选", "ambiguous"), ("白头鹎", "unavailable"), (None, "no_result")])
def test_hardware_result_persists_across_worker_and_controls_garden(workflow_api, monkeypatch, name, status):
    from app.db.models import Observation, Species
    from app.workflows.observation.nodes import habits, knowledge
    from app.workflows.observation.recognizer import BirdRecognizer

    client, queued, process, session = workflow_api
    calls = []
    source = "https://zh.wikipedia.org/wiki/普通翠鸟"

    def unexpected_mock(*_):
        pytest.fail("Hardware input must not call the mock recognizer")

    def lookup(received):
        assert received == name
        calls.append("lookup")
        if status == "matched":
            return {"status": status, "id": 2599, "common_name": name, "scientific_name": "Alcedo atthis",
                    "summary": "主要吃魚。", "source_url": source}
        return {"status": status}

    def summarize(summary, url):
        assert (summary, url) == ("主要吃魚。", source)
        calls.append("summarize")
        return {"habit_status": "ready", "habits": {"diet": "主要吃魚。"}}

    monkeypatch.setattr(knowledge, "lookup_species", lookup)
    monkeypatch.setattr(habits, "summarize_habits", summarize)
    monkeypatch.setattr(BirdRecognizer, "recognize", unexpected_mock)
    data = observation_payload(client, "test-capture", recognition_result=name)
    obs_id = create_observation(client, data)
    url = f"{API}/observations/{obs_id}"
    pending = response_data(client.get(url), 200)
    assert (pending["reported_name"], pending["recognition_status"], queued) == (name, "pending", [obs_id])
    with session() as db:
        row = db.get(Observation, obs_id)
        assert (row.reported_name, row.recognition_status) == (name, "pending")
    assert create_observation(client, data) == obs_id
    response_data(client.post(f"{API}/demo/observations", json={**data, "recognition_result": "其他鸟"}), 409)

    assert process(queued[0])["status"] == "awaiting_user"
    detail = response_data(client.get(url), 200)
    assert detail["reported_name"] == name and detail["recognition_status"] == status
    assert detail["recognizer_provider"] == "hardware" and detail["confidence"] is None
    downloaded = client.get(detail["media"][0]["url"])
    assert downloaded.status_code == 200 and downloaded.content == IMAGE
    assert downloaded.headers["content-type"] == "image/png"
    assert garden(client) == []
    with session() as db:
        row = db.get(Observation, obs_id)
        assert (row.reported_name, row.recognition_status) == (name, status)
        if status != "matched":
            assert row.species_id is row.common_name is row.scientific_name is row.confidence is None
            assert db.scalars(select(Species)).all() == []
    decision = client.post(f"{url}/decision", json={"action": "add_to_garden"})
    if status == "matched":
        assert detail["species_id"] == "inat_2599"
        assert detail["knowledge"]["habits"]["diet"] == "主要吃鱼。"
        assert detail["knowledge"]["summary"] == "主要吃鱼。"
        assert detail["knowledge"]["source_url"] == source
        assert detail["agent_state"]["knowledge"]["summary"] == "主要吃魚。"
        assert response_data(decision, 200)["status"] == "added_to_garden"
        assert calls == ["lookup", "summarize"]
    else:
        assert detail["species_id"] is detail["common_name"] is detail["scientific_name"] is None
        assert detail["prompt"]["choices"] == ["later", "ignore"]
        response_data(decision, 409)
        assert garden(client) == []
        assert calls == (["lookup"] if name else [])


def decide(client, observation_id, action="add_to_garden"):
    return response_data(client.post(f"{API}/observations/{observation_id}/decision", json={"action": action}), 200)


def test_same_inat_species_is_cataloged_once_and_counted_only_on_confirmation(workflow_api, monkeypatch):
    from app.db.models import GardenEntry, Observation, Species
    from app.workflows.observation.nodes import habits, knowledge

    client, queued, process, session = workflow_api
    names = ("普通翠鸟", "Alcedo atthis")
    canonical = {
        "status": "matched", "id": 2599, "common_name": names[0], "scientific_name": names[1],
        "summary": "A fish-eating bird.", "source_url": "https://zh.wikipedia.org/wiki/普通翠鸟",
    }

    def lookup(name):
        assert name in names
        return dict(canonical)

    monkeypatch.setattr(knowledge, "lookup_species", lookup)
    monkeypatch.setattr(habits, "summarize_habits", lambda *_: {"habit_status": "disabled"})
    ids = [
        create_observation(client, observation_payload(client, f"same-species-{index}", recognition_result=name))
        for index, name in enumerate(names)
    ]
    first, second = ids
    assert first != second and queued == ids
    for obs_id in queued:
        assert process(obs_id)["status"] == "awaiting_user"

    with session() as db:
        species, = db.scalars(select(Species)).all()
        assert (species.species_id, species.source, species.external_id) == ("inat_2599", "inaturalist", "2599")
        assert (species.common_name, species.scientific_name, species.category) == (*names, "bird")
        assert (species.summary, species.source_url) == (canonical["summary"], canonical["source_url"])
        for obs_id, name in zip(ids, names):
            row = db.get(Observation, obs_id)
            assert (row.species_id, row.reported_name, row.recognition_status) == (species.species_id, name, "matched")
        assert db.scalars(select(GardenEntry)).all() == []
    assert garden(client) == []

    added = decide(client, first)
    assert added["status"] == "added_to_garden"
    entry, = garden(client)
    assert (entry["garden_entry_id"], entry["species_id"], entry["observation_count"], entry["first_observation_id"]) == (
        added["garden_entry_id"], "inat_2599", 1, first,
    )
    assert decide(client, first) == added
    assert garden(client) == [entry]
    assert decide(client, second, "later")["status"] == "deferred"
    assert garden(client) == [entry]

    added_second = decide(client, second)
    assert (added_second["status"], added_second["garden_entry_id"]) == ("added_to_garden", added["garden_entry_id"])
    entry, = garden(client)
    assert entry["observation_count"] == 2
    with session() as db:
        assert db.scalars(select(Species.species_id)).all() == ["inat_2599"]


def test_mock_and_inat_catalog_keys_are_distinct_even_with_same_names(workflow_api, monkeypatch):
    from app.db.models import Species
    from app.workflows.observation.nodes import habits, knowledge

    client, queued, process, session = workflow_api

    def lookup(name):
        assert name == "白头鹎"
        return {
            "status": "matched", "id": 14621, "common_name": name, "scientific_name": "Pycnonotus sinensis",
            "summary": "An East Asian bulbul.", "source_url": "https://zh.wikipedia.org/wiki/白頭鵯",
        }

    monkeypatch.setattr(knowledge, "lookup_species", lookup)
    monkeypatch.setattr(habits, "summarize_habits", lambda *_: {"habit_status": "disabled"})
    mock_id = create_observation(client, observation_payload(client, "mock-bulbul"))
    inat_id = create_observation(client, observation_payload(client, "hardware-bulbul", recognition_result="白头鹎"))
    assert queued == [mock_id, inat_id]
    for obs_id in queued:
        assert process(obs_id)["status"] == "awaiting_user"

    with session() as db:
        rows = {species.species_id: species for species in db.scalars(select(Species))}
        assert {key: row.source for key, row in rows.items()} == {"bird_001": "mock", "inat_14621": "inaturalist"}
        assert rows["inat_14621"].external_id == "14621"
        assert {(row.common_name, row.scientific_name) for row in rows.values()} == {("白头鹎", "Pycnonotus sinensis")}
    for obs_id, key in [(mock_id, "bird_001"), (inat_id, "inat_14621")]:
        assert response_data(client.get(f"{API}/observations/{obs_id}"), 200)["species_id"] == key
        assert decide(client, obs_id)["status"] == "added_to_garden"
    assert {entry["species_id"]: entry["observation_count"] for entry in garden(client)} == {
        "bird_001": 1, "inat_14621": 1,
    }


if os.environ.get(_RUN_IN_CHILD) != "1":
    test_workflow_hardware_in_isolation = run_workflow_hardware_in_isolation
    test_hardware_result_persists_across_worker_and_controls_garden.__test__ = False
    test_same_inat_species_is_cataloged_once_and_counted_only_on_confirmation.__test__ = False
    test_mock_and_inat_catalog_keys_are_distinct_even_with_same_names.__test__ = False
