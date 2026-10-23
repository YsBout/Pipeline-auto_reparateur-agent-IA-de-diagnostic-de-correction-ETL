import logging

import inngest

from autorepair_core import get_settings

settings = get_settings()

inngest_client = inngest.Inngest(
    app_id="autorepair-worker",
    is_production=not settings.inngest_dev,
    api_base_url=None if not settings.inngest_dev else settings.inngest_base_url,
    event_api_base_url=None if not settings.inngest_dev else settings.inngest_base_url,
    event_key=settings.inngest_event_key.get_secret_value() if settings.inngest_event_key else None,
    signing_key=(
        settings.inngest_signing_key.get_secret_value() if settings.inngest_signing_key else None
    ),
    logger=logging.getLogger("autorepair_worker"),
)
