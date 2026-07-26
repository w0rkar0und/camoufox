from __future__ import annotations

import json
import os
import secrets
import threading
import weakref
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, TypeVar


CONTEXT_TOKEN_PREFIX = "__CAMOUFOX_CONTEXT__:"
_TOKEN_HEX_LENGTH = 32
_DRIVER_ENV_LOCK = threading.Lock()
_ACTIVE_REGISTRY: ContextVar[str | None] = ContextVar(
    "camoufox_active_context_registry",
    default=None,
)
_DRIVER_ENV_INSTALLED = False
_ORIGINAL_DRIVER_ENV: Callable[[], dict[str, str]] | None = None
_BROWSER_REGISTRIES: weakref.WeakKeyDictionary[Any, ContextRegistry]
_Result = TypeVar("_Result")


def _json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    return value


class ContextRegistry:
    def __init__(self, directory: Path | str) -> None:
        self.directory = Path(directory).resolve()
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)

    def register(
        self,
        *,
        fingerprint: Mapping[str, Any],
        timezone_id: str | None,
    ) -> str:
        token_id = secrets.token_hex(_TOKEN_HEX_LENGTH // 2)
        token = f"{CONTEXT_TOKEN_PREFIX}{token_id}"
        payload = {
            "fingerprint": _json_value(fingerprint),
            "timezoneId": timezone_id,
        }
        payload_path = self.payload_path(token)
        descriptor = os.open(
            payload_path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as payload_file:
                json.dump(payload, payload_file, separators=(",", ":"))
        except BaseException:
            payload_path.unlink(missing_ok=True)
            raise
        return token

    def payload_path(self, token: str) -> Path:
        if not token.startswith(CONTEXT_TOKEN_PREFIX):
            raise ValueError("Invalid Camoufox context token")
        token_id = token.removeprefix(CONTEXT_TOKEN_PREFIX)
        if (
            len(token_id) != _TOKEN_HEX_LENGTH
            or any(character not in "0123456789abcdef" for character in token_id)
        ):
            raise ValueError("Invalid Camoufox context token")
        return self.directory / f"{token_id}.json"

    def consume_for_test(self, token: str) -> dict[str, Any]:
        payload_path = self.payload_path(token)
        with payload_path.open(encoding="utf-8") as payload_file:
            payload = json.load(payload_file)
        payload_path.unlink()
        return payload

    def discard(self, token: str) -> None:
        self.payload_path(token).unlink(missing_ok=True)


_BROWSER_REGISTRIES = weakref.WeakKeyDictionary()


def driver_hook_environment(
    *,
    registry_dir: Path | str,
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    environment = dict(os.environ if environ is None else environ)
    hook_path = Path(__file__).with_name("playwright_hook.js").resolve()
    require_option = f"--require={hook_path}"
    existing_options = environment.get("NODE_OPTIONS", "").strip()
    environment["NODE_OPTIONS"] = (
        f"{existing_options} {require_option}".strip()
    )
    environment["CAMOUFOX_CONTEXT_REGISTRY"] = str(Path(registry_dir).resolve())
    return environment


@contextmanager
def activate_driver_hook(registry_dir: Path | str):
    _install_driver_environment_hook()
    token = _ACTIVE_REGISTRY.set(str(Path(registry_dir).resolve()))
    try:
        yield
    finally:
        _ACTIVE_REGISTRY.reset(token)


def _install_driver_environment_hook() -> None:
    global _DRIVER_ENV_INSTALLED, _ORIGINAL_DRIVER_ENV
    if _DRIVER_ENV_INSTALLED:
        return
    with _DRIVER_ENV_LOCK:
        if _DRIVER_ENV_INSTALLED:
            return
        from playwright._impl import _transport

        _ORIGINAL_DRIVER_ENV = _transport.get_driver_env

        def camoufox_driver_environment() -> dict[str, str]:
            assert _ORIGINAL_DRIVER_ENV is not None
            environment = _ORIGINAL_DRIVER_ENV()
            registry_dir = _ACTIVE_REGISTRY.get()
            if registry_dir is None:
                return environment
            return driver_hook_environment(
                registry_dir=registry_dir,
                environ=environment,
            )

        _transport.get_driver_env = camoufox_driver_environment
        _DRIVER_ENV_INSTALLED = True


def bind_context_registry(browser: Any, registry: ContextRegistry) -> None:
    _BROWSER_REGISTRIES[browser] = registry


def get_context_registry(browser: Any) -> ContextRegistry:
    try:
        return _BROWSER_REGISTRIES[browser]
    except KeyError as error:
        raise RuntimeError(
            "Native context fingerprints require a browser started through "
            "Camoufox or AsyncCamoufox"
        ) from error


def start_with_driver_hook(
    registry: ContextRegistry,
    start: Callable[[], _Result],
) -> _Result:
    with activate_driver_hook(registry.directory):
        return start()


async def async_start_with_driver_hook(
    registry: ContextRegistry,
    start: Callable[[], Awaitable[_Result]],
) -> _Result:
    with activate_driver_hook(registry.directory):
        return await start()
