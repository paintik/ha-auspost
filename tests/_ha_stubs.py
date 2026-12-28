"""Lightweight stubs for Home Assistant, aioimaplib, and voluptuous when absent."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import sys
import types
from typing import Any, Generic, TypeVar

_T = TypeVar("_T")


def install_stubs_if_needed() -> None:
    """Install minimal test stubs only for missing third-party packages."""
    _install_aioimaplib_stub()
    _install_aiohttp_stub()
    _install_voluptuous_stub()
    _install_homeassistant_stubs()


def _install_aiohttp_stub() -> None:
    if "aiohttp" in sys.modules:
        return
    try:
        __import__("aiohttp")
        return
    except ImportError:
        pass

    import json as _json

    mod = types.ModuleType("aiohttp")
    mod.__path__ = []  # type: ignore[attr-defined]

    class ClientError(Exception):
        pass

    class ClientTimeout:
        def __init__(self, total: float | None = None) -> None:
            self.total = total

    class ClientSession:
        pass

    web_mod = types.ModuleType("aiohttp.web")

    class Response:
        def __init__(
            self,
            *,
            status: int = 200,
            text: str | None = None,
            body: bytes | None = None,
            content_type: str = "text/plain",
        ) -> None:
            self.status = status
            self.text = text or ""
            self.body = body if body is not None else self.text.encode("utf-8")
            self.content_type = content_type

    class Request:
        def __init__(
            self,
            *,
            headers: dict[str, str] | None = None,
            json_data: Any = None,
            raw_error: Exception | None = None,
        ) -> None:
            self.headers = headers or {}
            self._json_data = json_data
            self._raw_error = raw_error

        async def json(self) -> Any:
            if self._raw_error is not None:
                raise self._raw_error
            return self._json_data

    def json_response(data: Any, *, status: int = 200) -> Response:
        return Response(
            status=status,
            text=_json.dumps(data),
            content_type="application/json",
        )

    web_mod.Response = Response  # type: ignore[attr-defined]
    web_mod.Request = Request  # type: ignore[attr-defined]
    web_mod.json_response = json_response  # type: ignore[attr-defined]

    mod.ClientError = ClientError  # type: ignore[attr-defined]
    mod.ClientTimeout = ClientTimeout  # type: ignore[attr-defined]
    mod.ClientSession = ClientSession  # type: ignore[attr-defined]
    mod.web = web_mod  # type: ignore[attr-defined]
    sys.modules["aiohttp"] = mod
    sys.modules["aiohttp.web"] = web_mod


def _install_aioimaplib_stub() -> None:
    if "aioimaplib" in sys.modules:
        return
    try:
        __import__("aioimaplib")
        return
    except ImportError:
        pass

    mod = types.ModuleType("aioimaplib")

    class IMAP4_SSL:
        def __init__(self, host: str = "", port: int = 993, timeout: int = 30) -> None:
            self.host = host
            self.port = port
            self.timeout = timeout

    mod.IMAP4_SSL = IMAP4_SSL  # type: ignore[attr-defined]
    mod.STOP_WAIT_SERVER_PUSH = [b"stop_wait_server_push"]  # type: ignore[attr-defined]
    sys.modules["aioimaplib"] = mod


def _install_voluptuous_stub() -> None:
    if "voluptuous" in sys.modules:
        return
    try:
        __import__("voluptuous")
        return
    except ImportError:
        pass

    mod = types.ModuleType("voluptuous")

    class _Marker:
        def __init__(self, schema: Any, default: Any = None) -> None:
            self.schema = schema
            self.default = default

    class Required(_Marker):
        pass

    class Optional(_Marker):
        pass

    class Schema:
        def __init__(self, schema: Any) -> None:
            self.schema = schema

    mod.Required = Required  # type: ignore[attr-defined]
    mod.Optional = Optional  # type: ignore[attr-defined]
    mod.Schema = Schema  # type: ignore[attr-defined]
    sys.modules["voluptuous"] = mod


def _install_homeassistant_stubs() -> None:
    if "homeassistant" in sys.modules:
        return
    try:
        __import__("homeassistant")
        return
    except ImportError:
        pass

    def _pkg(name: str) -> types.ModuleType:
        m = types.ModuleType(name)
        m.__path__ = []  # type: ignore[attr-defined]
        sys.modules[name] = m
        return m

    _pkg("homeassistant")
    _pkg("homeassistant.components")
    _pkg("homeassistant.helpers")

    # homeassistant.const
    ha_const = types.ModuleType("homeassistant.const")

    class Platform(StrEnum):
        SENSOR = "sensor"

    class EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    ha_const.Platform = Platform  # type: ignore[attr-defined]
    ha_const.EntityCategory = EntityCategory  # type: ignore[attr-defined]
    sys.modules["homeassistant.const"] = ha_const

    # homeassistant.core
    ha_core = types.ModuleType("homeassistant.core")

    class EventBus:
        def __init__(self) -> None:
            self.events: list[tuple[str, dict[str, Any]]] = []

        def async_fire(
            self, event_type: str, event_data: dict[str, Any] | None = None
        ) -> None:
            self.events.append((event_type, dict(event_data or {})))

    class HomeAssistant:
        def __init__(self) -> None:
            self.bus = EventBus()
            self.config_entries = types.SimpleNamespace(
                async_update_entry=self._update_entry,
            )
            self._storage: dict[str, Any] = {}
            self._webhooks: dict[str, Any] = {}

        @staticmethod
        def _update_entry(entry: Any, *, data: dict[str, Any] | None = None) -> None:
            if data is not None:
                entry.data = dict(data)

    def callback(func: Any) -> Any:
        return func

    ha_core.HomeAssistant = HomeAssistant  # type: ignore[attr-defined]
    ha_core.callback = callback  # type: ignore[attr-defined]
    sys.modules["homeassistant.core"] = ha_core

    # homeassistant.helpers.storage
    ha_storage = types.ModuleType("homeassistant.helpers.storage")

    class Store(Generic[_T]):
        def __init__(self, hass: Any, version: int, key: str) -> None:
            self._hass = hass
            self.version = version
            self.key = key

        async def async_load(self) -> Any:
            return self._hass._storage.get(self.key)

        async def async_save(self, data: Any) -> None:
            self._hass._storage[self.key] = data

    ha_storage.Store = Store  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.storage"] = ha_storage

    # homeassistant.config_entries
    ha_ce = types.ModuleType("homeassistant.config_entries")

    class AbortFlow(Exception):
        def __init__(self, reason: str) -> None:
            super().__init__(reason)
            self.reason = reason

    class ConfigEntry(Generic[_T]):
        def __init__(
            self,
            *,
            entry_id: str = "entry_1",
            version: int = 1,
            domain: str = "auspost",
            title: str = "AusPost",
            data: dict[str, Any] | None = None,
            options: dict[str, Any] | None = None,
            unique_id: str | None = None,
        ) -> None:
            self.entry_id = entry_id
            self.version = version
            self.domain = domain
            self.title = title
            self.data = data or {}
            self.options = options or {}
            self.unique_id = unique_id
            self.runtime_data: Any = None
            self.reauth_started = False
            self.background_tasks: list[Any] = []
            self._unload_callbacks: list[Any] = []

        def async_on_unload(self, func: Any) -> Any:
            self._unload_callbacks.append(func)
            return func

        def add_update_listener(self, listener: Any) -> Any:
            return lambda: None

        def async_start_reauth(self, hass: Any) -> None:
            self.reauth_started = True

        def async_create_background_task(
            self, hass: Any, target: Any, name: str
        ) -> Any:
            self.background_tasks.append((name, target))
            target.close()
            return None

    class ConfigFlow:
        def __init_subclass__(cls, *, domain: str = "", **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)
            cls.domain = domain

        def __init__(self) -> None:
            self.hass: Any = None
            self._unique_id: str | None = None
            self._existing_unique_ids: set[str] = set()
            self._reauth_entry: Any = None
            self._reconfigure_entry: Any = None

        async def async_set_unique_id(self, unique_id: str | None) -> None:
            self._unique_id = unique_id

        def _abort_if_unique_id_configured(self) -> None:
            if self._unique_id and self._unique_id in self._existing_unique_ids:
                raise AbortFlow("already_configured")

        def _get_reauth_entry(self) -> Any:
            return self._reauth_entry

        def _get_reconfigure_entry(self) -> Any:
            return self._reconfigure_entry

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
            description_placeholders: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
                "description_placeholders": description_placeholders or {},
            }

        def async_create_entry(
            self, *, title: str, data: dict[str, Any]
        ) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data}

        def async_update_reload_and_abort(
            self,
            entry: Any,
            *,
            unique_id: str | None = None,
            data_updates: dict[str, Any] | None = None,
            reason: str | None = None,
        ) -> dict[str, Any]:
            if unique_id is not None:
                entry.unique_id = unique_id
            if data_updates:
                entry.data = {**entry.data, **data_updates}
            return {"type": "abort", "reason": reason or "updated", "entry": entry}

    class OptionsFlow:
        def __init__(self) -> None:
            self.config_entry: Any = None

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
            description_placeholders: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
                "description_placeholders": description_placeholders or {},
            }

        def async_create_entry(
            self, *, title: str, data: dict[str, Any]
        ) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data}

    ha_ce.AbortFlow = AbortFlow  # type: ignore[attr-defined]
    ha_ce.ConfigEntry = ConfigEntry  # type: ignore[attr-defined]
    ha_ce.ConfigFlow = ConfigFlow  # type: ignore[attr-defined]
    ha_ce.ConfigFlowResult = dict[str, Any]  # type: ignore[attr-defined]
    ha_ce.OptionsFlow = OptionsFlow  # type: ignore[attr-defined]
    sys.modules["homeassistant.config_entries"] = ha_ce

    # homeassistant.helpers.selector
    ha_sel = types.ModuleType("homeassistant.helpers.selector")

    class TextSelectorType(StrEnum):
        TEXT = "text"
        PASSWORD = "password"

    class NumberSelectorMode(StrEnum):
        BOX = "box"

    @dataclass(frozen=True)
    class TextSelectorConfig:
        type: TextSelectorType = TextSelectorType.TEXT

    class TextSelector:
        def __init__(self, config: TextSelectorConfig) -> None:
            self.config = config

    @dataclass(frozen=True)
    class NumberSelectorConfig:
        min: float | None = None
        max: float | None = None
        step: float | None = None
        mode: NumberSelectorMode = NumberSelectorMode.BOX
        unit_of_measurement: str | None = None

    class NumberSelector:
        def __init__(self, config: NumberSelectorConfig) -> None:
            self.config = config

    ha_sel.TextSelectorType = TextSelectorType  # type: ignore[attr-defined]
    ha_sel.TextSelectorConfig = TextSelectorConfig  # type: ignore[attr-defined]
    ha_sel.TextSelector = TextSelector  # type: ignore[attr-defined]
    ha_sel.NumberSelectorMode = NumberSelectorMode  # type: ignore[attr-defined]
    ha_sel.NumberSelectorConfig = NumberSelectorConfig  # type: ignore[attr-defined]
    ha_sel.NumberSelector = NumberSelector  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.selector"] = ha_sel

    # homeassistant.helpers.update_coordinator
    ha_uc = types.ModuleType("homeassistant.helpers.update_coordinator")

    class DataUpdateCoordinator(Generic[_T]):
        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            name: str,
            update_interval: Any = None,
            config_entry: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.config_entry = config_entry
            self.data: Any = None
            self.last_update_success = True
            self._listeners: list[Any] = []

        def async_add_listener(self, update_callback: Any) -> Any:
            self._listeners.append(update_callback)
            return lambda: self._listeners.remove(update_callback)

        def async_set_updated_data(self, data: Any) -> None:
            self.data = data
            for listener in list(self._listeners):
                listener()

    class CoordinatorEntity(Generic[_T]):
        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator

        @property
        def available(self) -> bool:
            return bool(self.coordinator.last_update_success)

    ha_uc.DataUpdateCoordinator = DataUpdateCoordinator  # type: ignore[attr-defined]
    ha_uc.CoordinatorEntity = CoordinatorEntity  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.update_coordinator"] = ha_uc

    # homeassistant.helpers.device_registry
    ha_dr = types.ModuleType("homeassistant.helpers.device_registry")

    class DeviceEntryType(StrEnum):
        SERVICE = "service"

    @dataclass
    class DeviceInfo:
        identifiers: set[tuple[str, str]] = field(default_factory=set)
        name: str | None = None
        manufacturer: str | None = None
        model: str | None = None
        entry_type: DeviceEntryType | None = None

    ha_dr.DeviceEntryType = DeviceEntryType  # type: ignore[attr-defined]
    ha_dr.DeviceInfo = DeviceInfo  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.device_registry"] = ha_dr

    # homeassistant.helpers.entity_platform
    ha_ep = types.ModuleType("homeassistant.helpers.entity_platform")
    ha_ep.AddConfigEntryEntitiesCallback = Any  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.entity_platform"] = ha_ep

    # homeassistant.components.diagnostics
    ha_diag = types.ModuleType("homeassistant.components.diagnostics")
    REDACTED = "**REDACTED**"

    def async_redact_data(data: Any, to_redact: set[str]) -> Any:
        if isinstance(data, dict):
            return {
                k: (REDACTED if k in to_redact else async_redact_data(v, to_redact))
                for k, v in data.items()
            }
        if isinstance(data, list):
            return [async_redact_data(item, to_redact) for item in data]
        return data

    ha_diag.async_redact_data = async_redact_data  # type: ignore[attr-defined]
    ha_diag.REDACTED = REDACTED  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.diagnostics"] = ha_diag

    # homeassistant.components.sensor
    ha_sensor = types.ModuleType("homeassistant.components.sensor")

    class SensorDeviceClass(StrEnum):
        ENUM = "enum"
        TIMESTAMP = "timestamp"

    class SensorStateClass(StrEnum):
        MEASUREMENT = "measurement"
        TOTAL = "total"

    @dataclass(frozen=True, kw_only=True)
    class SensorEntityDescription:
        key: str
        translation_key: str | None = None
        name: str | None = None
        icon: str | None = None
        device_class: SensorDeviceClass | None = None
        state_class: SensorStateClass | None = None
        entity_category: Any = None

    class SensorEntity:
        entity_description: SensorEntityDescription
        _attr_unique_id: str | None = None
        _attr_name: str | None = None
        _attr_device_class: SensorDeviceClass | None = None
        _attr_options: list[str] | None = None
        _attr_has_entity_name: bool = False
        _attr_device_info: Any = None

        @property
        def unique_id(self) -> str | None:
            return self._attr_unique_id

        @property
        def device_info(self) -> Any:
            return self._attr_device_info

        @property
        def device_class(self) -> SensorDeviceClass | None:
            if self._attr_device_class is not None:
                return self._attr_device_class
            desc = getattr(self, "entity_description", None)
            return desc.device_class if desc else None

    ha_sensor.SensorDeviceClass = SensorDeviceClass  # type: ignore[attr-defined]
    ha_sensor.SensorStateClass = SensorStateClass  # type: ignore[attr-defined]
    ha_sensor.SensorEntityDescription = SensorEntityDescription  # type: ignore[attr-defined]
    ha_sensor.SensorEntity = SensorEntity  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.sensor"] = ha_sensor

    # homeassistant.components.webhook
    ha_webhook = types.ModuleType("homeassistant.components.webhook")
    _counter = {"n": 0}

    def async_generate_id() -> str:
        _counter["n"] += 1
        return f"test_webhook_id_{_counter['n']}"

    def async_generate_url(hass: Any, webhook_id: str) -> str:
        return f"https://example.nabu.casa/api/webhook/{webhook_id}"

    def async_register(
        hass: Any,
        domain: str,
        name: str,
        webhook_id: str,
        handler: Any,
        *,
        local_only: bool = True,
        allowed_methods: list[str] | None = None,
    ) -> None:
        hass._webhooks[webhook_id] = {
            "domain": domain,
            "name": name,
            "handler": handler,
            "local_only": local_only,
            "allowed_methods": allowed_methods,
        }

    def async_unregister(hass: Any, webhook_id: str) -> None:
        hass._webhooks.pop(webhook_id, None)

    ha_webhook.async_generate_id = async_generate_id  # type: ignore[attr-defined]
    ha_webhook.async_generate_url = async_generate_url  # type: ignore[attr-defined]
    ha_webhook.async_register = async_register  # type: ignore[attr-defined]
    ha_webhook.async_unregister = async_unregister  # type: ignore[attr-defined]
    sys.modules["homeassistant.components.webhook"] = ha_webhook
    sys.modules["homeassistant.components"].webhook = ha_webhook  # type: ignore[attr-defined]

    # homeassistant.helpers.aiohttp_client
    ha_http = types.ModuleType("homeassistant.helpers.aiohttp_client")

    def async_get_clientsession(hass: Any) -> Any:
        return types.SimpleNamespace()

    ha_http.async_get_clientsession = async_get_clientsession  # type: ignore[attr-defined]
    sys.modules["homeassistant.helpers.aiohttp_client"] = ha_http
