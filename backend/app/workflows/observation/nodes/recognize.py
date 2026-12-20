from app.workflows.observation.recognizer import BirdRecognizer
from app.workflows.observation.state import ObservationState


def recognize_node(state: ObservationState) -> dict:
    if "recognition_input" in state:
        return {
            "candidate": {},
            "provider": "hardware",
            "steps": state.get("steps", []) + [{"step": "device_recognition", "status": "received"}],
        }

    result = BirdRecognizer().recognize(state.get("media_ids", []))
    return {
        "candidate": result,
        "provider": result["provider"],
        "steps": state.get("steps", []) + [{"step": "image_recognize", "status": "completed"}],
    }
