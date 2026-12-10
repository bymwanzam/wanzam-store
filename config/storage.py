"""Static files with a version in their links, e.g. /static/css/storefront.css?v=3f9a1c2b.

The host tells browsers to keep /static/ files for a week, so after an update people kept the old styles with the
new pages (a broken layout). The version is taken from the file's contents, so it changes exactly when the file
does and browsers fetch the new copy at once. Worked out once per file per server process: restart after deploying.
"""
import hashlib
from functools import lru_cache
from pathlib import Path

from django.contrib.staticfiles import finders
from whitenoise.storage import CompressedStaticFilesStorage

VERSIONED = (".css", ".js")


@lru_cache(maxsize=512)
def _version(location, name):
    path = Path(location) / name
    if not path.is_file():
        path = finders.find(name)  # not collected yet (development, tests)
        if not path:
            return ""
        path = Path(path)
    return hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()[:10]


class VersionedStaticFilesStorage(CompressedStaticFilesStorage):
    def url(self, name):
        url = super().url(name)
        if name and name.split("?")[0].endswith(VERSIONED) and "?" not in url:
            version = _version(str(self.location), name)
            if version:
                url = f"{url}?v={version}"
        return url
