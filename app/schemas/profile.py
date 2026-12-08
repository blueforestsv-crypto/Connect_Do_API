from typing import Any
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _clean_website(value: str | None) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    if not value.lower().startswith(("http://", "https://")):
        value = "https://" + value
    if " " in value or "." not in value:
        raise ValueError("Escribe un sitio web válido (ej.: empresa.com).")
    return value


class ProfileUpdate(BaseModel):
    @field_validator("company_website")
    @classmethod
    def website(cls, value: str | None) -> str | None:
        return _clean_website(value)

    headline: str | None = Field(default=None, max_length=160)
    company_sector: str | None = Field(default=None, max_length=120)
    company_size: str | None = Field(default=None, max_length=30)
    company_website: str | None = Field(default=None, max_length=300)
    company_location: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(
        default=None,
        max_length=30,
    )
    university: str | None = Field(
        default=None,
        max_length=200,
    )
    academic_level: str | None = Field(
        default=None,
        max_length=100,
    )
    career: str | None = Field(
        default=None,
        max_length=200,
    )
    academic_cycle: str | None = Field(
        default=None,
        max_length=100,
    )
    bio: str | None = Field(
        default=None,
        max_length=2000,
    )
    portfolio_url: str | None = Field(
        default=None,
        max_length=500,
    )
    avatar_url: str | None = Field(
        default=None,
        max_length=500,
    )
    profile_image_base64: str | None = None
    cv_url: str | None = Field(
        default=None,
        max_length=500,
    )
    skills: list[str] | None = Field(default=None, max_length=10)

    @field_validator("skills")
    @classmethod
    def clean_skills(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned: list[str] = []
        for skill in value:
            skill = skill.strip()[:50]
            if skill and skill not in cleaned:
                cleaned.append(skill)
        return cleaned

    is_private: bool | None = None


class ProfileResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID

    phone: str | None
    university: str | None
    academic_level: str | None
    career: str | None
    academic_cycle: str | None
    bio: str | None
    portfolio_url: str | None
    avatar_url: str | None
    profile_image_base64: str | None
    cv_url: str | None
    skills: list[str] | None = None
    headline: str | None = None
    company_name: str | None = None
    company_sector: str | None = None
    company_size: str | None = None
    company_website: str | None = None
    company_location: str | None = None
    is_private: bool

    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PublicProfileResponse(BaseModel):
    """Perfil visto por otra persona. Correo y teléfono solo para contactos."""

    user_id: uuid.UUID
    first_name: str
    last_name: str
    profile_image_base64: str | None = None
    avatar_url: str | None = None

    university: str | None = None
    academic_level: str | None = None
    career: str | None = None
    academic_cycle: str | None = None
    bio: str | None = None
    portfolio_url: str | None = None
    skills: list[str] = []
    has_cv: bool = False

    headline: str | None = None
    account_type: str = "student"
    company_verified: bool = False
    company_name: str | None = None
    company_sector: str | None = None
    company_size: str | None = None
    company_website: str | None = None
    company_location: str | None = None
    followers_count: int = 0
    # Total; following_companies_count dice cuántos de esos son empresas.
    following_count: int = 0
    following_companies_count: int = 0
    is_following: bool = False
    follows_me: bool = False
    # Empresas: cuántas ofertas tienen abiertas.
    open_jobs_count: int = 0
    # Empresas: % de veces que respondieron en su plazo (None: aún no se sabe).
    response_rate: int | None = None
    # Permite que cualquiera le escriba (Privacidad).
    accepts_messages: bool = False
    # Experiencia, formación, certificaciones… (ver /profiles/me/entries).
    entries: list[dict[str, Any]] = []
    # Habilidades con cuántos contactos las validaron.
    skill_details: list[dict[str, Any]] = []
    # Insignias por ganar retos de empresas.
    badges: list[dict[str, Any]] = []
    # Su canción de hoy (ver /songs).
    song: dict[str, Any] | None = None

    email: str | None = None
    phone: str | None = None

    is_me: bool = False
    # Perfil privado visto por alguien que no es contacto: datos mínimos.
    is_private: bool = False
    limited: bool = False
    # none | pending_sent | pending_received | accepted
    contact_status: str = "none"
    contact_request_id: uuid.UUID | None = None


class CvLinkResponse(BaseModel):
    # Ruta relativa al servidor; vence en expires_in segundos.
    path: str
    file_name: str
    expires_in: int
