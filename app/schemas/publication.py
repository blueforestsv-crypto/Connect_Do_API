import uuid
from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from app.services import media_service
from app.services.offer_service import clean_skills


PublicationType = Literal[
    "general",
    "internship",
    "job",
    "social_service",
    "freelance",
    "announcement",
    "challenge",
]

PublicationModality = Literal[
    "remote",
    "onsite",
    "hybrid",
]

PublicationVisibility = Literal[
    "public",
    "contacts",
    "private",
]

PublicationMediaType = Literal[
    "image",
    "video",
]


ResponseDays = Literal[3, 7, 14]

# Tipos a los que alguien se postula.
OPPORTUNITY_TYPES = ("job", "internship", "social_service", "freelance")

# Cuánto puede durar un reto.
ChallengeDays = Literal[7, 14, 21, 30]

# Tipos que piden habilidades (los retos también).
SKILL_TYPES = (*OPPORTUNITY_TYPES, "challenge")

# Lo que una persona puede llenar en su perfil alcanza para cumplirlas todas.
MAX_OFFER_SKILLS = 6


def _offer_skills(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    value = clean_skills(value)
    if len(value) > MAX_OFFER_SKILLS:
        raise ValueError(f"Pide hasta {MAX_OFFER_SKILLS} habilidades.")
    return value


class PublicationMediaItem(BaseModel):
    """Foto o video. Lo nuevo va en Cloudinary (`url`); `base64` queda solo
    para las publicaciones antiguas."""

    type: PublicationMediaType
    url: str | None = Field(default=None, max_length=500)
    thumbnail_url: str | None = Field(default=None, max_length=500)
    base64: str | None = None
    width: int | None = Field(default=None, ge=0)
    height: int | None = Field(default=None, ge=0)
    duration: float | None = Field(default=None, ge=0)
    file_name: str | None = Field(default=None, max_length=255)
    mime_type: str | None = Field(default=None, max_length=120)
    size_bytes: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_source(self) -> "PublicationMediaItem":
        if not self.url and not self.base64:
            raise ValueError("Cada archivo necesita url o base64.")
        for link in (self.url, self.thumbnail_url):
            if link and not media_service.is_own_url(link):
                raise ValueError("Los archivos deben subirse con la app.")
        return self


class PublicationCreate(BaseModel):
    type: PublicationType = "general"
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=10)
    location: str | None = Field(default=None, max_length=120)
    modality: PublicationModality | None = None
    visibility: PublicationVisibility = "contacts"
    image_url: str | None = Field(default=None, max_length=500)
    media_items: list[PublicationMediaItem] = Field(default_factory=list, max_length=6)
    mentions: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    skills: list[str] = Field(default_factory=list, max_length=30)
    response_days: ResponseDays | None = None
    # Solo retos.
    challenge_days: ChallengeDays | None = None
    prize: str | None = Field(default=None, max_length=120)

    @field_validator("skills")
    @classmethod
    def check_skills(cls, value: list[str]) -> list[str]:
        return _offer_skills(value) or []

    @model_validator(mode="after")
    def only_in_offers(self) -> "PublicationCreate":
        if self.type not in SKILL_TYPES:
            self.skills = []
        if self.type not in OPPORTUNITY_TYPES:
            self.response_days = None
        if self.type == "challenge":
            if self.challenge_days is None:
                raise ValueError("Elige cuánto dura el reto.")
            self.visibility = "public"
            self.prize = (self.prize or "").strip() or None
        else:
            self.challenge_days = None
            self.prize = None
        return self


class PublicationUpdate(BaseModel):
    type: PublicationType | None = None
    title: str | None = Field(default=None, min_length=3, max_length=160)
    description: str | None = Field(default=None, min_length=10)
    location: str | None = Field(default=None, max_length=120)
    modality: PublicationModality | None = None
    visibility: PublicationVisibility | None = None
    image_url: str | None = Field(default=None, max_length=500)
    media_items: list[PublicationMediaItem] | None = None
    is_active: bool | None = None
    skills: list[str] | None = Field(default=None, max_length=30)
    response_days: ResponseDays | None = None

    @field_validator("skills")
    @classmethod
    def check_skills(cls, value: list[str] | None) -> list[str] | None:
        return _offer_skills(value)


class PublicationAuthorResponse(BaseModel):
    id: uuid.UUID
    first_name: str
    last_name: str
    # Ya no se envía el correo del autor en el feed (privacidad).
    email: str = ""
    profile_image_base64: str | None = None
    account_type: str = "student"
    company_verified: bool = False

    model_config = ConfigDict(from_attributes=True)

    @field_validator("email", mode="before")
    @classmethod
    def hide_email(cls, value: object) -> str:
        return ""


class SkillMatch(BaseModel):
    percent: int
    matched: list[str]
    missing: list[str]


class PublicationResponse(BaseModel):
    id: uuid.UUID
    author_id: uuid.UUID
    type: str
    title: str
    description: str
    location: str | None
    modality: str | None
    visibility: str
    image_url: str | None
    media_items: list[PublicationMediaItem] | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
    author: PublicationAuthorResponse
    # Oferta cerrada: ya no recibe postulaciones.
    closed_at: datetime | None = None
    # Ofertas: habilidades que piden y días en que prometen responder.
    skills: list[str] = []
    response_days: int | None = None
    # Qué tanto cumple quien la mira (solo estudiantes).
    match: SkillMatch | None = None
    # Retos.
    deadline_at: datetime | None = None
    prize: str | None = None
    participants_count: int = 0
    participating: bool = False

    @field_validator("skills", mode="before")
    @classmethod
    def no_skills(cls, value: object) -> object:
        return value or []

    @computed_field
    @property
    def is_closed(self) -> bool:
        return self.closed_at is not None

    # Interacciones, calculadas para el usuario que hace la petición.
    likes_count: int = 0
    comments_count: int = 0
    liked_by_me: bool = False
    saved_by_me: bool = False
    is_mine: bool = False
    mentions: list[dict] | None = None

    # Compartida: la original va en `shared` (vacía si ya no se puede ver).
    shared_id: uuid.UUID | None = None
    shared: "PublicationResponse | None" = None
    shares_count: int = 0

    model_config = ConfigDict(from_attributes=True)


class ShareCreate(BaseModel):
    text: str = Field(default="", max_length=1000)
    visibility: Literal["public", "contacts"] = "contacts"


class SaveResponse(BaseModel):
    saved: bool


class LikeResponse(BaseModel):
    liked: bool
    likes_count: int


class CommentCreate(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    # Responder a otro comentario.
    parent_id: uuid.UUID | None = None
    # Personas mencionadas con @.
    mentions: list[uuid.UUID] = Field(default_factory=list, max_length=10)

    @field_validator("text")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El comentario no puede estar vacío.")
        return value


class CommentAuthorResponse(BaseModel):
    id: uuid.UUID
    first_name: str
    last_name: str
    profile_image_base64: str | None = None

    model_config = ConfigDict(from_attributes=True)


class CommentResponse(BaseModel):
    id: uuid.UUID
    publication_id: uuid.UUID
    text: str
    created_at: datetime
    updated_at: datetime
    author: CommentAuthorResponse
    parent_id: uuid.UUID | None = None
    mentions: list[dict] | None = None
    likes_count: int = 0
    liked_by_me: bool = False
    is_mine: bool = False
    # El autor de la publicación también puede borrar comentarios en ella.
    can_delete: bool = False

    model_config = ConfigDict(from_attributes=True)
