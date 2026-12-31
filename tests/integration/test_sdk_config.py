"""
Tests for the endpoints which SDK Services and Clients get their configuration from.

These start the actual application, so you need the broker (and for the non-development tests, the database) from docker-compose.yml .
Set POSTGRESQL_PORT if your database does not use the default port.
"""

import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pika
import psycopg
import pytest
from intersect_sdk_common import IntersectConfig, IntersectDataHandler
from intersect_sdk_common.control_plane.messages.userspace import create_userspace_message_headers

ROOT = Path(__file__).parents[2]
SYSTEM = 'registry-test-system'
SERVICE = 'registry-test-service'

RegisterService = Callable[[httpx.Client, str], str]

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


def broker_connection(config: IntersectConfig) -> pika.BlockingConnection:
    return pika.BlockingConnection(
        pika.ConnectionParameters(
            host=config.broker.host,
            port=config.broker.port,
            credentials=pika.PlainCredentials(config.broker.username, config.broker.password),
        )
    )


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


@pytest.fixture
def register_service() -> Iterator[RegisterService]:
    """Register a Service like users do, with the forms of the web UI. Returns the API key of the Service."""
    with psycopg.connect(
        host=ENV['POSTGRESQL_HOST'],
        port=ENV['POSTGRESQL_PORT'],
        user=ENV['POSTGRESQL_USERNAME'],
        password=ENV['POSTGRESQL_PASSWORD'],
        dbname=ENV['POSTGRESQL_DATABASE'],
        autocommit=True,
    ) as database:

        def register(client: httpx.Client, name: str) -> str:
            # names can only be registered once, and previous test runs used them as well
            database.execute('DELETE FROM service WHERE service_name = %s', (name,))

            # the UI uses secure cookies, which httpx would not send back to an HTTP server
            cookies: dict[str, str] = {}

            def request(method: str, path: str, **form: str) -> httpx.Response:
                response = client.request(
                    method,
                    client.base_url.join(path),
                    data=form,
                    headers={
                        'HX-Request': 'true',
                        'Cookie': '; '.join(f'{key}={value}' for key, value in cookies.items()),
                    },
                )
                assert response.status_code in {200, 303}, response.text
                cookies.update(response.cookies)
                return response

            def submit(path: str, **form: str) -> httpx.Response:
                token = re.search(r'name="csrf-token" value="(.+?)"', request('GET', path).text)
                assert token, f'no form on {path}'
                return request('POST', path, **form, **{'csrf-token': token[1]})

            submit('/login', username='username', password='password')
            row = submit('/', service_name=name).text
            cells = re.findall(r'<td>([^<]+)</td>', row)
            assert cells, row
            assert cells[0] == name
            return cells[2]

        yield register


def test_normal_mode_gives_credentials_which_the_broker_accepts(
    register_service: RegisterService,
) -> None:
    with run_registry(8104) as client:
        api_key = register_service(client, SERVICE)
        service = get_config(client, 'service', api_key, service_name=SERVICE)
        sdk_client = get_config(client, 'client', 'client-key')
        assert service.service_name == SERVICE
        assert service.broker.username != sdk_client.broker.username
        for config in (service, sdk_client):
            assert config.broker.system_name == SYSTEM
            # the registry service configures queues, not the SDK
            assert config.broker.is_root is False
            broker_connection(config).close()

        for name, key in ((SERVICE, 'wrong'), ('not-registered', api_key)):
            response = client.get(
                '/sdk/service_config', params={'service_name': name}, headers={'Authorization': key}
            )
            assert response.status_code == 403


EXCHANGE = 'intersect-messages'


def test_broker_permissions(register_service: RegisterService) -> None:
    """Do what the SDK does with the credentials we give it, and make sure that applications are isolated from each other."""
    service_name, other_name = 'registry-test-permissions', 'registry-test-other'
    with run_registry(8105) as client:
        api_key = register_service(client, service_name)
        register_service(client, other_name)
        service = get_config(client, 'service', api_key, service_name=service_name)
        sdk_client = get_config(client, 'client', 'client-key')
        service_topic = f'{SYSTEM}.{service_name}'
        client_topic = f'{SYSTEM}.{sdk_client.service_name}'
        other_topic = f'{SYSTEM}.{other_name}'

        with (
            broker_connection(service) as service_conn,
            broker_connection(sdk_client) as client_conn,
        ):
            # services use the queues which were created when they were registered
            channel = service_conn.channel()
            for kind, topic in (
                ('request', f'{service_topic}.request'),
                ('response', f'{service_topic}.response'),
                ('events', f'{other_topic}.events.Capability.event'),
            ):
                queue = f'SVC_{service_name}-{kind}'
                channel.queue_declare(queue, passive=True, durable=True)
                channel.queue_bind(queue, EXCHANGE, topic)
                channel.queue_purge(queue)

            # clients use temporary queues
            client_channel = client_conn.channel()
            client_queue = client_channel.queue_declare('', exclusive=True).method.queue
            for topic in (f'{client_topic}.response', f'{service_topic}.events.Capability.event'):
                client_channel.queue_bind(client_queue, EXCHANGE, topic)

            client_channel.confirm_delivery()
            client_channel.basic_publish(EXCHANGE, f'{service_topic}.request', b'request')
            assert channel.basic_get(f'SVC_{service_name}-request', auto_ack=True)[2] == b'request'
            channel.confirm_delivery()
            for topic in (
                f'{client_topic}.response',
                f'{service_topic}.events.Capability.event',
                f'{service_topic}.lifecycle',
            ):
                channel.basic_publish(EXCHANGE, topic, topic.encode())
            for topic in (f'{client_topic}.response', f'{service_topic}.events.Capability.event'):
                assert client_channel.basic_get(client_queue, auto_ack=True)[2] == topic.encode()

            def forbidden(connection: pika.BlockingConnection, action: str, *args: object) -> None:
                forbidden_channel = connection.channel()
                forbidden_channel.confirm_delivery()
                with pytest.raises(pika.exceptions.ChannelClosedByBroker) as ex:
                    getattr(forbidden_channel, action)(*args)
                assert ex.value.reply_code == 403

            # reading messages of others
            own_queue = f'SVC_{service_name}-events'
            for kind in ('request', 'response'):
                forbidden(service_conn, 'basic_get', f'SVC_{other_name}-{kind}')
                forbidden(client_conn, 'basic_get', f'SVC_{other_name}-{kind}')
                forbidden(service_conn, 'queue_bind', own_queue, EXCHANGE, f'{other_topic}.{kind}')
                forbidden(
                    client_conn, 'queue_bind', client_queue, EXCHANGE, f'{other_topic}.{kind}'
                )
            for wildcard in ('#', '*.*.request', f'{SYSTEM}.#'):
                forbidden(service_conn, 'queue_bind', own_queue, EXCHANGE, wildcard)
                forbidden(client_conn, 'queue_bind', client_queue, EXCHANGE, wildcard)
            # pretending to be others
            for kind in ('events.Capability.event', 'lifecycle'):
                forbidden(service_conn, 'basic_publish', EXCHANGE, f'{other_topic}.{kind}', b'')
                forbidden(client_conn, 'basic_publish', EXCHANGE, f'{other_topic}.{kind}', b'')
            # creating or deleting things
            forbidden(service_conn, 'queue_declare', 'new-queue')
            forbidden(client_conn, 'queue_declare', 'new-queue')
            forbidden(service_conn, 'queue_delete', f'SVC_{other_name}-request')
            forbidden(service_conn, 'exchange_delete', EXCHANGE)
