"""Traduction des erreurs métier en réponses HTTP."""

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from autorepair_core.tenancy import errors

_STATUS: dict[type[Exception], tuple[int, str]] = {
    errors.SlugTakenError: (status.HTTP_409_CONFLICT, "identifiant de tenant déjà utilisé"),
    errors.EmailTakenError: (status.HTTP_409_CONFLICT, "adresse e-mail déjà associée à un compte"),
    errors.RoleNotFoundError: (status.HTTP_404_NOT_FOUND, "rôle ou membre introuvable"),
    errors.RoleEscalationError: (
        status.HTTP_403_FORBIDDEN,
        "impossible d'attribuer un rôle plus puissant que le sien",
    ),
    errors.InvitationInvalidError: (status.HTTP_400_BAD_REQUEST, "invitation invalide ou expirée"),
    errors.LastOwnerError: (status.HTTP_409_CONFLICT, "le tenant doit garder un propriétaire"),
}


async def _tenancy_error(request: Request, exc: Exception) -> JSONResponse:
    code, detail = _STATUS.get(type(exc), (status.HTTP_400_BAD_REQUEST, "requête refusée"))
    return JSONResponse({"detail": detail}, status_code=code)


def register(app: FastAPI) -> None:
    app.add_exception_handler(errors.TenancyError, _tenancy_error)
