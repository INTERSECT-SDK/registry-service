"""
Tests for the endpoints which SDK Services and Clients get their configuration from.

These start the actual application, so you need the broker (and for the non-development tests, the database) from docker-compose.yml .
Set POSTGRESQL_PORT if your database does not use the default port.
"""

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pika
import pytest
from intersect_sdk_common import IntersectConfig, IntersectDataHandler
from intersect_sdk_common.control_plane.messages.userspace import create_userspace_message_headers

ROOT = Path(__file__).parents[2]
SYSTEM = 'registry-test-system'
SERVICE = 'registry-test-service'

ENV = {
    **os.environ,
    'SECRET_NAME': 'changemechangeme',
    'AUTH_IMPLEMENTATION': 'rudimentary',
    'SYSTEM_NAME': SYSTEM,
    'BROKER_HOST': '127.0.0.1',
    'BROKER_PORT': '5672',
    'BROKER_PROTOCOL': 'amqp0.9.1',
    'BROKER_APPLICATION': 'rabbitmq',
    'BROKER_ROOT_USERNAME': 'intersect_username',
    'BROKER_ROOT_PASSWORD': 'intersect_password',
    'BROKER_CLIENT_USERNAME': 'registry-test-client-user',
    'BROKER_CLIENT_PASSWORD': 'client-password',
    'BROKER_CLIENT_API_KEY': 'client-key',
    'BROKER_MANAGEMENT_URI': 'http://127.0.0.1:15672',
    'POSTGRESQL_USERNAME': 'registry_username',
    'POSTGRESQL_PASSWORD': 'registry_password',
    'POSTGRESQL_HOST': '127.0.0.1',
    'POSTGRESQL_PORT': os.environ.get('POSTGRESQL_PORT', '5432'),
    'POSTGRESQL_DATABASE': 'registry',
}


@contextmanager
def run_registry(port: int, **env: str) -> Iterator[httpx.Client]:
    process = subprocess.Popen(
        [sys.executable, '-m', 'intersect_registry_service'],
        cwd=ROOT,
        env={**ENV, 'SERVER_PORT': str(port), **env},
    )
    client = httpx.Client(base_url=f'http://127.0.0.1:{port}/api/v1')
    try:
        for _ in range(100):
            assert process.poll() is None, 'registry service terminated on startup'
            try:
                if client.get('/ping').status_code == 204:
                    break
            except httpx.TransportError:
                time.sleep(0.2)
        else:
            pytest.fail('registry service did not start')
        yield client
    finally:
        client.close()
        process.terminate()
        process.wait(20)


def get_config(client: httpx.Client, kind: str, key: str, **params: str) -> IntersectConfig:
    response = client.get(f'/sdk/{kind}_config', params=params, headers={'Authorization': key})
    assert response.status_code == 200, response.text
    return IntersectConfig.model_validate_json(response.content)


DEV = {'DEVELOPMENT_API_KEY': 'dev-key', 'ALEMBIC_RUN_MIGRATIONS': 'false'}


@pytest.mark.parametrize(
    ('port', 'protocol', 'broker_port'), [(8101, 'amqp0.9.1', 5672), (8102, 'mqtt5.0', 1883)]
)
def test_development_mode(port: int, protocol: str, broker_port: int) -> None:
    with run_registry(
        port, **DEV, BROKER_PROTOCOL=protocol, BROKER_PORT=str(broker_port)
    ) as client:
        service = get_config(client, 'service', 'dev-key', service_name=SERVICE)
        assert service.service_name == SERVICE
        assert service.broker.system_name == SYSTEM
        assert service.broker.protocol == protocol
        assert (service.broker.host, service.broker.port) == ('127.0.0.1', broker_port)
        assert service.broker.username == 'intersect_username'
        assert service.broker.password == 'intersect_password'
        # the SDK has to configure its own queues
        assert service.broker.is_root is True
        assert service.data_stores.get_missing_data_store_types() == {IntersectDataHandler.MINIO}

        sdk_client = get_config(client, 'client', 'client-key')
        assert sdk_client.broker == service.broker
        assert sdk_client.service_name != get_config(client, 'client', 'client-key').service_name
        # must be usable as an address in messages
        create_userspace_message_headers(
            source=f'{SYSTEM}/{sdk_client.service_name}',
            destination=f'{SYSTEM}/{SERVICE}',
            operation_id='Capability.operation',
            data_handler=IntersectDataHandler.MESSAGE,
            campaign_id='cc88a2c9-7e47-409f-82c5-ef49914ae140',
            request_id='cc88a2c9-7e47-409f-82c5-ef49914ae140',
        )

        for kind, params in (('service', {'service_name': SERVICE}), ('client', {})):
            response = client.get(
                f'/sdk/{kind}_config', params=params, headers={'Authorization': 'wrong'}
            )
            assert response.status_code == 403
        bad_name = client.get(
            '/sdk/service_config',
            params={'service_name': 'Not_Valid'},
            headers={'Authorization': 'dev-key'},
        )
        assert bad_name.status_code == 422


def test_data_store() -> None:
    with run_registry(
        8103,
        **DEV,
        MINIO_HOST='127.0.0.1',
        MINIO_PORT='9000',
        MINIO_USERNAME='AKIAIOSFODNN7EXAMPLE',
        MINIO_PASSWORD='wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY',
    ) as client:
        config = get_config(client, 'service', 'dev-key', service_name=SERVICE)
        (minio,) = config.data_stores.minio
        assert (minio.host, minio.port) == ('127.0.0.1', 9000)
        assert minio.username == 'AKIAIOSFODNN7EXAMPLE'
        assert minio.password == 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY'
        assert get_config(client, 'client', 'client-key').data_stores == config.data_stores


REGISTER_SERVICE = """
import sys
from sqlmodel import Session, create_engine, select
from intersect_registry_service.app.core.configuration_manager import ConfigurationManager
from intersect_registry_service.app.core.environment import settings
from intersect_registry_service.app.models import Broker, Service
name = sys.argv.pop()
with Session(create_engine(settings.postgres_url)) as session:
    for old in session.exec(select(Service).where(Service.service_name == name)):
        session.delete(old)
    session.commit()
    _, password = ConfigurationManager(settings).add_service(name)
    service = Service(service_name=name, username='username', api_key='service-key')
    session.add(Broker(broker_password=password, service=service))
    session.commit()
"""


def test_normal_mode_gives_credentials_which_the_broker_accepts() -> None:
    with run_registry(8104) as client:
        subprocess.run(
            [sys.executable, '-c', REGISTER_SERVICE.replace('sys.argv.pop()', repr(SERVICE))],
            cwd=ROOT,
            env=ENV,
            check=True,
        )
        service = get_config(client, 'service', 'service-key', service_name=SERVICE)
        sdk_client = get_config(client, 'client', 'client-key')
        assert service.service_name == SERVICE
        assert service.broker.username != sdk_client.broker.username
        for config in (service, sdk_client):
            assert config.broker.system_name == SYSTEM
            # the registry service configures queues, not the SDK
            assert config.broker.is_root is False
            pika.BlockingConnection(
                pika.ConnectionParameters(
                    host=config.broker.host,
                    port=config.broker.port,
                    credentials=pika.PlainCredentials(
                        config.broker.username, config.broker.password
                    ),
                )
            ).close()

        for name, key in ((SERVICE, 'wrong'), ('not-registered', 'service-key')):
            response = client.get(
                '/sdk/service_config', params={'service_name': name}, headers={'Authorization': key}
            )
            assert response.status_code == 403
