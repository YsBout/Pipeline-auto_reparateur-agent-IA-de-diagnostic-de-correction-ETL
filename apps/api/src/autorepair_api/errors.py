"""Traduction des erreurs métier en réponses HTTP."""

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from autorepair_core import pipelines
from autorepair_core.llm import profiles as llm_profiles
from autorepair_core.tenancy import errors

_STATUS: dict[type[Exception], tuple[int, str]] = {
    llm_profiles.ProfileNameTakenError: (status.HTTP_409_CONFLICT, "nom de profil déjà utilisé"),
    llm_profiles.ProfileNotFoundError: (status.HTTP_404_NOT_FOUND, "profil LLM introuvable"),
    llm_profiles.ProfileError: (status.HTTP_422_UNPROCESSABLE_CONTENT, "configuration LLM refusée"),
    pipelines.PipelineExistsError: (status.HTTP_409_CONFLICT, "pipeline déjà enregistré"),
    pipelines.PipelineNotFoundError: (status.HTTP_404_NOT_FOUND, "pipeline introuvable"),
    pipelines.AutonomyNotAvailableError: (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "niveau d'autonomie pas encore disponible (0 ou 1)",
    ),
    errors.SlugTakenError: (status.HTTP_409_CONFLICT, "identifiant de tenant déjà utilisé"),
    errors.EmailTakenError: (status.HTTP_409_CONFLICT, "adresse e-mail déjà associée à un compte"),
    errors.RoleNotFoundError: (status.HTTP_404_NOT_FOUND, "rôle ou membre introuvable"),
    errors.RoleEscalationError: (
        status.HTTP_403_FORBIDDEN,
        "impossible d'attribuer un rôle plus puissant que le sien",
    ),
    errors.InvitationInvalidError: (status.HTTP_400_BAD_REQUEST, "invitation invalide ou expirée"),
    errors.LastOwnerError: (
        status.HTTP_409_CONFLICT,
        "le tenant doit garder un propriétaire actif : nommez d'abord un autre propriétaire",
    ),
    errors.SelfSuspensionError: (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "vous ne pouvez pas vous suspendre vous-même ; "
        "pour supprimer votre compte, passez par Sécurité du compte",
    ),
    errors.BuiltinRoleError: (status.HTTP_409_CONFLICT, "un rôle intégré ne se modifie pas"),
    errors.RoleInUseError: (
        status.HTTP_409_CONFLICT,
        "rôle encore attribué à un membre ou à une invitation",
    ),
    errors.RoleKeyTakenError: (status.HTTP_409_CONFLICT, "identifiant de rôle déjà utilisé"),
    errors.NameTakenError: (status.HTTP_409_CONFLICT, "nom déjà utilisé"),
    errors.ServiceAccountNotFoundError: (
        status.HTTP_404_NOT_FOUND,
        "compte de service introuvable",
    ),
}


async def _business_error(request: Request, exc: Exception) -> JSONResponse:
    code, detail = _STATUS.get(type(exc), (status.HTTP_400_BAD_REQUEST, "requête refusée"))
    if type(exc) is llm_profiles.ProfileError and str(exc):
        detail = f"{detail} : {exc}"
    return JSONResponse({"detail": detail}, status_code=code)


def register(app: FastAPI) -> None:
    app.add_exception_handler(errors.TenancyError, _business_error)
    app.add_exception_handler(pipelines.PipelineError, _business_error)
    app.add_exception_handler(llm_profiles.ProfileError, _business_error)
