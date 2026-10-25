"""Configuration lue depuis l'environnement (fichier `.env` en développement)."""

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    """Les trois environnements du chapitre 10 du cahier des charges."""

    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Environment = Environment.DEVELOPMENT
    log_level: str = "INFO"

    # Supabase : PostgreSQL (RLS, pgvector), Auth, Storage.
    # L'application se connecte avec le rôle `autorepair_app`, soumis à la RLS.
    database_url: str = "postgresql://autorepair_app:autorepair_app@127.0.0.1:54322/postgres"
    supabase_url: str = "http://127.0.0.1:54321"
    supabase_anon_key: SecretStr | None = None
    supabase_service_role_key: SecretStr | None = None
    # Vérification des jetons Supabase Auth : clés publiques (JWKS) par défaut ;
    # secret partagé HS256 seulement s'il est fourni (projets anciens, tests).
    supabase_jwt_secret: SecretStr | None = None
    supabase_jwt_audience: str = "authenticated"

    # Inngest : en développement, le serveur local tourne sans clés.
    inngest_dev: bool = True
    inngest_base_url: str = "http://127.0.0.1:8288"
    inngest_event_key: SecretStr | None = None
    inngest_signing_key: SecretStr | None = None

    # Clé maître du chiffrement des secrets : locale (32 octets en base64) hors production, ou
    # AWS KMS (obligatoire en production). Droits IAM : kms:Encrypt et kms:Decrypt sur la clé.
    kms_provider: Literal["local", "aws"] = "local"
    secrets_master_key: SecretStr | None = None
    aws_kms_key_id: str | None = None
    aws_region: str = "eu-west-3"
    aws_access_key_id: str | None = None
    aws_secret_access_key: SecretStr | None = None
    aws_session_token: SecretStr | None = None

    # Sandbox d'exécution des correctifs (chapitre 6) : E2B en production.
    sandbox_provider: Literal["local", "e2b"] = "local"
    e2b_api_key: SecretStr | None = None
    e2b_template: str = "autorepair-sandbox"

    # Application GitHub (F-06) : installée par le client sur le seul dépôt du pipeline.
    github_app_id: str | None = None
    github_app_slug: str | None = None
    github_app_private_key: SecretStr | None = None
    github_client_id: str | None = None
    github_client_secret: SecretStr | None = None
    github_api_url: str = "https://api.github.com"
    github_url: str = "https://github.com"
    github_webhook_secret: SecretStr | None = None
    # Signature du paramètre `state` des retours d'installation (généré par `make setup`).
    app_signing_secret: SecretStr | None = None

    # E-mail transactionnel (Resend) et adresse de l'interface pour les liens des notifications.
    email_api_key: SecretStr | None = None
    email_from: str | None = None
    app_url: str = "http://localhost:3000"

    # Développement : dossier contenant les dépôts locaux des pipelines (en attendant F-06).
    dev_workspaces_dir: str | None = None
    # Développement : PostgreSQL local en superutilisateur, pour préparer la base « client »
    # de la démonstration (bouton « Lancer une démo », scripts/simulate.py). Ignoré ailleurs.
    demo_admin_database_url: str | None = None

    # Limites de débit de l'API, en requêtes par minute (0 = désactivée).
    rate_limit_user_per_minute: int = 300
    rate_limit_key_per_minute: int = 600
    rate_limit_tenant_per_minute: int = 3000
    rate_limit_window_seconds: int = 60

    # Copie WORM du journal d'audit (F-33) : aucune, dossier local (développement) ou S3
    # compatible avec Object Lock.
    audit_archive: Literal["none", "local", "s3"] = "none"
    audit_archive_dir: str = ".audit-archive"
    audit_archive_s3_endpoint: str | None = None
    audit_archive_s3_bucket: str | None = None
    audit_archive_s3_region: str = "eu-west-3"
    audit_archive_s3_access_key: SecretStr | None = None
    audit_archive_s3_secret_key: SecretStr | None = None

    # Origines autorisées à appeler l'API (interface web).
    cors_origins: list[str] = ["http://localhost:3000"]

    # Observabilité (chapitre 11), facultative en développement. Version déployée, reprise
    # par Sentry pour situer une erreur.
    app_release: str | None = None
    sentry_dsn: SecretStr | None = None
    # Part des requêtes tracées pour la performance ; 0 : erreurs seules.
    sentry_traces_sample_rate: float = Field(default=0.0, ge=0, le=1)
    # Traces des appels LLM (jetons, coût, latence, sorties invalides) vers Langfuse.
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"
    # Contenu des prompts et réponses, déjà masqués selon le profil ; désactivé par défaut.
    langfuse_capture_content: bool = False

    @property
    def supabase_jwks_url(self) -> str:
        return f"{self.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"

    @property
    def is_production(self) -> bool:
        return self.app_env is Environment.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    return Settings()
