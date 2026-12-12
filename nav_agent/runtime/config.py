"""Secure environment loading and offline tool-script configuration."""

import os
import re
import shlex
import stat
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

from ..agent.provider import ProviderFailure, ProviderConfig, ToolCall, build_provider, validate_batch
from .files import open_regular, read_json

_KEYS = {
    "LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY", "LLM_TIMEOUT",
    "LLM_REASONING_EFFORT", "LLM_MOCK_SCRIPT", "LLM_REQUESTS_PER_MINUTE",
}
_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)")


class ConfigurationError(ValueError):
    """Safe configuration error without paths, credentials or raw input."""


def load_environment(path: Path, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    env = os.environ if environ is None else environ
    values = {}
    try:
        fd = open_regular(path, os.O_RDONLY)
    except FileNotFoundError:
        fd = None
    except OSError:
        raise ConfigurationError("Local .env could not be opened safely.") from None
    if fd is not None:
        try:
            with os.fdopen(fd, "rb") as stream:
                attrs = os.fstat(stream.fileno())
                raw = stream.read(65_537)
            if len(raw) > 65_536:
                raise ConfigurationError("Local .env exceeds the size limit.")
            for line in raw.decode("utf-8").splitlines():
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                match = _LINE.fullmatch(line)
                if not match:
                    raise ConfigurationError("Local .env contains an invalid assignment.")
                key, literal = match.groups()
                if key not in _KEYS:
                    continue
                parts = shlex.split(literal, comments=True)
                if len(parts) > 1 or key in values:
                    raise ConfigurationError("Local .env contains an invalid or duplicate LLM setting.")
                values[key] = parts[0] if parts else ""
            if values.get("LLM_API_KEY") and (stat.S_IMODE(attrs.st_mode) & 0o077):
                raise ConfigurationError("Remove group and other access from .env before loading credentials.")
        except ConfigurationError:
            raise
        except (ValueError, OSError):
            raise ConfigurationError("Local .env could not be read or contains invalid values.") from None
    return {**values, **{key: env[key] for key in _KEYS if key in env}}


def _mock_script(path: str) -> list:
    import json

    try:
        turns = read_json(Path(path))
        if not isinstance(turns, list) or len(turns) > 100:
            raise ValueError
        script = []
        for turn in turns:
            if turn == {"failure": "transient"}:
                script.append(ProviderFailure("PROVIDER_NETWORK_FAILURE", transient=True))
            elif turn == {"failure": "permanent"}:
                script.append(ProviderFailure("PROVIDER_NETWORK_FAILURE"))
            elif isinstance(turn, list):
                calls = tuple(ToolCall(item["id"], item["name"],
                                       json.dumps(item.get("arguments", {}), allow_nan=False))
                              for item in turn)
                validate_batch(calls)
                script.append(calls)
            else:
                raise ValueError
        return script
    except (OSError, ValueError, TypeError, AttributeError, KeyError, ProviderFailure, RecursionError):
        raise ConfigurationError("The offline mock script is missing or malformed.") from None


def configured_provider(env: Mapping[str, str], *, usage_sink=None, transport_sink=None, wait_sink=None):
    config = ProviderConfig.from_env(env)
    if config.kind == "mock":
        path = env.get("LLM_MOCK_SCRIPT")
        if not path:
            raise ConfigurationError("Set LLM_MOCK_SCRIPT to an offline tool script.")
        return build_provider(config, mock_script=_mock_script(path))
    try:
        hostname = urlsplit(config.base_url).hostname
    except ValueError:
        raise ConfigurationError("The provider API endpoint is invalid.") from None
    if (config.kind == "gemini" or hostname in {"api.openai.com", "generativelanguage.googleapis.com"}
            ) and not config.api_key:
        raise ConfigurationError("LLM_API_KEY is required for the selected hosted endpoint.")
    return build_provider(config, usage_sink=usage_sink, transport_sink=transport_sink, wait_sink=wait_sink)
