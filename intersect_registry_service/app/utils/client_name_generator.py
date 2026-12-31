from uuid import uuid4

from ..core.definitions import CLIENT_PREFIX


def generate_client_name() -> str:
    return f'{CLIENT_PREFIX}{uuid4()!s}'
