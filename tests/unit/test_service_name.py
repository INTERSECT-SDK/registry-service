import pytest
from pydantic import TypeAdapter, ValidationError

from intersect_registry_service.app.core.definitions import ServiceName
from intersect_registry_service.app.utils.client_name_generator import generate_client_name

ADAPTER = TypeAdapter(ServiceName)


@pytest.mark.parametrize('name', ['abc', 'my-service', '3d-printer', 'clients', 'a' * 63])
def test_valid(name: str) -> None:
    assert ADAPTER.validate_python(name) == name


@pytest.mark.parametrize('name', ['ab', '-abc', 'Abc', 'a_b_c', 'abc/def', 'abc!', 'a' * 64])
def test_invalid(name: str) -> None:
    with pytest.raises(ValidationError):
        ADAPTER.validate_python(name)


def test_cannot_reserve_a_client_name() -> None:
    with pytest.raises(ValidationError):
        ADAPTER.validate_python(generate_client_name())
