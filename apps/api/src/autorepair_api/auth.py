"""Vérification des jetons d'accès émis par Supabase Auth."""

import logging
from dataclasses import dataclass
from uuid import UUID

import httpx
import jwt

from autorepair_core import Settings

_ASYMMETRIC = ["ES256", "RS256", "EdDSA"]
# Méthodes de connexion (`amr`) qui passent par le fournisseur d'identité du client.
SSO_METHODS = frozenset({"sso/saml", "oauth"})

logger = logging.getLogger(__name__)


class InvalidTokenError(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    user_id: UUID
    email: str
    # Date d'émission du jeton : les actions sensibles exigent une authentification récente.
    issued_at: int = 0
    # Niveau d'assurance (aal2 : double authentification validée) et méthodes de connexion.
    aal: str = "aal1"
    methods: frozenset[str] = frozenset()

    @property
    def sso(self) -> bool:
        """Connexion par le fournisseur d'identité de l'entreprise (SAML ou OIDC)."""
        return bool(self.methods & SSO_METHODS)


class TokenVerifier:
    def __init__(self, settings: Settings) -> None:
        self._audience = settings.supabase_jwt_audience
        self._secret = (
            settings.supabase_jwt_secret.get_secret_value()
            if settings.supabase_jwt_secret
            else None
        )
        self._jwks = jwt.PyJWKClient(settings.supabase_jwks_url, cache_keys=True, lifespan=600)

    def verify(self, token: str) -> Identity:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") == "HS256":
                if self._secret is None:
                    raise InvalidTokenError("algorithme non accepté")
                key: object = self._secret
                algorithms = ["HS256"]
            else:
                key = self._jwks.get_signing_key_from_jwt(token).key
                algorithms = _ASYMMETRIC
            claims = jwt.decode(
                token,
                key,  # type: ignore[arg-type]
                algorithms=algorithms,
                audience=self._audience,
                options={"require": ["exp", "sub"]},
            )
        except (jwt.PyJWTError, KeyError) as exc:
            raise InvalidTokenError(str(exc)) from exc

        # Les jetons anonymes (role = anon) n'identifient personne.
        if claims.get("role") != "authenticated" or not claims.get("email"):
            raise InvalidTokenError("jeton sans utilisateur authentifié")
        try:
            return Identity(
                user_id=UUID(claims["sub"]),
                email=str(claims["email"]).lower(),
                issued_at=int(claims.get("iat", 0)),
                aal=str(claims.get("aal") or "aal1"),
                methods=frozenset(
                    str(entry.get("method"))
                    for entry in claims.get("amr") or []
                    if isinstance(entry, dict) and entry.get("method")
                ),
            )
        except ValueError as exc:
            raise InvalidTokenError("identifiant d'utilisateur invalide") from exc


async def delete_auth_identity(
    settings: Settings, user_id: UUID, transport: httpx.AsyncBaseTransport | None = None
) -> bool:
    """Efface l'identité de connexion dans Supabase Auth (API d'administration, clé de service).
    Renvoie False si la clé de service n'est pas configurée ou si l'appel échoue : les données
    de l'application sont déjà effacées et une reconnexion ne retrouverait qu'un compte vide."""
    if settings.supabase_service_role_key is None:
        return False
    key = settings.supabase_service_role_key.get_secret_value()
    url = f"{settings.supabase_url.rstrip('/')}/auth/v1/admin/users/{user_id}"
    try:
        async with httpx.AsyncClient(transport=transport, timeout=10) as client:
            response = await client.delete(
                url, headers={"apikey": key, "Authorization": f"Bearer {key}"}
            )
    except httpx.HTTPError:
        logger.warning("suppression de l'identité %s : Supabase Auth injoignable", user_id)
        return False
    if response.status_code not in (200, 204, 404):
        logger.warning(
            "suppression de l'identité %s refusée par Supabase Auth (%s)",
            user_id,
            response.status_code,
        )
        return False
    return True
