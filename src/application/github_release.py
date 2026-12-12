"""和 GitHub 上的正式发布打交道：查最新版本。地址与重定向规则只有这一份。"""

from __future__ import annotations

import http.client
import re
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..utils.app_info import APP_VERSION

DOWNLOAD_URL = "https://github.com/KpTanl/OpenPictureStudio/releases/latest"
_VERSION = re.compile(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}")


def is_version(value):
    return isinstance(value, str) and _VERSION.fullmatch(value) is not None


def version_parts(value):
    if not is_version(value):
        raise ValueError("update.error.version")
    return tuple(int(part) for part in value.split("."))


def newer(value, current=APP_VERSION):
    return version_parts(value) > version_parts(current)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def query_version(is_cancelled):
    if is_cancelled():
        raise InterruptedError
    request = Request(DOWNLOAD_URL, headers={"User-Agent": f"OpenPictureStudio/{APP_VERSION}"})
    response = None
    try:
        try:
            response = build_opener(_NoRedirect()).open(request, timeout=10)
        except HTTPError as error:
            response = error
        if is_cancelled():
            raise InterruptedError
        if response.code == 404:
            raise ValueError("update.error.unavailable")
        if response.code != 302:
            raise ValueError("update.error.response")
        location = response.headers.get("Location", "")
        if len(location) > 512:
            raise ValueError("update.error.response")
        url = urlsplit(location)
        prefix = "/KpTanl/OpenPictureStudio/releases/tag/v"
        if (url.scheme != "https" or url.netloc != "github.com" or url.query or url.fragment
                or not url.path.startswith(prefix)):
            raise ValueError("update.error.response")
        version = url.path[len(prefix):]
        version_parts(version)
        return version
    except URLError as error:
        reason = "certificate" if isinstance(error.reason, ssl.SSLError) else "network"
        raise ValueError(f"update.error.{reason}") from error
    except ValueError as error:
        if str(error).startswith("update.error."):
            raise
        raise ValueError("update.error.response") from error
    except (OSError, http.client.HTTPException) as error:
        raise ValueError("update.error.network") from error
    finally:
        if response is not None:
            response.close()
