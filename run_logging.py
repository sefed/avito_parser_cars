"""One UTF-8 log per invocation, with sensitive URL fields removed."""

import logging
import os
from pathlib import Path
import re
import sys
import time
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4


logger = logging.getLogger("avito_parser")
logger.addHandler(logging.NullHandler())
logger.propagate = False

URL_PATTERN = re.compile(r"\b(?:https?|socks5h?|postgres(?:ql)?)://[^\s<>\"']+", re.IGNORECASE)
SECRET_PATTERN = re.compile(
    r"\b(?:api[_-]?key|access[_-]?token|token|password|passwd|authorization|set-cookie|cookie)"
    r"\s*[:=]\s*[^\r\n]+", re.IGNORECASE,
)
LOG_NAME = re.compile(r"^run_\d{8}_\d{6}_\d{6}_\d+_[0-9a-f]{8}\.log$")
KEEP_LOGS = 10
KEEP_DAYS = 7


def prune_logs(directory, *, keep=KEEP_LOGS, days=KEEP_DAYS, current=None):
    """Delete only parser-owned regular logs directly inside the chosen folder."""
    root = Path(directory).resolve()
    current = Path(current).resolve() if current is not None else None
    candidates = []
    for path in root.glob("run_*.log"):
        try:
            if LOG_NAME.fullmatch(path.name) and not path.is_symlink() and path.is_file():
                if path.resolve().parent == root:
                    candidates.append((path.stat().st_mtime, path))
        except OSError:
            continue
    candidates.sort(key=lambda pair: (pair[0], pair[1].name), reverse=True)
    cutoff = time.time() - days * 86400
    removed = 0
    for index, (modified, path) in enumerate(candidates):
        if path == current:
            continue
        if index >= keep or modified < cutoff:
            try:
                path.unlink()
                removed += 1
            except OSError:
                # An active log in another Windows process may be locked.
                continue
    return removed


def safe_url(url):
    try:
        parts = urlsplit(str(url))
        if not parts.hostname:
            return "<URL>"
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        if parts.port:
            host += f":{parts.port}"
        # Keep paths only for known listing hosts. Provider paths may contain keys.
        path = parts.path if parts.hostname in {"avito.ru", "www.avito.ru", "m.avito.ru"} else ""
        return urlunsplit((parts.scheme, host, path, "", ""))
    except ValueError:
        return "<URL>"


def safe_text(text):
    text = URL_PATTERN.sub(lambda match: safe_url(match.group()), str(text))
    text = SECRET_PATTERN.sub("<секрет скрыт>", text)
    return text.replace("\r", "\\r").replace("\n", "\\n")


class SafeFormatter(logging.Formatter):
    def format(self, record):
        return safe_text(super().format(record))

    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds")


class RunFileHandler(logging.FileHandler):
    def handleError(self, record):
        # The standard implementation can dump raw record arguments to stderr.
        if not getattr(self, "write_failed", False):
            self.write_failed = True
            print("Не удалось записать событие в лог запуска.", file=sys.stderr)


class RunLog:
    def __init__(self, directory=Path("output/logs"), debug=False):
        self.directory = Path(directory)
        self.debug = debug

    def __enter__(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.path = self.directory / f"run_{stamp}_{os.getpid()}_{uuid4().hex[:8]}.log"
        self.handler = RunFileHandler(self.path, mode="x", encoding="utf-8")
        self.handler.setFormatter(SafeFormatter("%(asctime)s | %(levelname)s | %(message)s"))
        self.previous_handlers = logger.handlers[:]
        self.previous_level = logger.level
        logger.handlers = [self.handler]
        logger.setLevel(logging.DEBUG if self.debug else logging.INFO)
        removed = prune_logs(self.directory, current=self.path)
        if removed:
            logger.info("Очистка логов: удалено=%s хранить=%s срок=%s дней", removed, KEEP_LOGS, KEEP_DAYS)
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        logger.handlers = self.previous_handlers
        logger.setLevel(self.previous_level)
        self.handler.close()
