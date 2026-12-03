"""Inicio de sesión con HUAWEI ID (teléfonos Huawei sin servicios de Google)."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.api.routes import auth as auth_routes
from app.core.config import settings
from app.services import huawei_auth_service as huawei
from app.services.huawei_auth_service import HuaweiIdentity

APP_ID = "112233445"
EMAIL = "luis.perez@mail.ues.edu.sv"
PASSWORD = "Connect2026!"


# =====================================================
# VALIDACIÓN DEL TOKEN
# =====================================================
@pytest.fixture(scope="module")
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def fake_huawei_keys(monkeypatch, rsa_key):
    class SigningKey:
        key = rsa_key.public_key()

    monkeypatch.setattr(
        huawei._jwks_client,
        "get_signing_key_from_jwt",
        lambda token: SigningKey(),
    )
    monkeypatch.setattr(settings, "huawei_client_ids", APP_ID)


def make_token(rsa_key, algorithm="RS256", **overrides) -> str:
    now = int(time.time())
    claims = {
        "iss": "https://accounts.huawei.com",
        "aud": APP_ID,
        "sub": "hw-sub-1",
        "iat": now,
        "exp": now + 600,
        "email": "Luis.Perez@Mail.UES.edu.sv",
        "email_verified": True,
        "given_name": "Luis",
        "family_name": "Pérez",
        "picture": "https://example.com/luis.jpg",
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, rsa_key, algorithm=algorithm)


@pytest.mark.usefixtures("fake_huawei_keys")
@pytest.mark.parametrize("algorithm", ["RS256", "PS256"])
async def test_token_valido_devuelve_identidad(rsa_key, algorithm):
    identity = await huawei.verify_huawei_id_token(make_token(rsa_key, algorithm))

    assert identity.sub == "hw-sub-1"
    assert identity.email == EMAIL
    assert (identity.given_name, identity.family_name) == ("Luis", "Pérez")


@pytest.mark.usefixtures("fake_huawei_keys")
async def test_correo_no_verificado_o_ausente_queda_vacio(rsa_key):
    unverified = await huawei.verify_huawei_id_token(
        make_token(rsa_key, email_verified=None)
    )
    assert unverified.email is None

    # Cuenta creada con teléfono: sin correo y con nombre enmascarado.
    phone = await huawei.verify_huawei_id_token(
        make_token(
            rsa_key,
            email=None,
            email_verified=None,
            given_name=None,
            family_name=None,
            display_name="150******01",
        )
    )
    assert phone.email is None
    assert phone.given_name == "Usuario"


@pytest.mark.usefixtures("fake_huawei_keys")
@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"aud": "otra-app"}, "inválido"),
        ({"exp": int(time.time()) - 3600}, "inválido"),
        ({"iss": "https://accounts.google.com"}, "Emisor"),
    ],
)
async def test_token_rechazado(rsa_key, overrides, message):
    with pytest.raises(huawei.HuaweiAuthError, match=message):
        await huawei.verify_huawei_id_token(make_token(rsa_key, **overrides))


async def test_sin_configurar(monkeypatch):
    monkeypatch.setattr(settings, "huawei_client_ids", "")

    with pytest.raises(huawei.HuaweiAuthError, match="configurado"):
        await huawei.verify_huawei_id_token("x" * 40)


# =====================================================
# RUTA /auth/huawei
# =====================================================
def fake_huawei(monkeypatch, identity: HuaweiIdentity):
    async def verify(token: str) -> HuaweiIdentity:
        return identity

    monkeypatch.setattr(auth_routes, "verify_huawei_id_token", verify)


def identity(email: str | None = EMAIL, sub: str = "hw-sub-1") -> HuaweiIdentity:
    return HuaweiIdentity(
        sub=sub,
        email=email,
        given_name="Luis",
        family_name="Pérez",
        picture=None,
    )


async def huawei_login(client, **extra):
    return await client.post("/auth/huawei", json={"id_token": "x" * 40, **extra})


async def me(client, token: str) -> dict:
    response = await client.get(
        "/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    return response.json()


async def test_crea_cuenta_verificada_y_luego_inicia_sesion(client, monkeypatch):
    fake_huawei(monkeypatch, identity())

    first = await huawei_login(client, accept_terms=True)
    assert first.status_code == 200, first.text
    assert first.json()["is_new_user"] is True
    assert first.json()["needs_email_verification"] is False

    user = await me(client, first.json()["access_token"])
    assert user["email"] == EMAIL
    assert user["is_verified"] is True
    assert user["has_password"] is False

    second = await huawei_login(client)
    assert second.json()["is_new_user"] is False
    assert (await me(client, second.json()["access_token"]))["id"] == user["id"]


async def test_vincula_cuenta_existente_por_correo_verificado(client, monkeypatch):
    await client.post(
        "/auth/register",
        json={
            "email": EMAIL,
            "password": PASSWORD,
            "first_name": "Luis",
            "last_name": "Pérez",
            "accept_terms": True,
        },
    )
    fake_huawei(monkeypatch, identity())

    response = await huawei_login(client)

    assert response.json()["is_new_user"] is False
    assert (await me(client, response.json()["access_token"]))["is_verified"] is True


async def test_sin_correo_pide_uno_y_manda_codigo(client, monkeypatch):
    sent = []
    monkeypatch.setattr(
        auth_routes,
        "send_verification_email",
        lambda recipient, code: sent.append((recipient, code)),
    )
    fake_huawei(monkeypatch, identity(email=None))

    missing = await huawei_login(client)
    assert missing.status_code == 428
    assert missing.json()["detail"] == "HUAWEI_EMAIL_REQUIRED"

    created = await huawei_login(client, email="Luis.Perez@Mail.UES.edu.sv")
    assert created.status_code == 200, created.text
    assert created.json()["needs_email_verification"] is True

    user = await me(client, created.json()["access_token"])
    assert user["email"] == EMAIL
    assert user["is_verified"] is False
    assert sent and sent[0][0] == EMAIL

    # La próxima vez entra directo por su HUAWEI ID, sin pedir correo.
    again = await huawei_login(client)
    assert again.status_code == 200
    assert again.json()["needs_email_verification"] is True


async def test_correo_escrito_de_otra_cuenta_no_se_vincula(client, monkeypatch):
    await client.post(
        "/auth/register",
        json={
            "email": EMAIL,
            "password": PASSWORD,
            "first_name": "Luis",
            "last_name": "Pérez",
            "accept_terms": True,
        },
    )
    fake_huawei(monkeypatch, identity(email=None, sub="hw-otro"))

    response = await huawei_login(client, email=EMAIL)

    assert response.status_code == 409
