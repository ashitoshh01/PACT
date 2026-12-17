from __future__ import annotations

from typing import Optional

from app.connectors.base import BaseConnector, ConnectorManifest


class ConnectorRegistry:
    """Central registry of PACT connector plugins and their manifests."""

    def __init__(self) -> None:
        self._connectors: dict[str, BaseConnector] = {}

    def register(self, connector: BaseConnector, *, overwrite: bool = False) -> BaseConnector:
        pid = connector.manifest.provider_id.strip().lower()
        if not pid:
            raise ValueError("Connector provider_id cannot be empty.")
        if pid in self._connectors and not overwrite:
            return self._connectors[pid]
        self._connectors[pid] = connector
        return connector

    def get(self, provider_id: Optional[str]) -> Optional[BaseConnector]:
        if not provider_id:
            return None
        return self._connectors.get(provider_id.strip().lower())

    def list_connectors(self) -> list[BaseConnector]:
        return list(self._connectors.values())

    def list_manifests(self) -> list[ConnectorManifest]:
        return [c.manifest for c in self._connectors.values()]

    def clear(self) -> None:
        self._connectors.clear()


_DEFAULT_REGISTRY: Optional[ConnectorRegistry] = None


def get_connector_registry() -> ConnectorRegistry:
    """Return the singleton ConnectorRegistry initialized with built-in connectors."""
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        reg = ConnectorRegistry()
        from app.connectors.github.connector import GitHubConnector
        from app.connectors.google.connector import GoogleConnector
        from app.connectors.slack.connector import SlackConnector

        reg.register(GoogleConnector())
        reg.register(SlackConnector())
        reg.register(GitHubConnector())
        _DEFAULT_REGISTRY = reg
    return _DEFAULT_REGISTRY
