"""유튜브·인스타 연결(/api/social/youtube, /api/social/instagram)과 숏폼 올리기(/api/shortforms/{id}/uploads/youtube·instagram).

규칙은 docs/tasks/shortform-upload.md, 인스타는 docs/tasks/instagram-upload.md.
- 구글·메타 앱 값은 관리자만 넣고, 연결은 사용자마다 자기 것만 본다(주소에 사용자 번호가 없다). 숏폼은 주인만(남의 편은 보기도 403).
- 비밀값은 어떤 응답에도 넣지 않는다. 틀린 입력을 되돌려 보내는 FastAPI의 422에도 실리지 않게 앱 값은 직접 읽는다.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app import models
from app.auth import admin_user, current_user
from app.db import get_session
from app.social import accounts, instagram, uploads

router = APIRouter(prefix="/api")


class ConnectionOut(BaseModel):
    state: str  # none | connected | lost
    channel_title: str
    connected_at: datetime | None
    checked_at: datetime | None
    problem: str  # 연결할 수 없는 까닭(비면 할 수 있다)
    app_saved: bool
    can_edit_app: bool
    client_id: str  # 관리자에게만. Client secret은 보내지 않는다
    redirect_uri: str  # 구글에 적을 돌아올 주소(관리자에게만)
    public_origin: str


class InstagramOut(ConnectionOut):
    config_id: str  # 관리자에게만(client_id는 메타 앱 ID)
    expires_at: datetime | None  # 연결이 끝나는 날. 없으면 null


class ConnectOut(BaseModel):
    url: str


class DisconnectOut(ConnectionOut):
    revoked: bool  # False면 구글 쪽 권한이 거둬졌는지 확인하지 못했다


class InstagramDisconnectOut(InstagramOut):
    revoked: bool


class UploadText(BaseModel):
    version: int
    title: str = Field(max_length=uploads.KEEP_MAX)
    description: str = Field(max_length=uploads.KEEP_MAX)
    hashtags: str = Field(max_length=uploads.KEEP_MAX)
    synthetic: bool


class UploadStart(BaseModel):
    seen: str = Field(min_length=1, max_length=100)


# ---------- 연결 ----------

@router.get("/social/youtube", response_model=ConnectionOut)
def get_connection(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    return accounts.view(session, user)


async def _json(request: Request) -> dict | None:
    try:
        data = await request.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


async def _app_values(request: Request, _: models.User = Depends(admin_user)) -> tuple[str, str]:
    data = await _json(request)
    if data is None:
        raise HTTPException(422, "Client ID와 Client secret을 확인해 주세요")
    try:
        return accounts.clean_app(data.get("client_id"), data.get("client_secret"))
    except accounts.AccountError as exc:
        raise HTTPException(422, str(exc)) from None


@router.put("/social/youtube/app", response_model=ConnectionOut)
def save_app(values: tuple[str, str] = Depends(_app_values), session: Session = Depends(get_session),
             user: models.User = Depends(admin_user)) -> dict:
    try:
        accounts.save_app(session, *values)
    except accounts.AccountError as exc:
        raise HTTPException(409, str(exc)) from None
    return accounts.view(session, user)


@router.post("/social/youtube/connect", response_model=ConnectOut)
def connect(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    """구글 화면 주소를 돌려준다. 화면이 그 주소로 옮겨 간다."""
    try:
        return {"url": accounts.begin(session, user.id)}
    except accounts.AccountError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/social/youtube/callback", include_in_schema=False)
def callback(state: str = "", code: str = "", error: str = "", session: Session = Depends(get_session),
             user: models.User = Depends(current_user)) -> RedirectResponse:
    """구글이 사용자의 브라우저를 돌려보내는 곳. 결과 이름만 달고 계정 화면으로 보낸다."""
    result = accounts.finish(session, user.id, state, code, error)
    return RedirectResponse(f"/account?youtube={result}", status_code=303,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.delete("/social/youtube", response_model=DisconnectOut)
def disconnect(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    try:
        revoked = accounts.disconnect(session, user.id)
    except accounts.AccountError as exc:
        raise HTTPException(409, str(exc)) from None
    return {**accounts.view(session, user), "revoked": revoked}


# ---------- 인스타 연결 ----------

@router.get("/social/instagram", response_model=InstagramOut)
def get_instagram(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    return instagram.view(session, user)


async def _meta_values(request: Request, _: models.User = Depends(admin_user)) -> tuple[str, str, str]:
    data = await _json(request)
    if data is None:
        raise HTTPException(422, "앱 ID, 앱 시크릿, 구성 ID를 확인해 주세요")
    try:
        return instagram.clean_app(data.get("client_id"), data.get("client_secret"), data.get("config_id"))
    except accounts.AccountError as exc:
        raise HTTPException(422, str(exc)) from None


@router.put("/social/instagram/app", response_model=InstagramOut)
def save_meta_app(values: tuple[str, str, str] = Depends(_meta_values), session: Session = Depends(get_session),
                  user: models.User = Depends(admin_user)) -> dict:
    try:
        instagram.save_app(session, *values)
    except accounts.AccountError as exc:
        raise HTTPException(409, str(exc)) from None
    return instagram.view(session, user)


@router.post("/social/instagram/connect", response_model=ConnectOut)
def connect_instagram(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    """페이스북 화면 주소를 돌려준다. 화면이 그 주소로 옮겨 간다."""
    try:
        return {"url": instagram.begin(session, user.id)}
    except accounts.AccountError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/social/instagram/callback", include_in_schema=False)
def instagram_callback(state: str = "", code: str = "", error: str = "", session: Session = Depends(get_session),
                       user: models.User = Depends(current_user)) -> RedirectResponse:
    """페이스북이 사용자의 브라우저를 돌려보내는 곳. #instagram은 그 카드로 내려가고, 페이스북이 주소 끝에 붙이는 #_=_도 지운다."""
    result = instagram.finish(session, user.id, state, code, error)
    return RedirectResponse(f"/account?instagram={result}#instagram", status_code=303,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.delete("/social/instagram", response_model=InstagramDisconnectOut)
def disconnect_instagram(session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
    try:
        revoked = instagram.disconnect(session, user.id)
    except accounts.AccountError as exc:
        raise HTTPException(409, str(exc)) from None
    return {**instagram.view(session, user), "revoked": revoked}


# ---------- 올리기 ----------

def _mine(shortform_id: int, session: Session, user: models.User, *, lock: bool = False) -> models.Shortform:
    sf = session.get(models.Shortform, shortform_id, with_for_update=lock, populate_existing=lock)
    if sf is None:
        raise HTTPException(404, "숏폼을 찾을 수 없어요")
    if sf.owner_id != user.id:
        raise HTTPException(403, "다른 사람 숏폼은 올릴 수 없어요")
    return sf


def _upload_routes(platform: str) -> None:
    """올릴 곳마다 같은 주소 다섯을 만든다(/uploads/youtube, /uploads/instagram)."""
    base = f"/shortforms/{{shortform_id}}/uploads/{platform}"

    @router.get(base)
    def get_upload(shortform_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
        return uploads.view(session, _mine(shortform_id, session, user), user, platform)

    @router.put(base)
    def save_upload(shortform_id: int, data: UploadText, session: Session = Depends(get_session),
                    user: models.User = Depends(current_user)) -> dict:
        """올릴 글 저장. 한도를 넘겨도 저장은 한다(올릴 수는 없다)."""
        sf = _mine(shortform_id, session, user)
        try:
            uploads.save(session, sf, data.version, title=data.title, text=data.description, hashtags=data.hashtags,
                         synthetic=data.synthetic, platform=platform)
        except uploads.UploadError as exc:
            raise HTTPException(409, str(exc)) from None
        return uploads.view(session, sf, user, platform)

    @router.get(base + "/preview")
    def preview_upload(shortform_id: int, session: Session = Depends(get_session),
                       user: models.User = Depends(current_user)) -> dict:
        """[올리기 전에 확인]: 보낼 그대로. 올릴 수 없으면 409와 까닭."""
        try:
            return uploads.preview(session, _mine(shortform_id, session, user), user, platform)
        except uploads.UploadError as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post(base + "/start")
    def start_upload(shortform_id: int, data: UploadStart, session: Session = Depends(get_session),
                     user: models.User = Depends(current_user)) -> dict:
        """[○○에 공개로 올리기]. 새 올리기를 줄에 세우는 길은 이것뿐이다."""
        sf = _mine(shortform_id, session, user, lock=True)
        try:
            uploads.start(session, sf, user, data.seen, platform)
        except uploads.UploadError as exc:
            raise HTTPException(409, str(exc)) from None
        return uploads.view(session, sf, user, platform)

    @router.post(base + "/check")
    def check_upload(shortform_id: int, session: Session = Depends(get_session), user: models.User = Depends(current_user)) -> dict:
        """[다시 확인하기]: 올린 곳에서 읽기만 한다."""
        sf = _mine(shortform_id, session, user)
        try:
            uploads.look_again(session, sf, user, platform)
        except uploads.UploadError as exc:
            raise HTTPException(409, str(exc)) from None
        return uploads.view(session, sf, user, platform)


for _platform in uploads.PLACES:
    _upload_routes(_platform)
