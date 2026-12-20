from app.workflows.observation.species_lookup import lookup_species
from app.workflows.observation.state import ObservationState

KNOWLEDGE = {
    "bird_001": {
        "common_name": "白头鹎",
        "scientific_name": "Pycnonotus sinensis",
        "child_friendly_fact": "白头鹎常在树枝间活动，也会用清亮的叫声和同伴联系。",
        "source": "演示知识条目，正式上线前需替换为有来源和授权记录的资料",
    }
}


def knowledge_node(state: ObservationState) -> dict:
    steps = state.get("steps", [])
    if "recognition_input" in state:
        name = state["recognition_input"].get("name")
        record = lookup_species(name) if name else {"status": "no_result"}
        status = record["status"]
        candidate = {}
        if status == "matched":
            candidate = {
                "species_id": f"inat_{record['id']}",
                "common_name": record.get("common_name") or record["scientific_name"],
                "scientific_name": record["scientific_name"],
            }
        return {
            "knowledge": record,
            "candidate": candidate,
            "recognition_status": status,
            "steps": steps + [{"step": "animal_query", "status": status}],
        }

    candidate = state["candidate"]
    return {
        "knowledge": KNOWLEDGE.get(candidate["species_id"], {}),
        "steps": steps + [{"step": "animal_query", "status": "completed"}],
    }
