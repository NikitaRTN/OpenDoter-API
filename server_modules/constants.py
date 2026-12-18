import time

from .config import CONSTANT_URLS, CONSTANTS
from .utils import download, log

CONSTANTS_MAX_AGE_SECONDS = 7 * 24 * 3600


def ensure_constants():
    now = time.time()
    for key, path in CONSTANTS.items():
        stale = (not path.exists() or path.stat().st_size < 1000 or (now - path.stat().st_mtime) > CONSTANTS_MAX_AGE_SECONDS)
        if stale:
            try:
                log(f"Refreshing constants: {key}")
                download(CONSTANT_URLS[key], path)
            except Exception as exc:
                if path.exists() and path.stat().st_size >= 1000:
                    log(f"Constants refresh failed for {key}, keeping existing file: {exc}")
                else:
                    raise

