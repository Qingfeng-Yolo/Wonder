from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator


class Location(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0)


class UploadRequest(BaseModel):
    device_id: str | None = Field(default=None, min_length=1, max_length=100)
    capture_id: str = Field(min_length=1, max_length=120)
    media_type: Literal["image", "audio", "video"]
    content_type: str = Field(min_length=3, max_length=120)
    size_bytes: int = Field(gt=0)
    captured_at: datetime


class UploadResponse(BaseModel):
    media_id: str
    upload_url: str
    image_url: str | None = None
    expires_in: int
    method: str = "PUT"
    already_uploaded: bool = False


class ObservationCreate(BaseModel):
    device_id: str | None = None
    capture_id: str
    media_ids: list[str] = Field(min_length=1, max_length=5)
    captured_at: datetime
    location: Location | None = None
    recognition_result: str | None = Field(default=None, max_length=120)

    @field_validator("recognition_result", mode="before")
    @classmethod
    def validate_recognition_name(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if not value or not value.isprintable():
                raise ValueError("Use a non-empty name or null")
        return value


class DecisionRequest(BaseModel):
    action: Literal["add_to_garden", "later", "ignore"]
    zone_id: str = Field(default="forest", max_length=80)
    x: float = Field(default=0.5, ge=0, le=1)
    y: float = Field(default=0.5, ge=0, le=1)


class ObservationStatusResponse(BaseModel):
    observation_id: str
    status: str


class ObservationDecisionResponse(ObservationStatusResponse):
    garden_entry_id: str | None = None


class MediaUrlResponse(BaseModel):
    media_id: str
    media_type: str
    content_type: str
    url: str
    expires_in: int


class ObservationResponse(ObservationStatusResponse):
    model_config = ConfigDict(from_attributes=True)

    captured_at: datetime
    location: dict[str, JsonValue] | None = None
    species_id: str | None = None
    common_name: str | None = None
    scientific_name: str | None = None
    confidence: float | None = None
    visible_evidence: list[JsonValue] | None = None
    summary: str | None = None
    prompt: dict[str, JsonValue] | None = None
    recognizer_provider: str | None = None
    agent_state: dict[str, JsonValue] | None = None
    reported_name: str | None = None
    recognition_status: str | None = None
    knowledge: dict[str, JsonValue] | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
    media: list[MediaUrlResponse]


class ObservationListResponse(BaseModel):
    items: list[ObservationResponse]


class GardenEntryResponse(BaseModel):
    garden_entry_id: str
    species_id: str
    common_name: str
    scientific_name: str | None
    zone_id: str
    x: float
    y: float
    observation_count: int
    first_observation_id: str
    added_at: datetime
    last_observed_at: datetime


class GardenListResponse(BaseModel):
    items: list[GardenEntryResponse]
