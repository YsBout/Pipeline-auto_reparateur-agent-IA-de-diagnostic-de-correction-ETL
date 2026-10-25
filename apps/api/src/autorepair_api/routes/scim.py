"""API SCIM 2.0 du tenant (F-02) : provisionnement des membres par l'annuaire de l'entreprise.

Authentification par le jeton SCIM du tenant (`Bearer`), émis dans l'administration. Seule la
ressource User est prise en charge : adresse de connexion (`userName`), nom affiché,
identifiant externe et état actif. Réponses au format `application/scim+json`.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from autorepair_api.deps import DbDep
from autorepair_core.tenancy import scim
from autorepair_core.tenancy.scim import ScimConflictError, ScimError, ScimUser

router = APIRouter(prefix="/scim/v2", tags=["SCIM"])
_bearer = HTTPBearer(auto_error=False)

USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
MEDIA_TYPE = "application/scim+json"
MAX_COUNT = 200


class ScimHttpError(Exception):
    def __init__(self, status: int, detail: str, scim_type: str | None = None) -> None:
        self.status, self.detail, self.scim_type = status, detail, scim_type


def scim_error_response(exc: ScimHttpError) -> JSONResponse:
    body: dict[str, Any] = {
        "schemas": [ERROR_SCHEMA],
        "status": str(exc.status),
        "detail": exc.detail,
    }
    if exc.scim_type:
        body["scimType"] = exc.scim_type
    return JSONResponse(body, status_code=exc.status, media_type=MEDIA_TYPE)


async def scim_tenant(
    db: DbDep, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> UUID:
    tenant_id = await scim.tenant_for_token(db, credentials.credentials if credentials else None)
    if tenant_id is None:
        raise ScimHttpError(401, "jeton SCIM invalide")
    return tenant_id


ScimTenant = Annotated[UUID, Depends(scim_tenant)]


def _resource(user: ScimUser, request: Request) -> dict[str, Any]:
    location = str(request.url_for("scim_get_user", scim_id=str(user.id)))
    resource: dict[str, Any] = {
        "schemas": [USER_SCHEMA],
        "id": str(user.id),
        "userName": user.user_name,
        "active": user.active,
        "emails": [{"value": user.user_name, "primary": True, "type": "work"}],
        "meta": {
            "resourceType": "User",
            "created": user.created_at.isoformat(),
            "lastModified": user.updated_at.isoformat(),
            "location": location,
        },
    }
    if user.external_id:
        resource["externalId"] = user.external_id
    if user.display_name:
        resource["displayName"] = user.display_name
    return resource


def _json(body: dict[str, Any], status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, media_type=MEDIA_TYPE)


def _fields(body: dict[str, Any]) -> dict[str, Any]:
    """Champs SCIM utiles : adresse (userName, sinon e-mail principal), nom, état."""
    user_name = body.get("userName")
    if not user_name:
        emails = body.get("emails") or []
        primary = next((e for e in emails if e.get("primary")), emails[0] if emails else {})
        user_name = primary.get("value")
    name = body.get("name") or {}
    display = body.get("displayName") or " ".join(
        part for part in (name.get("givenName"), name.get("familyName")) if part
    )
    return {
        "user_name": str(user_name) if user_name else None,
        "external_id": body.get("externalId"),
        "display_name": display or None,
        "active": body.get("active"),
    }


def _active(value: Any) -> bool:
    # Certains annuaires envoient « False » sous forme de texte.
    return value if isinstance(value, bool) else str(value).lower() == "true"


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise ScimHttpError(404, "utilisateur introuvable") from exc


@router.get("/ServiceProviderConfig")
async def service_provider_config(tenant_id: ScimTenant) -> JSONResponse:
    return _json(
        {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
            "patch": {"supported": True},
            "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
            "filter": {"supported": True, "maxResults": MAX_COUNT},
            "changePassword": {"supported": False},
            "sort": {"supported": False},
            "etag": {"supported": False},
            "authenticationSchemes": [
                {"type": "oauthbearertoken", "name": "Jeton SCIM", "primary": True}
            ],
        }
    )


@router.get("/ResourceTypes")
async def resource_types(tenant_id: ScimTenant) -> JSONResponse:
    user = {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ResourceType"],
        "id": "User",
        "name": "User",
        "endpoint": "/Users",
        "schema": USER_SCHEMA,
    }
    return _json({"schemas": [LIST_SCHEMA], "totalResults": 1, "Resources": [user]})


@router.get("/Users")
async def list_users(
    tenant_id: ScimTenant,
    db: DbDep,
    request: Request,
    filter: str | None = None,
    startIndex: int = 1,
    count: int = 100,
) -> JSONResponse:
    user_name = None
    if filter:
        # Seul filtre utile aux annuaires : `userName eq "adresse"`.
        parts = filter.split(" ", 2)
        if len(parts) != 3 or parts[0].lower() != "username" or parts[1].lower() != "eq":
            raise ScimHttpError(400, "filtre non pris en charge", "invalidFilter")
        user_name = parts[2].strip().strip('"')
    count = max(0, min(count, MAX_COUNT))
    total, users = await scim.list_users(db, tenant_id, user_name, max(startIndex, 1), count)
    return _json(
        {
            "schemas": [LIST_SCHEMA],
            "totalResults": total,
            "startIndex": max(startIndex, 1),
            "itemsPerPage": len(users),
            "Resources": [_resource(u, request) for u in users],
        }
    )


@router.post("/Users")
async def create_user(tenant_id: ScimTenant, db: DbDep, request: Request) -> JSONResponse:
    fields = _fields(await request.json())
    if not fields["user_name"]:
        raise ScimHttpError(400, "userName obligatoire", "invalidValue")
    try:
        user = await scim.create_user(
            db, tenant_id, user_name=fields["user_name"], external_id=fields["external_id"],
            display_name=fields["display_name"],
            active=True if fields["active"] is None else _active(fields["active"]),
        )  # fmt: skip
    except ScimConflictError as exc:
        raise ScimHttpError(409, "utilisateur déjà provisionné", "uniqueness") from exc
    except ScimError as exc:
        raise ScimHttpError(400, str(exc), "invalidValue") from exc
    return _json(_resource(user, request), 201)


@router.get("/Users/{scim_id}", name="scim_get_user")
async def get_user(
    scim_id: str, tenant_id: ScimTenant, db: DbDep, request: Request
) -> JSONResponse:
    user = await scim.get_user(db, tenant_id, _uuid(scim_id))
    if user is None:
        raise ScimHttpError(404, "utilisateur introuvable")
    return _json(_resource(user, request))


@router.put("/Users/{scim_id}")
async def replace_user(
    scim_id: str, tenant_id: ScimTenant, db: DbDep, request: Request
) -> JSONResponse:
    fields = _fields(await request.json())
    try:
        user = await scim.update_user(
            db, tenant_id, _uuid(scim_id), user_name=fields["user_name"],
            external_id=fields["external_id"], display_name=fields["display_name"],
            active=True if fields["active"] is None else _active(fields["active"]),
        )  # fmt: skip
    except ScimConflictError as exc:
        raise ScimHttpError(409, "adresse déjà provisionnée", "uniqueness") from exc
    if user is None:
        raise ScimHttpError(404, "utilisateur introuvable")
    return _json(_resource(user, request))


@router.patch("/Users/{scim_id}")
async def patch_user(
    scim_id: str, tenant_id: ScimTenant, db: DbDep, request: Request
) -> JSONResponse:
    """Opérations `replace` (et `add`) sur `active`, `userName`, `displayName`, `externalId` ;
    avec ou sans chemin, comme les envoient Entra ID et Okta."""
    body = await request.json()
    changes: dict[str, Any] = {}
    for operation in body.get("Operations") or []:
        op = str(operation.get("op", "")).lower()
        if op not in {"replace", "add"}:
            raise ScimHttpError(400, f"opération non prise en charge : {op}", "invalidSyntax")
        path, value = operation.get("path"), operation.get("value")
        values = value if path is None and isinstance(value, dict) else {str(path): value}
        for key, item in values.items():
            key = key.lower()
            if key == "active":
                changes["active"] = _active(item)
            elif key == "username":
                changes["user_name"] = str(item)
            elif key == "displayname":
                changes["display_name"] = str(item)
            elif key == "externalid":
                changes["external_id"] = str(item)
    try:
        user = await scim.update_user(db, tenant_id, _uuid(scim_id), **changes)
    except ScimConflictError as exc:
        raise ScimHttpError(409, "adresse déjà provisionnée", "uniqueness") from exc
    if user is None:
        raise ScimHttpError(404, "utilisateur introuvable")
    return _json(_resource(user, request))


@router.delete("/Users/{scim_id}", status_code=204)
async def delete_user(scim_id: str, tenant_id: ScimTenant, db: DbDep) -> Response:
    if not await scim.delete_user(db, tenant_id, _uuid(scim_id)):
        raise ScimHttpError(404, "utilisateur introuvable")
    return Response(status_code=204)
