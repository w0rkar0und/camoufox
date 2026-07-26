import asyncio

import camoufox.sync_api as sync_api
import camoufox.fingerprints as fingerprints
import pytest
from camoufox.async_api import AsyncNewContext
from camoufox.context_config import (
    CONTEXT_TOKEN_PREFIX,
    ContextRegistry,
    bind_context_registry,
    get_context_registry,
)
from camoufox.sync_api import Camoufox, NewContext


def _windows_preset():
    return {
        "navigator": {
            "userAgent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) "
                "Gecko/20100101 Firefox/152.0"
            ),
            "platform": "Win32",
            "hardwareConcurrency": 8,
        },
        "screen": {
            "width": 1920,
            "height": 1080,
            "availWidth": 1920,
            "availHeight": 1040,
            "colorDepth": 24,
        },
        "webgl": {
            "unmaskedVendor": "Google Inc. (NVIDIA)",
            "unmaskedRenderer": "ANGLE (NVIDIA GeForce)",
        },
    }


class SyncContext:
    def add_init_script(self, script):
        raise AssertionError("fingerprint init scripts are forbidden")


class SyncBrowser:
    def __init__(self):
        self.options = None

    def new_context(self, **options):
        self.options = options
        return SyncContext()


class AsyncContext:
    async def add_init_script(self, script):
        raise AssertionError("fingerprint init scripts are forbidden")


class AsyncBrowser:
    def __init__(self):
        self.options = None

    async def new_context(self, **options):
        self.options = options
        return AsyncContext()


def test_sync_new_context_registers_native_identity_without_init_script(tmp_path):
    browser = SyncBrowser()
    registry = ContextRegistry(tmp_path)
    bind_context_registry(browser, registry)

    context = NewContext(
        browser,
        preset=_windows_preset(),
        ff_version="152",
        webrtc_ip="203.0.113.8",
        timezone_id="Europe/London",
    )

    token = browser.options["timezone_id"]
    assert token.startswith(CONTEXT_TOKEN_PREFIX)
    payload = registry.consume_for_test(token)
    assert payload["timezoneId"] == "Europe/London"
    assert payload["fingerprint"]["navigator.platform"] == "Win32"
    assert payload["fingerprint"]["webrtc:ipv4"] == "203.0.113.8"
    assert isinstance(context, SyncContext)


def test_async_new_context_registers_native_identity_without_init_script(tmp_path):
    async def run():
        browser = AsyncBrowser()
        registry = ContextRegistry(tmp_path)
        bind_context_registry(browser, registry)

        context = await AsyncNewContext(
            browser,
            preset=_windows_preset(),
            ff_version="152",
            webrtc_ip="203.0.113.9",
            timezone_id="Europe/London",
        )

        token = browser.options["timezone_id"]
        assert token.startswith(CONTEXT_TOKEN_PREFIX)
        payload = registry.consume_for_test(token)
        assert payload["timezoneId"] == "Europe/London"
        assert payload["fingerprint"]["navigator.platform"] == "Win32"
        assert payload["fingerprint"]["webrtc:ipv4"] == "203.0.113.9"
        assert isinstance(context, AsyncContext)

    asyncio.run(run())


def test_camoufox_binds_registry_to_started_browser(monkeypatch):
    class StartedBrowser:
        def close(self):
            pass

    browser = StartedBrowser()
    playwright = object()

    def enter(manager):
        manager._playwright = playwright
        return playwright

    monkeypatch.setattr(sync_api.PlaywrightContextManager, "__enter__", enter)
    monkeypatch.setattr(
        sync_api.PlaywrightContextManager,
        "__exit__",
        lambda manager, *args: None,
    )
    monkeypatch.setattr(
        sync_api,
        "NewBrowser",
        lambda received_playwright, **options: browser,
    )

    with Camoufox() as started:
        assert started is browser
        assert isinstance(get_context_registry(browser), ContextRegistry)


def test_sync_new_context_removes_payload_when_creation_fails(tmp_path):
    class FailingBrowser:
        def new_context(self, **options):
            raise RuntimeError("context creation failed")

    browser = FailingBrowser()
    bind_context_registry(browser, ContextRegistry(tmp_path))

    with pytest.raises(RuntimeError, match="context creation failed"):
        NewContext(
            browser,
            preset=_windows_preset(),
            ff_version="152",
        )

    assert list(tmp_path.glob("*.json")) == []


def test_async_new_context_removes_payload_when_creation_fails(tmp_path):
    class FailingBrowser:
        async def new_context(self, **options):
            raise RuntimeError("context creation failed")

    async def run():
        browser = FailingBrowser()
        bind_context_registry(browser, ContextRegistry(tmp_path))
        with pytest.raises(RuntimeError, match="context creation failed"):
            await AsyncNewContext(
                browser,
                preset=_windows_preset(),
                ff_version="152",
            )

    asyncio.run(run())
    assert list(tmp_path.glob("*.json")) == []


def test_context_fingerprint_generation_has_no_page_script():
    result = fingerprints.generate_context_fingerprint(
        preset=_windows_preset(),
        ff_version="152",
    )

    assert "init_script" not in result
    assert not hasattr(fingerprints, "_build_init_script")
