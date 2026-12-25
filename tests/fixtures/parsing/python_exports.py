"""Fixture for explicit module exports."""

__all__ = ("PublicClient", "connect")


class PublicClient:
    def send(self, payload: str) -> str:
        return payload


def connect(endpoint: str) -> PublicClient:
    return PublicClient()


def _internal_helper() -> None:
    return None
