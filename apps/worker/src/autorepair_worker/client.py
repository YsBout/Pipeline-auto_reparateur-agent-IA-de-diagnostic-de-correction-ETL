from autorepair_core import get_settings
from autorepair_core.events import make_inngest_client

inngest_client = make_inngest_client(get_settings(), "autorepair-worker")
