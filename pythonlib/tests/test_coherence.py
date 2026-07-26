import json
from pathlib import Path

import pytest

from camoufox.coherence import (
    CanonicalIdentity,
    FingerprintCoherenceError,
    IdentitySource,
    normalize_identity,
    validate_identity,
)
from camoufox.fingerprints import generate_context_fingerprint, generate_context_identity
from camoufox.utils import validate_config_coherence


def test_normalize_identity_preserves_explicit_keys_and_sources():
    identity = normalize_identity(
        {
            "navigator.userAgent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) "
                "Gecko/20100101 Firefox/152.0"
            ),
            "navigator.platform": "Win32",
        },
        explicit_keys={"navigator.platform"},
        sources={"navigator.userAgent": IdentitySource.GENERATED},
    )

    assert isinstance(identity, CanonicalIdentity)
    assert identity.explicit_keys == frozenset({"navigator.platform"})
    assert identity.sources["navigator.platform"] is IdentitySource.USER
    assert identity.sources["navigator.userAgent"] is IdentitySource.GENERATED


def test_normalize_identity_deeply_freezes_values():
    original = {
        "navigator.languages": ["en-GB", "en"],
        "webGl:parameters": {"3379": 16384},
    }

    identity = normalize_identity(original, explicit_keys=set())
    original["navigator.languages"].append("fr")
    original["webGl:parameters"]["3379"] = 1

    assert identity.values["navigator.languages"] == ("en-GB", "en")
    assert identity.values["webGl:parameters"]["3379"] == 16384
    with pytest.raises(TypeError):
        identity.values["webGl:parameters"]["3379"] = 1


def test_normalize_identity_reports_all_invalid_property_types():
    with pytest.raises(FingerprintCoherenceError) as exc:
        normalize_identity(
            {
                "navigator.platform": 42,
                "screen.width": -1,
                "window.devicePixelRatio": "two",
            },
            explicit_keys={
                "navigator.platform",
                "screen.width",
                "window.devicePixelRatio",
            },
        )

    assert [(issue.code, issue.keys) for issue in exc.value.issues] == [
        ("invalid_type", ("navigator.platform",)),
        ("invalid_type", ("screen.width",)),
        ("invalid_type", ("window.devicePixelRatio",)),
    ]


def test_normalize_identity_accepts_integral_float_for_integer_schema():
    identity = normalize_identity(
        {
            "screen.width": 1920.0,
            "window.screenX": -1.0,
        },
        explicit_keys=set(),
    )

    assert identity.values["screen.width"] == 1920.0
    assert identity.values["window.screenX"] == -1.0


@pytest.mark.parametrize(
    ("code", "values"),
    [
        (
            "os_ua_platform_mismatch",
            {
                "navigator.userAgent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) "
                    "Gecko/20100101 Firefox/152.0"
                ),
                "navigator.platform": "MacIntel",
            },
        ),
        (
            "locale_language_mismatch",
            {
                "locale:language": "fr",
                "navigator.language": "en-GB",
            },
        ),
        (
            "window_exceeds_screen",
            {
                "screen.width": 1280,
                "screen.height": 720,
                "window.outerWidth": 1440,
                "window.outerHeight": 900,
            },
        ),
        (
            "viewport_exceeds_window",
            {
                "window.outerWidth": 1280,
                "window.outerHeight": 720,
                "window.innerWidth": 1400,
                "window.innerHeight": 800,
            },
        ),
        (
            "webrtc_ip_family_conflict",
            {"webrtc:ipv4": "2001:db8::1"},
        ),
        (
            "firefox_version_mismatch",
            {
                "navigator.userAgent": (
                    "Mozilla/5.0 (X11; Linux x86_64; rv:151.0) "
                    "Gecko/20100101 Firefox/151.0"
                ),
                "headers.User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64; rv:152.0) "
                    "Gecko/20100101 Firefox/152.0"
                ),
            },
        ),
    ],
)
def test_validate_identity_rejects_cross_surface_contradictions(code, values):
    identity = normalize_identity(values, explicit_keys=set(values))

    with pytest.raises(FingerprintCoherenceError) as exc:
        validate_identity(identity)

    assert code in {issue.code for issue in exc.value.issues}


@pytest.mark.parametrize(
    "values",
    [
        {
            "navigator.userAgent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) "
                "Gecko/20100101 Firefox/152.0"
            ),
            "headers.User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) "
                "Gecko/20100101 Firefox/152.0"
            ),
            "navigator.platform": "Win32",
            "navigator.language": "en-GB",
            "locale:language": "en",
            "screen.width": 1920,
            "screen.height": 1080,
            "window.outerWidth": 1280,
            "window.outerHeight": 900,
            "window.innerWidth": 1264,
            "window.innerHeight": 820,
            "window.devicePixelRatio": 1.0,
            "webrtc:ipv4": "203.0.113.8",
        },
        {
            "navigator.userAgent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:152.0) "
                "Gecko/20100101 Firefox/152.0"
            ),
            "navigator.platform": "MacIntel",
            "navigator.language": "fr-FR",
            "locale:language": "fr",
            "screen.width": 1512,
            "screen.height": 982,
            "window.outerWidth": 1200,
            "window.outerHeight": 800,
            "window.innerWidth": 1200,
            "window.innerHeight": 720,
            "window.devicePixelRatio": 2.0,
        },
        {
            "navigator.userAgent": (
                "Mozilla/5.0 (X11; Linux x86_64; rv:152.0) "
                "Gecko/20100101 Firefox/152.0"
            ),
            "navigator.platform": "Linux x86_64",
            "navigator.language": "de-DE",
            "locale:language": "de",
            "screen.width": 1920,
            "screen.height": 1080,
            "window.outerWidth": 1365,
            "window.outerHeight": 900,
            "window.innerWidth": 1349,
            "window.innerHeight": 820,
            "window.devicePixelRatio": 1.0,
            "webrtc:ipv6": "2001:db8::1",
        },
    ],
)
def test_validate_identity_accepts_coherent_platform_fixtures(values):
    validate_identity(normalize_identity(values, explicit_keys=set()))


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


def test_generate_context_fingerprint_rejects_explicit_contradiction():
    with pytest.raises(FingerprintCoherenceError) as exc:
        generate_context_fingerprint(
            preset=_windows_preset(),
            ff_version="152",
            config_overrides={"navigator.platform": "MacIntel"},
        )

    assert "os_ua_platform_mismatch" in {
        issue.code for issue in exc.value.issues
    }


def test_generate_context_identity_returns_validated_canonical_values():
    identity = generate_context_identity(
        preset=_windows_preset(),
        ff_version="152",
        config_overrides={"navigator.hardwareConcurrency": 12},
    )

    assert isinstance(identity, CanonicalIdentity)
    assert identity.values["navigator.hardwareConcurrency"] == 12
    assert identity.explicit_keys == frozenset({"navigator.hardwareConcurrency"})


def test_generated_context_identity_tracks_generated_sources():
    identity = generate_context_identity(os="windows", ff_version="152")

    assert identity.sources
    assert set(identity.sources.values()) == {IdentitySource.GENERATED}


@pytest.mark.parametrize(
    "preset_path",
    [
        Path(__file__).parents[1] / "camoufox" / "fingerprint-presets.json",
        Path(__file__).parents[1] / "camoufox" / "fingerprint-presets-v150.json",
    ],
)
def test_all_bundled_presets_are_coherent(preset_path):
    document = json.loads(preset_path.read_text())
    firefox_version = (
        preset_path.stem.removeprefix("fingerprint-presets-v")
        if "-v" in preset_path.stem
        else "147"
    )

    for presets in document["presets"].values():
        for preset in presets:
            identity = generate_context_identity(
                preset=preset,
                ff_version=firefox_version,
            )
            validate_identity(identity)


def test_process_wide_config_uses_the_same_coherence_rules():
    with pytest.raises(FingerprintCoherenceError) as exc:
        validate_config_coherence(
            {
                "navigator.userAgent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:152.0) "
                    "Gecko/20100101 Firefox/152.0"
                ),
                "navigator.platform": "MacIntel",
            },
            explicit_keys={"navigator.userAgent", "navigator.platform"},
        )

    assert exc.value.issues[0].code == "os_ua_platform_mismatch"
