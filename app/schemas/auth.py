from pydantic import BaseModel, EmailStr, Field


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class GoogleAuthRequest(BaseModel):
    id_token: str = Field(min_length=20, max_length=4096)
    accept_terms: bool = False


class GoogleAuthResponse(TokenResponse):
    is_new_user: bool


class HuaweiAuthRequest(BaseModel):
    id_token: str = Field(min_length=20, max_length=8192)
    accept_terms: bool = False
    # Solo si la cuenta Huawei no comparte un correo verificado (por ejemplo,
    # creada con número de teléfono): la persona lo escribe y se verifica
    # con código como en el registro normal.
    email: EmailStr | None = None


class HuaweiAuthResponse(TokenResponse):
    is_new_user: bool
    # La cuenta queda pendiente de verificar el correo escrito a mano.
    needs_email_verification: bool = False


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class TokenPayload(BaseModel):
    sub: str
    exp: int
    type: str
    jti: str | None = None
