"""Quick access endpoints, mostly for SDK developers E2E testing their setup. Do NOT use if you don't control the broker."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Security
from intersect_sdk_common import IntersectConfig

from .....core.definitions import ServiceName
from .....core.environment import settings
from .....utils.client_name_generator import generate_client_name
from ...api_key import api_key_header
from .definitions import make_config

router = APIRouter()


@router.get(
    '/service_config',
    description='DEVELOPMENT USAGE ONLY: Get broker config for your local INTERSECT-SDK Service.',
    response_description=(
        'The response type used by INTERSECT-SDK clients to understand how to connect to the INTERSECT ecosystem.'
    ),
)
async def debug_service_config(
    service_name: Annotated[ServiceName, Query()],
    api_key: Annotated[str, Security(api_key_header)],
) -> IntersectConfig:
    if api_key != settings.DEVELOPMENT_API_KEY:
        raise HTTPException(status_code=403, detail='Invalid API key in Authorization header')

    # in Debug mode, we will just use the root broker credentials, and not worry about using a different user

    return make_config(
        service_name, settings.BROKER_ROOT_USERNAME, settings.BROKER_ROOT_PASSWORD, is_root=True
    )


@router.get(
    '/client_config',
    description='DEVELOPMENT USAGE ONLY: Get broker config for your local INTERSECT-SDK Client.',
    response_description='The response type used by INTERSECT-SDK Clients to understand how to connect to the INTERSECT ecosystem.',
)
async def client_config_debug(
    api_key: Annotated[str, Security(api_key_header)],
) -> IntersectConfig:
    if api_key != settings.BROKER_CLIENT_API_KEY:
        raise HTTPException(status_code=403, detail='Invalid API key in Authorization header')

    # in Debug mode, we will just use the root broker credentials, and not worry about using a different user
    return make_config(
        generate_client_name(),
        settings.BROKER_ROOT_USERNAME,
        settings.BROKER_ROOT_PASSWORD,
        is_root=True,
    )
