from collections.abc import Callable
from uuid import UUID

JWT_SECRET = "secret-de-test-avec-au-moins-trente-deux-caracteres"

TokenFactory = Callable[..., tuple[str, UUID, str]]
