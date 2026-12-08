"""Mi canción de hoy: dura 24 horas y los amigos reaccionan.

Solo se guardan los datos de la canción (del catálogo de Apple Music); no
hay audio: se escucha en la app de música de cada quien.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.dependencies import get_current_user
from app.core.rate_limit import rate_limit
from app.db.session import get_db_session
from app.models.notification import Notification
from app.models.profile import Profile
from app.models.social import Follow
from app.models.song import DailySong, SongReaction
from app.models.user import User
from app.services.people_service import is_company
from app.services.publication_service import get_accepted_contact_ids
from app.services.safety_service import blocked_ids

router = APIRouter(prefix="/songs", tags=["Songs"])

LASTS = timedelta(hours=24)
Emoji = Literal["🔥", "😍", "😭", "💃", "😂"]


# =====================================================
# ESQUEMAS
# =====================================================
def _check_url(value: str, hosts: tuple[str, ...]) -> str:
    """Solo enlaces del catálogo: nadie puede colar otra página o imagen."""
    parts = urlsplit(value)
    host = parts.hostname or ""
    if (
        parts.scheme != "https"
        or parts.username is not None
        or not any(host == h or host.endswith(f".{h}") for h in hosts)
    ):
        raise ValueError("Elige una canción de la lista.")
    return value


class SongIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    artist: str = Field(min_length=1, max_length=200)
    artwork_url: str | None = Field(default=None, max_length=500)
    apple_url: str = Field(max_length=500)
    note: str | None = Field(default=None, max_length=80)

    @field_validator("title", "artist", "note", mode="before")
    @classmethod
    def _clean(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("artwork_url")
    @classmethod
    def _artwork(cls, value: str | None) -> str | None:
        return _check_url(value, ("mzstatic.com",)) if value else None

    @field_validator("apple_url")
    @classmethod
    def _apple(cls, value: str) -> str:
        return _check_url(value, ("music.apple.com", "itunes.apple.com"))


class ReactionIn(BaseModel):
    emoji: Emoji


class ReactorOut(BaseModel):
    id: uuid.UUID
    name: str
    photo: str | None = None
    emoji: str


class SongOut(BaseModel):
    user_id: uuid.UUID
    name: str
    photo: str | None = None
    is_me: bool
    title: str
    artist: str
    artwork_url: str | None = None
    apple_url: str
    note: str | None = None
    created_at: datetime
    # {"🔥": 3}
    reactions: dict[str, int] = {}
    my_reaction: str | None = None
    # Quiénes reaccionaron: solo lo ve el dueño.
    reactors: list[ReactorOut] = []


# =====================================================
# CONSULTAS
# =====================================================
def _name(user: User) -> str:
    return f"{user.first_name} {user.last_name}".strip()


def _photo(user: User) -> str | None:
    profile = user.profile
    return (profile.profile_image_base64 or profile.avatar_url) if profile else None


async def _songs(
    session: AsyncSession, viewer: User, owner_ids: list[uuid.UUID]
) -> list[SongOut]:
    """Canciones vigentes de esas personas, con sus reacciones."""
    blocked = await blocked_ids(session, viewer.id)
    rows = (
        await session.execute(
            select(DailySong, User)
            .join(User, User.id == DailySong.user_id)
            .options(selectinload(User.profile))
            .where(
                DailySong.user_id.in_(set(owner_ids) - blocked),
                DailySong.created_at > datetime.now(UTC) - LASTS,
                User.is_active.is_(True),
                User.account_type != "company",
            )
            .order_by(DailySong.created_at.desc())
        )
    ).all()
    if not rows:
        return []

    reactions: dict[uuid.UUID, list[tuple[SongReaction, User]]] = {}
    for reaction, user in (
        await session.execute(
            select(SongReaction, User)
            .join(User, User.id == SongReaction.user_id)
            .options(selectinload(User.profile))
            .where(
                SongReaction.owner_id.in_([song.user_id for song, _ in rows]),
                SongReaction.user_id.not_in(blocked or [uuid.uuid4()]),
                User.is_active.is_(True),
            )
        )
    ).all():
        reactions.setdefault(reaction.owner_id, []).append((reaction, user))

    result = []
    for song, owner in rows:
        is_me = owner.id == viewer.id
        received = reactions.get(owner.id, [])
        counts: dict[str, int] = {}
        for reaction, _ in received:
            counts[reaction.emoji] = counts.get(reaction.emoji, 0) + 1
        result.append(
            SongOut(
                user_id=owner.id,
                name=_name(owner),
                photo=_photo(owner),
                is_me=is_me,
                title=song.title,
                artist=song.artist,
                artwork_url=song.artwork_url,
                apple_url=song.apple_url,
                note=song.note,
                created_at=song.created_at,
                reactions=counts,
                my_reaction=next(
                    (r.emoji for r, user in received if user.id == viewer.id), None
                ),
                reactors=[
                    ReactorOut(
                        id=user.id,
                        name=_name(user),
                        photo=_photo(user),
                        emoji=reaction.emoji,
                    )
                    for reaction, user in received
                ]
                if is_me
                else [],
            )
        )
    return result


async def _can_see(session: AsyncSession, viewer: User, owner_id: uuid.UUID) -> bool:
    if owner_id == viewer.id:
        return True
    private = (
        await session.execute(
            select(Profile.is_private).where(Profile.user_id == owner_id)
        )
    ).scalar_one_or_none()
    return not private or owner_id in await get_accepted_contact_ids(session, viewer.id)


async def song_of(
    session: AsyncSession, viewer: User, owner_id: uuid.UUID
) -> SongOut | None:
    """La canción de alguien, si está vigente y la puedo ver."""
    if not await _can_see(session, viewer, owner_id):
        return None
    songs = await _songs(session, viewer, [owner_id])
    return songs[0] if songs else None


# =====================================================
# RUTAS
# =====================================================
@router.get("", response_model=list[SongOut], summary="Qué suena hoy")
async def list_songs(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[SongOut]:
    followed = (
        await session.execute(
            select(Follow.followed_id)
            .join(Profile, Profile.user_id == Follow.followed_id)
            .where(Follow.follower_id == current_user.id, Profile.is_private.is_(False))
        )
    ).scalars()
    songs = await _songs(
        session,
        current_user,
        [
            current_user.id,
            *await get_accepted_contact_ids(session, current_user.id),
            *followed,
        ],
    )
    # La mía primero; las demás, de la más nueva a la más vieja.
    return sorted(songs, key=lambda song: not song.is_me)


@router.put(
    "/me",
    response_model=SongOut,
    summary="Poner mi canción de hoy",
    dependencies=[Depends(rate_limit("song", 30, 3600))],
)
async def set_song(
    data: SongIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> SongOut:
    if is_company(current_user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Las empresas no ponen canción del día."
        )
    values = {
        **data.model_dump(),
        "note": data.note or None,
        "created_at": datetime.now(UTC),
    }
    await session.execute(
        delete(SongReaction).where(SongReaction.owner_id == current_user.id)
    )
    await session.execute(
        insert(DailySong)
        .values(user_id=current_user.id, **values)
        .on_conflict_do_update(index_elements=["user_id"], set_=values)
    )
    await session.commit()
    return (await _songs(session, current_user, [current_user.id]))[0]


@router.delete(
    "/me", status_code=status.HTTP_204_NO_CONTENT, summary="Quitar mi canción"
)
async def remove_song(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await session.execute(delete(DailySong).where(DailySong.user_id == current_user.id))
    await session.commit()


@router.put(
    "/{owner_id}/reaction",
    response_model=SongOut,
    summary="Reaccionar",
    dependencies=[Depends(rate_limit("song_reaction", 120, 3600))],
)
async def react(
    owner_id: uuid.UUID,
    data: ReactionIn,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> SongOut:
    if owner_id == current_user.id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "No puedes reaccionar a tu propia canción."
        )
    song = await song_of(session, current_user, owner_id)
    if song is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Esta canción ya no está disponible."
        )
    await session.execute(
        insert(SongReaction)
        .values(owner_id=owner_id, user_id=current_user.id, emoji=data.emoji)
        .on_conflict_do_update(
            index_elements=["owner_id", "user_id"], set_={"emoji": data.emoji}
        )
    )

    # Un solo aviso por persona y canción, aunque cambie o quite la reacción.
    already = await session.execute(
        select(Notification.id)
        .where(
            Notification.user_id == owner_id,
            Notification.type == "song",
            Notification.related_user_id == current_user.id,
            Notification.created_at >= song.created_at,
        )
        .limit(1)
    )
    if already.first() is None:
        session.add(
            Notification(
                user_id=owner_id,
                type="song",
                title="Tu canción de hoy",
                message=f"{_name(current_user)} reaccionó {data.emoji} a "
                f"«{song.title}».",
                related_user_id=current_user.id,
                is_read=False,
            )
        )
    await session.commit()
    return await _again(session, current_user, owner_id)


@router.delete(
    "/{owner_id}/reaction", response_model=SongOut, summary="Quitar mi reacción"
)
async def unreact(
    owner_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> SongOut:
    await session.execute(
        delete(SongReaction).where(
            SongReaction.owner_id == owner_id,
            SongReaction.user_id == current_user.id,
        )
    )
    await session.commit()
    return await _again(session, current_user, owner_id)


async def _again(session: AsyncSession, viewer: User, owner_id: uuid.UUID) -> SongOut:
    song = await song_of(session, viewer, owner_id)
    if song is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Esta canción ya no está disponible."
        )
    return song
