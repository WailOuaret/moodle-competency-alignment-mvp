"""Service configuration, read from the environment.

Model-provider secrets (``GEMINI_API_KEY``, ``OLLAMA_HOST``) are deliberately not
part of these settings. The research engine reads them itself, and they never
leave this process.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_FILE = REPOSITORY_ROOT / ".env"

# Only these variables are taken from an env file. The repository .env also
# holds Moodle database credentials and a Moodle web-service token for the
# research scripts. The service must never receive those, so everything outside
# this list is ignored.
ENV_FILE_PREFIXES = ("ALIGNMENT_",)
ENV_FILE_NAMES = frozenset(
    {"GEMINI_API_KEY", "GEMINI_MODEL", "OLLAMA_HOST", "OLLAMA_MODEL"}
)

BACKENDS = ("gemini", "ollama", "mock")

# Corrected-F2 runtime modes. "off" is the default; the experimental mode is a
# shadow configuration that only changes the persisted maintenance selection.
F2_MODES = ("off", "corrected-experimental-shadow")
DEFAULT_BACKEND = "gemini"

# A short shared secret is easy to guess, so a configured token must be long.
MIN_TOKEN_LENGTH = 16

DEFAULT_MAX_BODY_BYTES = 2_000_000
MIN_MAX_BODY_BYTES = 1_000
MAX_MAX_BODY_BYTES = 50_000_000

# JSON analyses stay at the small limit above. Extraction is a separate upload:
# the file ceiling is 20 MiB, plus 1 MiB for the multipart boundary, part headers
# and the declared_format field. Measured overhead for a one-file form is a few
# kilobytes; the extra mebibyte is the margin, not a larger document.
DEFAULT_MAX_EXTRACT_BODY_BYTES = 20 * 1024 * 1024 + 1024 * 1024

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


class ConfigurationError(ValueError):
    """Raised when the environment holds an unusable service setting."""


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated service settings."""

    # repr=False: the token must never reach a log line through a dataclass repr.
    service_token: str | None = field(default=None, repr=False)
    maintenance_key: str | None = field(default=None, repr=False)
    maintenance_db: Path | None = None
    backend: str = DEFAULT_BACKEND
    model: str | None = None
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    max_extract_body_bytes: int = DEFAULT_MAX_EXTRACT_BODY_BYTES
    enable_docs: bool = False
    log_level: str = "INFO"
    f2_mode: str = "off"
    f2_model_path: Path | None = None
    f2_model_sha256: str | None = None
    f2_models_root: Path | None = None
    f2_device: str = "cuda"
    # Layered, finite time budget (closure run 20261213T102215Z): one model attempt per fragment by default (no hidden
    # retries), a per-call timeout, and a whole-analysis deadline that must stay below the Moodle plugin request timeout.
    ollama_timeout_seconds: int = 90
    ollama_max_attempts: int = 1
    analysis_deadline_seconds: int = 240
    # Warm serving (opt-in): load the model at startup and keep it resident; /ready reports residency.
    ollama_preload: bool = False
    ollama_keep_alive: str | None = None

    @property
    def token_configured(self) -> bool:
        return bool(self.service_token)


def _integer(
    environ: Mapping[str, str],
    name: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    raw = environ.get(name, "").strip()

    if not raw:
        return default

    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer.") from exc

    if not minimum <= value <= maximum:
        raise ConfigurationError(
            f"{name} must be between {minimum} and {maximum}."
        )

    return value


def import_env_file(path: Path) -> None:
    """Copy the allow-listed variables of ``path`` into the process environment.

    Variables that are already set win, so the shell can override the file.
    """

    for name, value in dotenv_values(path).items():
        allowed = name.startswith(ENV_FILE_PREFIXES) or name in ENV_FILE_NAMES

        if allowed and value is not None and name not in os.environ:
            os.environ[name] = value


def load_settings(
    environ: Mapping[str, str] | None = None,
    *,
    env_file: Path | None = None,
) -> Settings:
    """Build settings from ``environ``.

    With no ``environ`` the process environment is used, after importing the
    allow-listed variables of the ``.env`` file (see ``import_env_file``).
    Passing ``environ`` explicitly never touches the file system, which keeps
    tests hermetic.
    """

    if environ is None:
        configured_file = os.environ.get("ALIGNMENT_ENV_FILE", "").strip()
        path = env_file or (
            Path(configured_file) if configured_file else DEFAULT_ENV_FILE
        )

        if path.exists():
            import_env_file(path)

        environ = os.environ

    token = environ.get("ALIGNMENT_SERVICE_TOKEN", "").strip() or None
    maintenance_key = environ.get("ALIGNMENT_MAINTENANCE_KEY", "").strip() or None

    if token is not None and len(token) < MIN_TOKEN_LENGTH:
        raise ConfigurationError(
            "ALIGNMENT_SERVICE_TOKEN must be at least "
            f"{MIN_TOKEN_LENGTH} characters."
        )

    backend = (
        environ.get("ALIGNMENT_BACKEND", "").strip().casefold()
        or DEFAULT_BACKEND
    )

    if backend not in BACKENDS:
        raise ConfigurationError(
            "ALIGNMENT_BACKEND must be one of: " + ", ".join(BACKENDS) + "."
        )

    f2_mode = environ.get("ALIGNMENT_F2_MODE", "").strip().casefold() or "off"
    if f2_mode not in F2_MODES:
        raise ConfigurationError("ALIGNMENT_F2_MODE must be one of: " + ", ".join(F2_MODES) + ".")
    f2_model_path = environ.get("ALIGNMENT_F2_MODEL_PATH", "").strip()
    f2_model_sha256 = environ.get("ALIGNMENT_F2_MODEL_SHA256", "").strip().lower()
    if f2_mode != "off" and (not f2_model_path or len(f2_model_sha256) != 64):
        raise ConfigurationError(
            "The corrected F2 mode requires ALIGNMENT_F2_MODEL_PATH and a 64-hex ALIGNMENT_F2_MODEL_SHA256."
        )
    f2_device = environ.get("ALIGNMENT_F2_DEVICE", "").strip() or "cuda"
    if f2_device not in ("cuda", "cpu"):
        raise ConfigurationError("ALIGNMENT_F2_DEVICE must be cuda or cpu.")
    keep_alive = environ.get("ALIGNMENT_OLLAMA_KEEP_ALIVE", "").strip() or None
    if keep_alive is not None and not re.fullmatch(r"(?:[1-9][0-9]{0,3}[smh])", keep_alive):
        raise ConfigurationError("ALIGNMENT_OLLAMA_KEEP_ALIVE must look like 30m, 2h or 600s.")

    return Settings(
        service_token=token,
        maintenance_key=maintenance_key,
        maintenance_db=Path(environ.get("ALIGNMENT_MAINTENANCE_DB", "").strip()).expanduser()
            if environ.get("ALIGNMENT_MAINTENANCE_DB", "").strip() else REPOSITORY_ROOT / "data" / "aareco-maintenance.sqlite",
        backend=backend,
        model=environ.get("ALIGNMENT_MODEL", "").strip() or None,
        max_body_bytes=_integer(
            environ,
            "ALIGNMENT_MAX_BODY_BYTES",
            DEFAULT_MAX_BODY_BYTES,
            minimum=MIN_MAX_BODY_BYTES,
            maximum=MAX_MAX_BODY_BYTES,
        ),
        max_extract_body_bytes=_integer(
            environ,
            "ALIGNMENT_MAX_EXTRACT_BODY_BYTES",
            DEFAULT_MAX_EXTRACT_BODY_BYTES,
            minimum=MIN_MAX_BODY_BYTES,
            maximum=MAX_MAX_BODY_BYTES,
        ),
        enable_docs=(
            environ.get("ALIGNMENT_ENABLE_DOCS", "").strip().casefold()
            in _TRUE_VALUES
        ),
        log_level=(
            environ.get("ALIGNMENT_LOG_LEVEL", "").strip().upper() or "INFO"
        ),
        f2_mode=f2_mode,
        f2_model_path=Path(f2_model_path).expanduser() if f2_model_path else None,
        f2_model_sha256=f2_model_sha256 or None,
        f2_models_root=Path(environ.get("ALIGNMENT_F2_MODELS_ROOT", "").strip() or "D:/AI/Models"),
        f2_device=f2_device,
        ollama_timeout_seconds=_integer(environ, "ALIGNMENT_OLLAMA_TIMEOUT_SECONDS", 90, minimum=10, maximum=900),
        ollama_max_attempts=_integer(environ, "ALIGNMENT_OLLAMA_MAX_ATTEMPTS", 1, minimum=1, maximum=6),
        analysis_deadline_seconds=_integer(environ, "ALIGNMENT_ANALYSIS_DEADLINE_SECONDS", 240, minimum=30, maximum=900),
        ollama_preload=environ.get("ALIGNMENT_OLLAMA_PRELOAD", "").strip().casefold() in _TRUE_VALUES,
        ollama_keep_alive=keep_alive,
    )
