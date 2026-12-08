import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.services.people_service import COMPANY_NO_CONNECT, is_company
from app.core.rate_limit import rate_limit
from app.services.safety_service import blocked_ids_query, is_blocked
from app.api.dependencies import get_current_user
from app.db.session import get_db_session
from app.models.contact_request import ContactRequest
from app.models.notification import Notification
from app.models.profile import Profile
from app.models.user import User
from app.schemas.contact import (
    ContactRequestResponse,
    ContactUserResponse,
    ContactUserWithStatusResponse,
)

router = APIRouter(
    prefix="/contacts",
    tags=["Contacts"],
)


def _get_full_name(user: User) -> str:
    full_name = f"{user.first_name} {user.last_name}".strip()

    if full_name:
        return full_name

    return user.email


def _build_contact_user(
    user: User,
    contact_status: str | None = None,
    request_id: uuid.UUID | None = None,
) -> ContactUserWithStatusResponse:
    profile = user.profile

    return ContactUserWithStatusResponse(
        id=user.id,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        career=profile.career if profile else None,
        academic_cycle=profile.academic_cycle if profile else None,
        bio=profile.bio if profile else None,
        portfolio_url=profile.portfolio_url if profile else None,
        profile_image_base64=profile.profile_image_base64 if profile else None,
        account_type=user.account_type,
        company_name=profile.company_name if profile else None,
        contact_status=contact_status,
        request_id=request_id,
    )


async def _get_existing_request_between_users(
    session: AsyncSession,
    user_a_id: uuid.UUID,
    user_b_id: uuid.UUID,
) -> ContactRequest | None:
    result = await session.execute(
        select(ContactRequest)
        .where(
            or_(
                and_(
                    ContactRequest.requester_id == user_a_id,
                    ContactRequest.receiver_id == user_b_id,
                ),
                and_(
                    ContactRequest.requester_id == user_b_id,
                    ContactRequest.receiver_id == user_a_id,
                ),
            )
        )
        .options(
            joinedload(ContactRequest.requester).joinedload(User.profile),
            joinedload(ContactRequest.receiver).joinedload(User.profile),
        )
    )

    return result.scalar_one_or_none()


@router.get(
    "/users/search",
    response_model=list[ContactUserWithStatusResponse],
    summary="Buscar usuarios registrados",
)
async def search_users(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=20, ge=1, le=50),
    people_only: bool = Query(default=False, description="Sin empresas"),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ContactUserWithStatusResponse]:
    clean_query = q.strip().lower()

    stmt = (
        select(User)
        .outerjoin(Profile, Profile.user_id == User.id)
        .where(
            User.id != current_user.id,
            User.is_active.is_(True),
            User.id.not_in(blocked_ids_query(current_user.id)),
        )
        .options(joinedload(User.profile))
        .order_by(User.first_name, User.last_name)
        .limit(limit)
    )

    if people_only:
        stmt = stmt.where(User.account_type != "company")

    if clean_query:
        like_query = f"%{clean_query}%"

        # Nombre, carrera o universidad. El correo solo si se escribe
        # completo, para no permitir "adivinar" correos por partes.
        stmt = stmt.where(
            or_(
                User.first_name.ilike(like_query),
                User.last_name.ilike(like_query),
                (User.first_name + " " + User.last_name).ilike(like_query),
                Profile.career.ilike(like_query),
                Profile.university.ilike(like_query),
                User.email == clean_query,
            )
        )

    result = await session.execute(stmt)

    users = result.scalars().unique().all()

    response: list[ContactUserWithStatusResponse] = []

    for user in users:
        existing_request = await _get_existing_request_between_users(
            session=session,
            user_a_id=current_user.id,
            user_b_id=user.id,
        )

        contact_status = None
        request_id = None

        if existing_request is not None:
            contact_status = existing_request.status
            request_id = existing_request.id

        item = _build_contact_user(
            user=user,
            contact_status=contact_status,
            request_id=request_id,
        )

        # Privacidad: el correo solo para contactos; un perfil privado
        # tampoco muestra su descripción ni portafolio a desconocidos.
        if contact_status != "accepted":
            item.email = ""
            if user.profile is not None and user.profile.is_private:
                item.bio = None
                item.portfolio_url = None
                item.academic_cycle = None

        response.append(item)

    return response


@router.post(
    "/requests/{receiver_id}",
    response_model=ContactRequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Enviar solicitud de contacto",
    dependencies=[Depends(rate_limit("contact_request", 30, 3600))],
)
async def send_contact_request(
    receiver_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ContactRequestResponse:
    if receiver_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No puedes enviarte una solicitud a ti mismo.",
        )

    receiver_result = await session.execute(
        select(User).where(User.id == receiver_id).options(joinedload(User.profile))
    )
    receiver = receiver_result.scalar_one_or_none()

    if receiver is None or await is_blocked(session, current_user.id, receiver_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuario receptor no encontrado.",
        )

    if is_company(current_user) or is_company(receiver):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=COMPANY_NO_CONNECT,
        )

    existing_request = await _get_existing_request_between_users(
        session=session,
        user_a_id=current_user.id,
        user_b_id=receiver_id,
    )

    requester_name = _get_full_name(current_user)

    if existing_request is not None:
        if existing_request.status == "accepted":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Este usuario ya está en tus contactos.",
            )

        if existing_request.status == "pending":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ya existe una solicitud pendiente entre estos usuarios.",
            )

        if existing_request.status in ["rejected", "cancelled"]:
            if existing_request.requester_id != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="No puedes reactivar una solicitud creada por otro usuario.",
                )

            existing_request.status = "pending"

            notification = Notification(
                user_id=receiver_id,
                type="contact_request",
                title="Nueva solicitud de contacto",
                message=f"{requester_name} te envió una solicitud de contacto.",
                related_user_id=current_user.id,
                related_contact_request_id=existing_request.id,
                is_read=False,
            )

            session.add(notification)

            await session.commit()
            await session.refresh(existing_request)

            return ContactRequestResponse.model_validate(existing_request)

    contact_request = ContactRequest(
        requester_id=current_user.id,
        receiver_id=receiver_id,
        status="pending",
    )

    session.add(contact_request)

    await session.flush()

    notification = Notification(
        user_id=receiver_id,
        type="contact_request",
        title="Nueva solicitud de contacto",
        message=f"{requester_name} te envió una solicitud de contacto.",
        related_user_id=current_user.id,
        related_contact_request_id=contact_request.id,
        is_read=False,
    )

    session.add(notification)

    await session.commit()

    result = await session.execute(
        select(ContactRequest)
        .where(ContactRequest.id == contact_request.id)
        .options(
            joinedload(ContactRequest.requester).joinedload(User.profile),
            joinedload(ContactRequest.receiver).joinedload(User.profile),
        )
    )

    created_request = result.scalar_one()

    return ContactRequestResponse.model_validate(created_request)


@router.get(
    "/requests/incoming",
    response_model=list[ContactRequestResponse],
    summary="Ver solicitudes recibidas",
)
async def get_incoming_requests(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ContactRequestResponse]:
    result = await session.execute(
        select(ContactRequest)
        .where(
            ContactRequest.receiver_id == current_user.id,
            ContactRequest.status == "pending",
        )
        .options(
            joinedload(ContactRequest.requester).joinedload(User.profile),
            joinedload(ContactRequest.receiver).joinedload(User.profile),
        )
        .order_by(ContactRequest.created_at.desc())
    )

    return [
        ContactRequestResponse.model_validate(request)
        for request in result.scalars().unique().all()
    ]


@router.get(
    "/requests/outgoing",
    response_model=list[ContactRequestResponse],
    summary="Ver solicitudes enviadas",
)
async def get_outgoing_requests(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ContactRequestResponse]:
    result = await session.execute(
        select(ContactRequest)
        .where(
            ContactRequest.requester_id == current_user.id,
            ContactRequest.status == "pending",
        )
        .options(
            joinedload(ContactRequest.requester).joinedload(User.profile),
            joinedload(ContactRequest.receiver).joinedload(User.profile),
        )
        .order_by(ContactRequest.created_at.desc())
    )

    return [
        ContactRequestResponse.model_validate(request)
        for request in result.scalars().unique().all()
    ]


@router.post(
    "/requests/{request_id}/accept",
    response_model=ContactRequestResponse,
    summary="Aceptar solicitud de contacto",
)
async def accept_contact_request(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ContactRequestResponse:
    result = await session.execute(
        select(ContactRequest)
        .where(ContactRequest.id == request_id)
        .options(
            joinedload(ContactRequest.requester).joinedload(User.profile),
            joinedload(ContactRequest.receiver).joinedload(User.profile),
        )
    )

    contact_request = result.scalar_one_or_none()

    if contact_request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Solicitud no encontrada.",
        )

    if contact_request.receiver_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo el receptor puede aceptar esta solicitud.",
        )

    if contact_request.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Esta solicitud ya no está pendiente.",
        )

    # Por si alguno pasó a ser empresa después de enviar la solicitud.
    if is_company(contact_request.requester) or is_company(contact_request.receiver):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=COMPANY_NO_CONNECT,
        )

    contact_request.status = "accepted"

    receiver_name = _get_full_name(current_user)

    notification = Notification(
        user_id=contact_request.requester_id,
        type="contact_accepted",
        title="Solicitud aceptada",
        message=f"{receiver_name} aceptó tu solicitud de contacto.",
        related_user_id=current_user.id,
        related_contact_request_id=contact_request.id,
        is_read=False,
    )

    session.add(notification)

    await session.commit()
    await session.refresh(contact_request)

    return ContactRequestResponse.model_validate(contact_request)


@router.post(
    "/requests/{request_id}/reject",
    response_model=ContactRequestResponse,
    summary="Rechazar solicitud de contacto",
)
async def reject_contact_request(
    request_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ContactRequestResponse:
    result = await session.execute(
        select(ContactRequest)
        .where(ContactRequest.id == request_id)
        .options(
            joinedload(ContactRequest.requester).joinedload(User.profile),
            joinedload(ContactRequest.receiver).joinedload(User.profile),
        )
    )

    contact_request = result.scalar_one_or_none()

    if contact_request is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Solicitud no encontrada.",
        )

    if contact_request.receiver_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo el receptor puede rechazar esta solicitud.",
        )

    if contact_request.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Esta solicitud ya no está pendiente.",
        )

    contact_request.status = "rejected"

    await session.commit()
    await session.refresh(contact_request)

    return ContactRequestResponse.model_validate(contact_request)


@router.get(
    "",
    response_model=list[ContactUserResponse],
    summary="Ver mis contactos",
)
async def get_my_contacts(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ContactUserResponse]:
    result = await session.execute(
        select(ContactRequest)
        .where(
            or_(
                ContactRequest.requester_id == current_user.id,
                ContactRequest.receiver_id == current_user.id,
            ),
            ContactRequest.status == "accepted",
        )
        .options(
            joinedload(ContactRequest.requester).joinedload(User.profile),
            joinedload(ContactRequest.receiver).joinedload(User.profile),
        )
        .order_by(ContactRequest.updated_at.desc())
    )

    accepted_requests = result.scalars().unique().all()

    contacts: list[ContactUserResponse] = []

    for request in accepted_requests:
        contact_user = (
            request.receiver
            if request.requester_id == current_user.id
            else request.requester
        )

        profile = contact_user.profile

        contacts.append(
            ContactUserResponse(
                id=contact_user.id,
                email=contact_user.email,
                first_name=contact_user.first_name,
                last_name=contact_user.last_name,
                career=profile.career if profile else None,
                academic_cycle=profile.academic_cycle if profile else None,
                bio=profile.bio if profile else None,
                portfolio_url=profile.portfolio_url if profile else None,
                profile_image_base64=(
                    profile.profile_image_base64 if profile else None
                ),
            )
        )

    return contacts
