from autorepair_core import get_settings
from autorepair_core.events import make_inngest_client
from autorepair_core.observability import SentryMiddleware

# Erreurs des étapes relayées à Sentry (sans effet tant que SENTRY_DSN est vide).
inngest_client = make_inngest_client(
    get_settings(), "autorepair-worker", [SentryMiddleware], serves_functions=True
)
