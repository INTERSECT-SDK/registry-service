"""This module consists of core definitions which are meant to transcend the entire application"""

from typing import Annotated, Literal, get_args

from pydantic import AfterValidator, StringConstraints

BrokerProtocol = Literal['amqp0.9.1', 'mqtt5.0']
"""PubSub protocols we support."""

BrokerApplication = Literal['rabbitmq']
"""Broker applications we support."""

INTERSECT_MESSAGE_EXCHANGE = 'intersect-messages'
"""Currently, this is just used for the name of the message exchange on RabbitMQ."""

INTERSECT_MESSAGE_TYPE = Literal['request', 'response', 'events']
"""A type of message sent by INTERSECT."""
# excluding Lifecycle Messages, those are only parsed by core services
INTERSECT_MESSAGE_TYPES = get_args(INTERSECT_MESSAGE_TYPE)
"""These are the types of messages sent by INTERSECT, each message type needs its own queue."""


HIERARCHY_REGEX = r'[a-z0-9][-a-z0-9]{2,62}'
"""Regex we permit for the System name (defined by us) and the Service names (requested by users)"""

CLIENT_PREFIX = 'client-'
"""This is a unique prefix which Services cannot reserve for themselves. This is used to construct the Client equivalent of the 'service_name' (for topic routing) and appropriate permissions.

Client names are used as addresses in messages, so they need to follow the same rules as Service names.
"""


def _is_not_client_name(name: str) -> str:
    if name.startswith(CLIENT_PREFIX):
        msg = f'service names may not start with "{CLIENT_PREFIX}"'
        raise ValueError(msg)
    return name


ServiceName = Annotated[
    str, StringConstraints(pattern=f'^{HIERARCHY_REGEX}$'), AfterValidator(_is_not_client_name)
]
"""A name which can be reserved for a Service."""
