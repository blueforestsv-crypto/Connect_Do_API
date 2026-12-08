import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


ApplicationStatus = Literal[
    "new",
    "reviewed",
    "contacted",
    "interview",
    "selected",
    "rejected",
]


class ApplicationCreate(BaseModel):
    publication_id: uuid.UUID
    cover_message: str | None = Field(default=None, max_length=2000)


class ApplicationUpdate(BaseModel):
    status: ApplicationStatus


class ApplicationContactCreate(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class ApplicationPublicationResponse(BaseModel):
    id: uuid.UUID
    title: str
    type: str
    location: str | None
    modality: str | None

    model_config = ConfigDict(from_attributes=True)


class ApplicationStudentResponse(BaseModel):
    id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    profile_image_base64: str | None = None

    model_config = ConfigDict(from_attributes=True)


class ApplicationCompanyResponse(BaseModel):
    id: uuid.UUID
    email: str
    first_name: str
    last_name: str

    model_config = ConfigDict(from_attributes=True)


class ApplicationInterviewResponse(BaseModel):
    # proposed | confirmed | declined | cancelled
    status: str
    slots: list[datetime]
    starts_at: datetime | None
    duration_minutes: int
    mode: str
    place: str | None
    note: str | None
    reply: str | None

    model_config = ConfigDict(from_attributes=True)


class ApplicationResponse(BaseModel):
    id: uuid.UUID
    publication_id: uuid.UUID
    student_id: uuid.UUID
    company_id: uuid.UUID
    status: str
    profile_snapshot: dict[str, Any] | None
    cv_url: str | None
    cover_message: str | None
    created_at: datetime
    updated_at: datetime
    # Plazo prometido por la empresa y cuándo respondió.
    respond_by: datetime | None = None
    responded_at: datetime | None = None
    # Compatibilidad de la persona con lo que pide la oferta.
    match_percent: int | None = None

    publication: ApplicationPublicationResponse | None = None
    student: ApplicationStudentResponse | None = None
    company: ApplicationCompanyResponse | None = None
    interview: ApplicationInterviewResponse | None = None

    model_config = ConfigDict(from_attributes=True)


class ApplicationContactResponse(BaseModel):
    message_id: uuid.UUID
    application_id: uuid.UUID
    student_id: uuid.UUID
    company_id: uuid.UUID
    content: str

    model_config = ConfigDict(from_attributes=True)
