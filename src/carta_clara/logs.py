"""Structured logs: one JSON object per line, with metrics and codes only.

Nothing here may carry letter text. Callers pass values produced by the code (enums, numbers,
model ids), never text from a letter, from the model or from an exception message.
"""

import json
import logging
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path

_HANDLER_NAME = "carta_clara_json"

_QUIET_LOGGERS = {
    # Debug logs of the SDK include the request body; this also overrides `ANTHROPIC_LOG`.
    "anthropic": logging.WARNING,
    "httpx": logging.WARNING,
    "httpx2": logging.WARNING,
    # Its warnings quote pieces of the PDF.
    "pdfminer": logging.CRITICAL,
    # Harmless but noisy: one plain-text warning per entity type it does not map.
    "presidio-analyzer": logging.ERROR,
    # At INFO it logs the IP and the URL of WebSocket handshakes, outside the access log.
    "uvicorn.error": logging.WARNING,
}


def log_event(
    logger: logging.Logger, event: str, *, level: int = logging.INFO, **fields: object
) -> None:
    """Log `event` and its `fields` as one JSON line."""
    if logger.isEnabledFor(level):
        time = datetime.now(UTC).isoformat(timespec="milliseconds")
        record = {"time": time, "level": logging.getLevelName(level), "event": event, **fields}
        logger.log(level, "%s", json.dumps(record, ensure_ascii=False))


def locations(exc: Exception, depth: int = 8) -> list[str]:
    """The innermost frames as `file:line function`: no source, no values, no message."""
    frames = list(traceback.walk_tb(exc.__traceback__))[-depth:]
    return [
        f"{Path(frame.f_code.co_filename).name}:{line} {frame.f_code.co_name}"
        for frame, line in frames
    ]


def configure_logging() -> None:
    """Send the app's events to stderr and silence loggers that may carry content or IPs.

    Safe to call more than once. The access log is turned off because it records the
    visitor's IP address, which is personal data.
    """
    app_logger = logging.getLogger("carta_clara")
    app_logger.setLevel(logging.INFO)
    for previous in list(app_logger.handlers):
        if previous.get_name() == _HANDLER_NAME:
            app_logger.removeHandler(previous)
    handler = logging.StreamHandler(sys.stderr)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(logging.Formatter("%(message)s"))
    app_logger.addHandler(handler)

    for name, level in _QUIET_LOGGERS.items():
        logging.getLogger(name).setLevel(level)
    logging.getLogger("uvicorn.access").disabled = True
