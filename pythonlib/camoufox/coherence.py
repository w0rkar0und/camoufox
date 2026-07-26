from __future__ import annotations

import copy
import ipaddress
import json
import re
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, FrozenSet, Mapping, Sequence, Tuple


class IdentitySource(str, Enum):
    USER = "user"
    PRESET = "preset"
    GENERATED = "generated"
    DERIVED = "derived"


@dataclass(frozen=True)
class CoherenceIssue:
    code: str
    message: str
    keys: Tuple[str, ...]


class FingerprintCoherenceError(ValueError):
    def __init__(self, issues: Sequence[CoherenceIssue]) -> None:
        self.issues = tuple(issues)
        super().__init__("; ".join(issue.message for issue in self.issues))


@dataclass(frozen=True)
class CanonicalIdentity:
    values: Mapping[str, Any]
    explicit_keys: FrozenSet[str]
    sources: Mapping[str, IdentitySource]


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


@lru_cache(maxsize=1)
def _repository_property_types() -> Mapping[str, str]:
    properties_path = Path(__file__).resolve().parents[2] / "settings" / "properties.json"
    if not properties_path.is_file():
        return MappingProxyType({})
    with properties_path.open(encoding="utf-8") as properties_file:
        properties = json.load(properties_file)
    return MappingProxyType(
        {entry["property"]: entry["type"] for entry in properties}
    )


def _matches_type(value: Any, expected_type: str) -> bool:
    if expected_type == "str":
        return isinstance(value, str)
    if expected_type == "int":
        return (
            isinstance(value, int)
            and not isinstance(value, bool)
        ) or (
            isinstance(value, float)
            and value.is_integer()
        )
    if expected_type == "uint":
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and (not isinstance(value, float) or value.is_integer())
            and value >= 0
        )
    if expected_type == "double":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "bool":
        return isinstance(value, bool)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "dict":
        return isinstance(value, dict)
    return False


def _type_issues(
    values: Mapping[str, Any],
    property_types: Mapping[str, str],
) -> tuple[CoherenceIssue, ...]:
    issues = []
    for key, value in values.items():
        expected_type = property_types.get(key)
        if expected_type is None or _matches_type(value, expected_type):
            continue
        issues.append(
            CoherenceIssue(
                code="invalid_type",
                message=(
                    f"Invalid type for {key}: expected {expected_type}, "
                    f"got {type(value).__name__}"
                ),
                keys=(key,),
            )
        )
    return tuple(issues)


def normalize_identity(
    values: Mapping[str, Any],
    explicit_keys: set[str] | frozenset[str],
    *,
    sources: Mapping[str, IdentitySource] | None = None,
    property_types: Mapping[str, str] | None = None,
) -> CanonicalIdentity:
    copied = copy.deepcopy(dict(values))
    issues = _type_issues(
        copied,
        property_types if property_types is not None else _repository_property_types(),
    )
    if issues:
        raise FingerprintCoherenceError(issues)

    explicit = frozenset(explicit_keys)
    source_map = {
        key: (
            IdentitySource.USER
            if key in explicit
            else (sources or {}).get(key, IdentitySource.GENERATED)
        )
        for key in copied
    }
    return CanonicalIdentity(
        values=_freeze(copied),
        explicit_keys=explicit,
        sources=MappingProxyType(source_map),
    )


def _issue(code: str, message: str, *keys: str) -> CoherenceIssue:
    return CoherenceIssue(code=code, message=message, keys=tuple(keys))


def _ua_os(user_agent: str) -> str | None:
    if "Windows NT" in user_agent:
        return "windows"
    if "Macintosh" in user_agent or "Mac OS X" in user_agent:
        return "macos"
    if "Linux" in user_agent or "X11" in user_agent:
        return "linux"
    return None


def _platform_os(platform: str) -> str | None:
    if platform.startswith("Win"):
        return "windows"
    if platform.startswith("Mac"):
        return "macos"
    if platform.startswith("Linux"):
        return "linux"
    return None


def _check_os_ua_platform(identity: CanonicalIdentity) -> tuple[CoherenceIssue, ...]:
    values = identity.values
    user_agent = values.get("navigator.userAgent")
    platform = values.get("navigator.platform")
    if not isinstance(user_agent, str) or not isinstance(platform, str):
        return ()
    ua_os = _ua_os(user_agent)
    platform_os = _platform_os(platform)
    if ua_os is None or platform_os is None or ua_os == platform_os:
        return ()
    return (
        _issue(
            "os_ua_platform_mismatch",
            f"User agent presents {ua_os}, but navigator.platform presents {platform_os}",
            "navigator.userAgent",
            "navigator.platform",
        ),
    )


def _language_base(language: str) -> str:
    return re.split(r"[-_]", language, maxsplit=1)[0].lower()


def _check_locale_language(identity: CanonicalIdentity) -> tuple[CoherenceIssue, ...]:
    locale_language = identity.values.get("locale:language")
    navigator_language = identity.values.get("navigator.language")
    if not isinstance(locale_language, str) or not isinstance(navigator_language, str):
        return ()
    if _language_base(locale_language) == _language_base(navigator_language):
        return ()
    return (
        _issue(
            "locale_language_mismatch",
            "Locale language and navigator language use different base languages",
            "locale:language",
            "navigator.language",
        ),
    )


def _check_geometry(identity: CanonicalIdentity) -> tuple[CoherenceIssue, ...]:
    values = identity.values
    issues = []
    screen_width = values.get("screen.width")
    screen_height = values.get("screen.height")
    outer_width = values.get("window.outerWidth")
    outer_height = values.get("window.outerHeight")
    inner_width = values.get("window.innerWidth")
    inner_height = values.get("window.innerHeight")
    dpr = values.get("window.devicePixelRatio")

    if (
        isinstance(screen_width, (int, float))
        and isinstance(outer_width, (int, float))
        and outer_width > screen_width
    ) or (
        isinstance(screen_height, (int, float))
        and isinstance(outer_height, (int, float))
        and outer_height > screen_height
    ):
        issues.append(
            _issue(
                "window_exceeds_screen",
                "Outer window dimensions exceed screen dimensions",
                "screen.width",
                "screen.height",
                "window.outerWidth",
                "window.outerHeight",
            )
        )

    if (
        isinstance(outer_width, (int, float))
        and isinstance(inner_width, (int, float))
        and inner_width > outer_width
    ) or (
        isinstance(outer_height, (int, float))
        and isinstance(inner_height, (int, float))
        and inner_height > outer_height
    ):
        issues.append(
            _issue(
                "viewport_exceeds_window",
                "Inner window dimensions exceed outer window dimensions",
                "window.outerWidth",
                "window.outerHeight",
                "window.innerWidth",
                "window.innerHeight",
            )
        )

    if isinstance(dpr, (int, float)) and dpr <= 0:
        issues.append(
            _issue(
                "invalid_device_pixel_ratio",
                "Device pixel ratio must be greater than zero",
                "window.devicePixelRatio",
            )
        )
    return tuple(issues)


def _check_webrtc_addresses(identity: CanonicalIdentity) -> tuple[CoherenceIssue, ...]:
    issues = []
    for key, expected_version in (("webrtc:ipv4", 4), ("webrtc:ipv6", 6)):
        value = identity.values.get(key)
        if not isinstance(value, str):
            continue
        try:
            actual_version = ipaddress.ip_address(value).version
        except ValueError:
            actual_version = 0
        if actual_version != expected_version:
            issues.append(
                _issue(
                    "webrtc_ip_family_conflict",
                    f"{key} does not contain a valid IPv{expected_version} address",
                    key,
                )
            )
    return tuple(issues)


def _firefox_major(user_agent: str) -> int | None:
    match = re.search(r"\bFirefox/(\d+)", user_agent)
    return int(match.group(1)) if match else None


def _check_firefox_versions(identity: CanonicalIdentity) -> tuple[CoherenceIssue, ...]:
    navigator_ua = identity.values.get("navigator.userAgent")
    header_ua = identity.values.get("headers.User-Agent")
    if not isinstance(navigator_ua, str) or not isinstance(header_ua, str):
        return ()
    navigator_major = _firefox_major(navigator_ua)
    header_major = _firefox_major(header_ua)
    if (
        navigator_major is None
        or header_major is None
        or navigator_major == header_major
    ):
        return ()
    return (
        _issue(
            "firefox_version_mismatch",
            "Navigator and HTTP header user agents report different Firefox versions",
            "navigator.userAgent",
            "headers.User-Agent",
        ),
    )


def validate_identity(identity: CanonicalIdentity) -> None:
    checks = (
        _check_os_ua_platform,
        _check_locale_language,
        _check_geometry,
        _check_webrtc_addresses,
        _check_firefox_versions,
    )
    issues = tuple(issue for check in checks for issue in check(identity))
    if issues:
        raise FingerprintCoherenceError(issues)
