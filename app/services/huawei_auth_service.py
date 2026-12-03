"""Validación del id_token de HUAWEI ID (Account Kit, OpenID Connect).

Los teléfonos Huawei sin servicios de Google no pueden usar "Continuar con
Google". Con HUAWEI ID la app obtiene un id_token firmado por Huawei y el
backend lo verifica con sus llaves públicas.

Datos tomados de https://oauth-login.cloud.huawei.com/.well-known/openid-configuration:
issuer "https://accounts.huawei.com", llaves en /oauth2/v3/certs, firmas
RS256 o PS256. El "aud" es el App ID de AppGallery Connect.

Una cuenta Huawei creada con número de teléfono puede no tener correo: en
ese caso la identidad llega sin email y quien llama decide qué hacer.
"""

from dataclasses import dataclass

import jwt
from jwt import PyJWKClient
from starlette.concurrency import run_in_threadpool

from app.core.config import settings


HUAWEI_CERTS_URL = "https://oauth-login.cloud.huawei.com/oauth2/v3/certs"
HUAWEI_ISSUER = "https://accounts.huawei.com"

_jwks_client = PyJWKClient(HUAWEI_CERTS_URL, cache_keys=True, lifespan=3600)


class HuaweiAuthError(Exception):
    pass


@dataclass(frozen=True)
class HuaweiIdentity:
    sub: str
    # Solo si Huawei lo marca como verificado; si no, None.
    email: str | None
    given_name: str
    family_name: str
    picture: str | None


def _decode(token: str) -> dict:
    audiences = settings.huawei_client_ids_list

    if not audiences:
        raise HuaweiAuthError("El inicio de sesión con HUAWEI ID no está configurado.")

    try:
        signing_key = _jwks_client.get_signing_key_from_jwt(token)

        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "PS256"],
            audience=audiences,
            issuer=HUAWEI_ISSUER,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            leeway=30,
        )
    except jwt.PyJWKClientError as exc:
        raise HuaweiAuthError("No se pudieron obtener las llaves de Huawei.") from exc
    except jwt.InvalidIssuerError as exc:
        raise HuaweiAuthError("Emisor del token inválido.") from exc
    except jwt.InvalidTokenError as exc:
        raise HuaweiAuthError("Token de Huawei inválido o vencido.") from exc


def _names(claims: dict, email: str | None) -> tuple[str, str]:
    given = str(claims.get("given_name") or "").strip()
    family = str(claims.get("family_name") or "").strip()
    if given:
        return given[:100], (family or "-")[:100]

    full = str(claims.get("name") or claims.get("display_name") or "").strip()
    # Huawei a veces usa como nombre un número enmascarado ("150******01").
    if not full or "*" in full:
        full = email.split("@")[0] if email else "Usuario"

    first, _, rest = full.partition(" ")
    return first[:100], (rest.strip() or "-")[:100]


async def verify_huawei_id_token(token: str) -> HuaweiIdentity:
    # PyJWKClient hace HTTP síncrono: se ejecuta fuera del event loop.
    claims = await run_in_threadpool(_decode, token)

    email = str(claims.get("email") or "").strip().lower() or None
    if claims.get("email_verified") not in (True, "true"):
        email = None

    given, family = _names(claims, email)

    return HuaweiIdentity(
        sub=str(claims["sub"]),
        email=email,
        given_name=given,
        family_name=family,
        picture=claims.get("picture") or None,
    )
