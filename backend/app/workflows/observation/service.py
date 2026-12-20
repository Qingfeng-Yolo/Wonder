from datetime import datetime, timezone

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.db.models import AgentMessage, Media, Observation, Species
from app.db.session import SessionLocal
from app.db.upsert import insert_on_conflict
from app.workflows.observation.graph import observation_graph
from app.workflows.observation.state import ObservationState


_FINISHED = {"awaiting_user", "deferred", "added_to_garden", "dismissed"}


def _save_species(db: Session, state: ObservationState) -> Species | None:
    candidate = state["candidate"]
    if not candidate.get("species_id"):
        return None

    knowledge = state.get("knowledge", {})
    matched = state.get("recognition_status") == "matched"
    source = "inaturalist" if matched else "mock" if state.get("provider") == "mock" else "legacy"
    statement = insert_on_conflict(db, Species).values(
        species_id=candidate["species_id"],
        common_name=candidate.get("common_name"),
        scientific_name=candidate.get("scientific_name"),
        category="bird" if matched or source == "mock" else None,
        source=source,
        external_id=str(knowledge["id"]) if matched else None,
        summary=(knowledge.get("summary") or None) if matched else knowledge.get("child_friendly_fact"),
        source_url=knowledge.get("source_url") if matched else None,
    )
    excluded = statement.excluded
    db.execute(statement.on_conflict_do_update(
        index_elements=[Species.species_id],
        set_={
            "source": excluded.source,
            "external_id": func.coalesce(excluded.external_id, Species.external_id),
            "common_name": func.coalesce(excluded.common_name, Species.common_name),
            "scientific_name": func.coalesce(excluded.scientific_name, Species.scientific_name),
            "category": func.coalesce(excluded.category, Species.category),
            "summary": func.coalesce(Species.summary, excluded.summary),
            "source_url": case((Species.summary.is_(None) & excluded.summary.is_not(None), excluded.source_url),
                               else_=func.coalesce(Species.source_url, excluded.source_url)),
        },
        where=(Species.source == excluded.source) | (Species.source == "legacy"),
    ))
    return db.get(Species, candidate["species_id"], populate_existing=True)


def _lock_observation(db: Session, observation_id: str) -> Observation | None:
    return db.scalar(select(Observation).where(Observation.observation_id == observation_id)
                     .with_for_update().execution_options(populate_existing=True))


def process_observation(observation_id: str) -> dict:
    with SessionLocal() as db:
        observation = _lock_observation(db, observation_id)
        if not observation:
            return {"observation_id": observation_id, "status": "missing"}
        if observation.status in _FINISHED:
            return {"observation_id": observation_id, "status": observation.status}
        saved_state = observation.agent_state or {}
        hardware = observation.recognition_status == "pending" or "recognition_input" in saved_state
        input_state = {"recognition_input": {"name": observation.reported_name}} if hardware else {}
        attempt = saved_state.get("attempt", 0) + 1
        observation.status = "analyzing"
        observation.agent_state = {
            **input_state, "observation_id": observation_id, "step": "animal_query" if hardware else "image_recognize",
            "attempt": attempt,
        }
        media_ids = db.scalars(select(Media.media_id).where(Media.observation_id == observation_id)).all()
        db.commit()

        try:
            state = observation_graph.invoke({"observation_id": observation_id, "media_ids": media_ids, "steps": [], **input_state})
            observation = _lock_observation(db, observation_id)
            if not observation:
                return {"observation_id": observation_id, "status": "missing"}
            if observation.status != "analyzing" or (observation.agent_state or {}).get("attempt") != attempt:
                return {"observation_id": observation_id, "status": observation.status}
            candidate = state["candidate"]
            species = _save_species(db, state)
            observation.species_id = species.species_id if species else None
            observation.common_name = candidate.get("common_name")
            observation.scientific_name = candidate.get("scientific_name")
            observation.confidence = candidate.get("confidence")
            observation.visible_evidence = candidate.get("visible_evidence", [])
            observation.summary = state["summary"]
            observation.prompt = state["prompt"]
            observation.recognizer_provider = state.get("provider", "unknown")
            observation.recognition_status = state.get("recognition_status", observation.recognizer_provider)
            observation.error_message = None
            knowledge = {**state.get("knowledge", {})}
            if species and observation.recognition_status == "matched" and (
                (knowledge.get("summary") or None, knowledge.get("source_url")) == (species.summary, species.source_url)
                or not knowledge.get("summary")
            ):
                knowledge.pop("summary", None)
                knowledge["source_url"] = species.source_url
            observation.agent_state = {
                **input_state,
                "observation_id": observation_id,
                "step": "awaiting_user",
                "attempt": attempt,
                "steps": state.get("steps", []),
                "completed_at": datetime.now(timezone.utc).isoformat(),
                **({"recognition_status": observation.recognition_status, "knowledge": knowledge} if hardware else {}),
            }
            observation.status = "awaiting_user"
            db.add(AgentMessage(observation_id=observation_id, speaker="agent", content=observation.summary or "发现已准备好。"))
            db.commit()
            return {"observation_id": observation_id, "status": observation.status}
        except Exception as exc:
            db.rollback()
            observation = _lock_observation(db, observation_id)
            if observation and observation.status == "analyzing" and (observation.agent_state or {}).get("attempt") == attempt:
                observation.status = "failed"
                observation.error_message = "观察处理失败，请重试。"
                observation.agent_state = {**input_state, "observation_id": observation_id, "step": "failed",
                                           "attempt": attempt, "error": type(exc).__name__}
                db.commit()
            raise
