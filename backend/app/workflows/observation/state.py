from typing import TypedDict


class ObservationState(TypedDict, total=False):
    observation_id: str
    media_ids: list[str]
    recognition_input: dict
    recognition_status: str
    candidate: dict
    knowledge: dict
    summary: str
    prompt: dict
    provider: str
    steps: list[dict]
