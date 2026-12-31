"""Builds the response for the SDK.

The response type is defined by intersect-sdk-common, so that it's always the same type which the SDK validates.
"""

from intersect_sdk_common import (
    ControlPlaneConfig,
    DataStoreConfig,
    DataStoreConfigMap,
    IntersectConfig,
)

from .....core.environment import settings


def make_config(
    service_name: str, broker_username: str, broker_password: str, *, is_root: bool
) -> IntersectConfig:
    """Combine credentials with the parts of the configuration which are identical for everybody.

    The credentials can be rotated at any time, so the SDK should request a new configuration if they stop working.
    """
    return IntersectConfig(
        service_name=service_name,
        broker=ControlPlaneConfig(
            protocol=settings.BROKER_PROTOCOL,
            system_name=settings.SYSTEM_NAME,
            username=broker_username,
            password=broker_password,
            host=settings.BROKER_HOST,
            port=settings.BROKER_PORT,
            is_root=is_root,
        ),
        data_stores=DataStoreConfigMap(
            minio=[
                DataStoreConfig(
                    username=settings.MINIO_USERNAME,
                    password=settings.MINIO_PASSWORD,
                    host=settings.MINIO_HOST,
                    port=settings.MINIO_PORT,
                )
            ]
            if settings.MINIO_HOST
            else []
        ),
    )
