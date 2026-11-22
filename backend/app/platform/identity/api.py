"""Public authentication endpoints. All responses are generic where an account's existence
could otherwise be inferred."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.core.errors import Unauthenticated
from app.core.http import get_principal
from app.core.principal import Principal
from app.integrations.messaging import Messaging
from app.platform.identity import service
from app.platform.identity.public import COOKIE
from app.platform.identity.security import InvalidInput

router = APIRouter(prefix="/auth", tags=["auth"])
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_messaging(request: Request) -> Messaging:
    messaging: Messaging = request.app.state.messaging
    return messaging


MessagingDep = Annotated[Messaging, Depends(get_messaging)]


class OtpRequest(BaseModel):
    channel: Literal["email", "sms"]
    destination: str = Field(min_length=3, max_length=320)


class OtpRequested(BaseModel):
    challenge_id: uuid.UUID
    expires_in_minutes: int


class OtpVerify(BaseModel):
    challenge_id: uuid.UUID
    code: str = Field(pattern=r"^\s*\d{6}\s*$")


class SignupTicket(BaseModel):
    signup_ticket: str
    expires_in_minutes: int


class LoginIn(BaseModel):
    identifier: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class LoginOut(BaseModel):
    token: str
    user_id: uuid.UUID
    org_kind: str
    expires_at: str


class ResetRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=320)


class ResetConfirm(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(min_length=1, max_length=256)


class SessionOut(BaseModel):
    user_id: uuid.UUID
    org_id: uuid.UUID
    org_kind: str


def _bad_request(exc: InvalidInput) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


@router.post("/otp/request", response_model=OtpRequested, status_code=202)
def otp_request(body: OtpRequest, settings: SettingsDep, messaging: MessagingDep) -> OtpRequested:
    try:
        challenge = service.request_otp(
            settings, messaging, channel=body.channel, destination=body.destination
        )
    except InvalidInput as exc:
        raise _bad_request(exc) from exc
    if challenge is None:
        raise HTTPException(status_code=429, detail="Too many codes requested; try later")
    return OtpRequested(challenge_id=challenge, expires_in_minutes=settings.otp_ttl_minutes)


@router.post("/otp/verify", response_model=SignupTicket)
def otp_verify(body: OtpVerify, settings: SettingsDep) -> SignupTicket:
    status, ticket = service.verify_otp(settings, challenge_id=body.challenge_id, code=body.code)
    if status is service.OtpStatus.LOCKED:
        raise HTTPException(status_code=429, detail="Too many attempts; request a new code")
    if ticket is None:
        raise HTTPException(status_code=400, detail="Invalid or expired code")
    return SignupTicket(signup_ticket=ticket, expires_in_minutes=settings.signup_ticket_ttl_minutes)


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, request: Request, response: Response, settings: SettingsDep) -> LoginOut:
    result = service.login(
        settings,
        identifier=body.identifier,
        password=body.password,
        user_agent=request.headers.get("user-agent"),
    )
    if result is None:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    response.set_cookie(
        COOKIE,
        result.token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )
    return LoginOut(
        token=result.token,
        user_id=result.user_id,
        org_kind=result.org_kind.value,
        expires_at=result.expires_at.isoformat(),
    )


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    info = request.app.state.authenticator.session(request)
    if info is None:
        raise Unauthenticated()
    service.logout(info)
    response.delete_cookie(COOKIE, path="/")


@router.get("/session", response_model=SessionOut)
def current_session(principal: Annotated[Principal, Depends(get_principal)]) -> SessionOut:
    return SessionOut(
        user_id=principal.user_id, org_id=principal.org_id, org_kind=principal.org_kind.value
    )


@router.post("/password-reset/request", status_code=202)
def reset_request(
    body: ResetRequest, settings: SettingsDep, messaging: MessagingDep
) -> dict[str, str]:
    service.request_password_reset(settings, messaging, identifier=body.identifier)
    return {"status": "If the account exists, a reset link has been sent."}


@router.post("/password-reset/confirm", status_code=204)
def reset_confirm(body: ResetConfirm) -> None:
    try:
        ok = service.confirm_password_reset(token=body.token, new_password=body.new_password)
    except InvalidInput as exc:
        raise _bad_request(exc) from exc
    if not ok:
        raise HTTPException(status_code=400, detail="Invalid or expired link")
