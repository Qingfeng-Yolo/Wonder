from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Media(Base):
    __tablename__ = "media"
    __table_args__ = (UniqueConstraint("device_id", "capture_id", "media_type", name="uq_media_device_capture_type"),)

    media_id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: f"med_{uuid4().hex[:16]}")
    device_id: Mapped[str] = mapped_column(String(100), index=True)
    observation_id: Mapped[str | None] = mapped_column(ForeignKey("observations.observation_id"), nullable=True, index=True)
    capture_id: Mapped[str] = mapped_column(String(120), index=True)
    object_key: Mapped[str] = mapped_column(String(500), unique=True)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_type: Mapped[str] = mapped_column(String(20))
    content_type: Mapped[str] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(Integer)
    upload_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    upload_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Species(Base):
    __tablename__ = "species"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_species_source_external_id"),)

    species_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    common_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    scientific_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(40))
    external_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)


class Observation(Base):
    __tablename__ = "observations"
    __table_args__ = (UniqueConstraint("device_id", "capture_id", name="uq_observation_device_capture"),)

    observation_id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: f"obs_{uuid4().hex[:16]}")
    user_id: Mapped[str] = mapped_column(String(100), index=True)
    device_id: Mapped[str] = mapped_column(String(100), index=True)
    capture_id: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(40), default="queued", index=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    location: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    reported_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    recognition_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    species_id: Mapped[str | None] = mapped_column(ForeignKey("species.species_id", name="fk_observations_species_id"), nullable=True)
    common_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    scientific_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    visible_evidence: Mapped[list | None] = mapped_column(JSON, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    recognizer_provider: Mapped[str | None] = mapped_column(String(80), nullable=True)
    agent_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    media: Mapped[list[Media]] = relationship(lazy="selectin")
    species: Mapped[Species | None] = relationship(lazy="selectin")
    messages: Mapped[list["AgentMessage"]] = relationship(back_populates="observation", cascade="all, delete-orphan", lazy="selectin")


class AgentMessage(Base):
    __tablename__ = "agent_messages"

    message_id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: f"msg_{uuid4().hex[:16]}")
    observation_id: Mapped[str] = mapped_column(ForeignKey("observations.observation_id", ondelete="CASCADE"), index=True)
    speaker: Mapped[str] = mapped_column(String(30))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    observation: Mapped[Observation] = relationship(back_populates="messages")


class GardenEntry(Base):
    __tablename__ = "garden_entries"
    __table_args__ = (UniqueConstraint("user_id", "species_id", name="uq_garden_user_species"),)

    garden_entry_id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: f"garden_{uuid4().hex[:12]}")
    user_id: Mapped[str] = mapped_column(String(100), index=True)
    species_id: Mapped[str] = mapped_column(ForeignKey("species.species_id", name="fk_garden_entries_species_id"))
    common_name: Mapped[str] = mapped_column(String(200))
    scientific_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    zone_id: Mapped[str] = mapped_column(String(80), default="forest")
    x: Mapped[float] = mapped_column(Float, default=0.5)
    y: Mapped[float] = mapped_column(Float, default=0.5)
    first_observation_id: Mapped[str] = mapped_column(ForeignKey("observations.observation_id"))
    observation_count: Mapped[int] = mapped_column(Integer, default=1)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
