from app.workflows.observation.habit_summary import summarize_habits
from app.workflows.observation.state import ObservationState


def habits_node(state: ObservationState) -> dict:
    if state.get("recognition_status") != "matched":
        return {}

    knowledge = state["knowledge"]
    result = summarize_habits(knowledge.get("summary") or "", knowledge.get("source_url") or "")
    return {
        "knowledge": {**knowledge, **result},
        "steps": state.get("steps", []) + [{"step": "summarize_habits", "status": result["habit_status"]}],
    }
