from pathlib import Path


REPOSITORY_ROOT = Path(__file__).parents[2]


def _source(path):
    return (REPOSITORY_ROOT / path).read_text()


def test_juggler_declares_context_fingerprint_command():
    protocol = _source("additions/juggler/protocol/Protocol.js")

    assert "'setContextFingerprint': {" in protocol
    assert "fingerprint: t.Any" in protocol


def test_browser_handler_routes_context_fingerprint_before_pages_exist():
    handler = _source("additions/juggler/protocol/BrowserHandler.js")

    assert "async ['Browser.setContextFingerprint']" in handler
    assert ".setContextFingerprint(fingerprint)" in handler


def test_browser_context_owns_immutable_fingerprint_lifecycle():
    registry = _source("additions/juggler/TargetRegistry.js")

    assert "this.contextFingerprint = null;" in registry
    assert "Context fingerprint already set" in registry
    assert "Context fingerprint locked after target creation" in registry
    assert "juggler:context-fingerprint-" in registry
    assert (
        "Services.ppmm.sharedData.delete(\n"
        "      'juggler:context-cookie-' + this.userContextId"
    ) in registry
    assert "Services.ppmm.sharedData.delete(" in registry


def test_juggler_applies_fingerprint_through_privileged_native_setters():
    registry = _source("additions/juggler/TargetRegistry.js")
    content = _source("additions/juggler/content/main.js")

    assert (
        "this.crossProcessCookie.settings.camoufoxFingerprint = "
        "this.contextFingerprint"
    ) in registry
    assert "camoufoxFingerprint: (fingerprint) =>" in content
    assert "args.some(value => value === undefined || value === null)" in content
    for setter in (
        "setFontSpacingSeed",
        "setAudioFingerprintSeed",
        "setCanvasSeed",
        "setNavigatorPlatform",
        "setNavigatorOscpu",
        "setNavigatorUserAgent",
        "setNavigatorHardwareConcurrency",
        "setWebGLVendor",
        "setWebGLRenderer",
        "setScreenDimensions",
        "setScreenColorDepth",
        "setTimezone",
        "setWebRTCIPv4",
        "setFontList",
        "setSpeechVoices",
    ):
        assert setter in content
