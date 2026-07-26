import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from camoufox.context_config import (
    CONTEXT_TOKEN_PREFIX,
    ContextRegistry,
    activate_driver_hook,
    bind_context_registry,
    driver_hook_environment,
    get_context_registry,
    start_with_driver_hook,
    async_start_with_driver_hook,
)


def test_registry_writes_private_single_use_payload(tmp_path):
    registry = ContextRegistry(tmp_path)

    token = registry.register(
        fingerprint={
            "navigator.platform": "Win32",
            "navigator.languages": ("en-GB", "en"),
        },
        timezone_id="Europe/London",
    )

    assert token.startswith(CONTEXT_TOKEN_PREFIX)
    payload_path = registry.payload_path(token)
    assert stat.S_IMODE(payload_path.stat().st_mode) == 0o600
    assert json.loads(payload_path.read_text()) == {
        "fingerprint": {
            "navigator.platform": "Win32",
            "navigator.languages": ["en-GB", "en"],
        },
        "timezoneId": "Europe/London",
    }

    assert registry.consume_for_test(token)["fingerprint"]["navigator.platform"] == "Win32"
    assert not payload_path.exists()
    with pytest.raises(FileNotFoundError):
        registry.consume_for_test(token)


def test_registry_rejects_tokens_outside_its_namespace(tmp_path):
    registry = ContextRegistry(tmp_path)

    with pytest.raises(ValueError, match="Invalid Camoufox context token"):
        registry.payload_path("../../escape")


def test_driver_hook_environment_appends_existing_node_options(tmp_path):
    environment = driver_hook_environment(
        registry_dir=tmp_path,
        environ={"NODE_OPTIONS": "--trace-warnings", "KEEP": "yes"},
    )

    assert environment["KEEP"] == "yes"
    assert environment["CAMOUFOX_CONTEXT_REGISTRY"] == str(tmp_path.resolve())
    assert environment["NODE_OPTIONS"].startswith("--trace-warnings ")
    assert "--require=" in environment["NODE_OPTIONS"]
    assert "playwright_hook.js" in environment["NODE_OPTIONS"]


def test_driver_hook_matches_the_supported_playwright_bundle():
    from playwright._impl._driver import compute_driver_executable

    node_path, cli_path = compute_driver_executable()
    core_bundle = Path(cli_path).parent / "lib" / "coreBundle.js"
    hook_path = (
        Path(__file__).parents[1] / "camoufox" / "playwright_hook.js"
    )

    result = subprocess.run(
        [node_path, str(hook_path), "--check", str(core_bundle)],
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, "CAMOUFOX_HOOK_CHECK_ONLY": "1"},
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "contextCreationMatches": 1,
        "hookInstalled": True,
        "selfContainedRuntimeImports": True,
    }


def test_driver_hook_activation_restores_process_environment(tmp_path, monkeypatch):
    from playwright._impl import _transport

    monkeypatch.setenv("NODE_OPTIONS", "--trace-warnings")
    monkeypatch.delenv("CAMOUFOX_CONTEXT_REGISTRY", raising=False)

    with activate_driver_hook(tmp_path):
        driver_environment = _transport.get_driver_env()
        assert driver_environment["NODE_OPTIONS"].startswith("--trace-warnings ")
        assert driver_environment["CAMOUFOX_CONTEXT_REGISTRY"] == str(
            tmp_path.resolve()
        )

    assert os.environ["NODE_OPTIONS"] == "--trace-warnings"
    assert "CAMOUFOX_CONTEXT_REGISTRY" not in os.environ


def test_registry_can_be_bound_to_a_browser_lifetime(tmp_path):
    class Browser:
        pass

    browser = Browser()
    registry = ContextRegistry(tmp_path)

    bind_context_registry(browser, registry)

    assert get_context_registry(browser) is registry


def test_start_with_driver_hook_wraps_driver_startup(tmp_path):
    from playwright._impl import _transport

    registry = ContextRegistry(tmp_path)

    observed = start_with_driver_hook(
        registry,
        lambda: (
            _transport.get_driver_env()["CAMOUFOX_CONTEXT_REGISTRY"],
            "playwright_hook.js" in _transport.get_driver_env()["NODE_OPTIONS"],
        ),
    )

    assert observed == (str(tmp_path.resolve()), True)


def test_async_start_with_driver_hook_wraps_driver_startup(tmp_path):
    import asyncio
    from playwright._impl import _transport

    registry = ContextRegistry(tmp_path)

    async def start():
        return (
            _transport.get_driver_env()["CAMOUFOX_CONTEXT_REGISTRY"],
            "playwright_hook.js" in _transport.get_driver_env()["NODE_OPTIONS"],
        )

    observed = asyncio.run(async_start_with_driver_hook(registry, start))

    assert observed == (str(tmp_path.resolve()), True)


def test_concurrent_async_driver_startups_keep_registries_isolated(tmp_path):
    import asyncio
    from playwright._impl import _transport

    registry_a = ContextRegistry(tmp_path / "a")
    registry_b = ContextRegistry(tmp_path / "b")
    a_started = asyncio.Event()
    b_started = asyncio.Event()

    async def start_a():
        a_started.set()
        await b_started.wait()
        return _transport.get_driver_env()["CAMOUFOX_CONTEXT_REGISTRY"]

    async def start_b():
        await a_started.wait()
        b_started.set()
        await asyncio.sleep(0)
        return _transport.get_driver_env()["CAMOUFOX_CONTEXT_REGISTRY"]

    async def run():
        return await asyncio.gather(
            async_start_with_driver_hook(registry_a, start_a),
            async_start_with_driver_hook(registry_b, start_b),
        )

    observed_a, observed_b = asyncio.run(run())

    assert observed_a == str(registry_a.directory)
    assert observed_b == str(registry_b.directory)
