"""和 GitHub 上的正式发布打交道：查最新版本、查一个版本的安装包、下载安装包。

地址、重定向、大小与摘要的规则只有这一份。出错时抛 ValueError，内容是可以直接翻译给用户看的键；取消时抛 InterruptedError。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import http.client
import json
import re
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..utils.app_info import APP_NAME, APP_VERSION

RELEASES_URL = "https://github.com/KpTanl/OpenPictureStudio/releases"
DOWNLOAD_URL = RELEASES_URL + "/latest"
_RELEASE_API = "https://api.github.com/repos/KpTanl/OpenPictureStudio/releases/tags/v"
_FILE_HOSTS = ("release-assets.githubusercontent.com", "objects.githubusercontent.com")
_REDIRECTS = (301, 302, 303, 307, 308)
_MIB = 1024 * 1024
_VERSION = re.compile(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}")
_DIGEST = re.compile(r"sha256:([0-9a-f]{64})")


def is_version(value):
    return isinstance(value, str) and _VERSION.fullmatch(value) is not None


def version_parts(value):
    if not is_version(value):
        raise ValueError("update.error.version")
    return tuple(int(part) for part in value.split("."))


def newer(value, current=APP_VERSION):
    return version_parts(value) > version_parts(current)


def release_page(version):
    return f"{RELEASES_URL}/tag/v{version}"


@dataclass(frozen=True)
class Installer:
    """一个正式版的安装包；sha256 是 GitHub 收到文件时自己算的。"""

    version: str
    size: int
    sha256: str

    @property
    def name(self):
        return f"{APP_NAME}-{self.version}-setup.exe"

    @property
    def url(self):
        return f"{RELEASES_URL}/download/v{self.version}/{self.name}"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@contextmanager
def _open(url, is_cancelled, *, accept="*/*", timeout=30):
    """打开一个地址，不跟随重定向；3xx 和 4xx 也作为应答交给调用方判断。"""
    if is_cancelled():
        raise InterruptedError
    request = Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}", "Accept": accept})
    response = None
    try:
        try:
            response = build_opener(_NoRedirect()).open(request, timeout=timeout)
        except HTTPError as error:
            response = error
        if is_cancelled():
            raise InterruptedError
        if response.code == 404:
            raise ValueError("update.error.unavailable")
        yield response
    except InterruptedError:
        raise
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


def query_version(is_cancelled):
    """最新正式版的版本号，取自 releases/latest 跳转到的 tag。"""
    with _open(DOWNLOAD_URL, is_cancelled, timeout=10) as response:
        if response.code != 302:
            raise ValueError("update.error.response")
        location = response.headers.get("Location", "")
        if len(location) > 512 or not location.startswith(release_page("")):
            raise ValueError("update.error.response")
        version = location[len(release_page("")):]
        version_parts(version)
        return version


def find_installer(version, is_cancelled):
    """这个版本的安装包。发布信息里有一项和预期不同，就当作无效结果。"""
    if not newer(version):
        raise ValueError("update.error.version")
    with _open(_RELEASE_API + version, is_cancelled, accept="application/vnd.github+json") as response:
        body = response.read(_MIB + 1)
        if response.code != 200 or len(body) > _MIB:
            raise ValueError("update.error.response")
        try:
            release = json.loads(body)
            name = Installer(version, 0, "").name
            files = [asset for asset in release["assets"] if asset["name"] == name]
            if release["tag_name"] != "v" + version or release["draft"] or release["prerelease"] or len(files) != 1:
                raise ValueError("update.error.unavailable")
            digest, size = _DIGEST.fullmatch(files[0]["digest"]), files[0]["size"]
            if digest is None or type(size) is not int or not _MIB <= size <= 512 * _MIB:
                raise ValueError("update.error.response")
            installer = Installer(version, size, digest[1])
            if files[0]["browser_download_url"] != installer.url:
                raise ValueError("update.error.response")
            return installer
        except (KeyError, TypeError) as error:
            raise ValueError("update.error.response") from error


def installer_chunks(installer, is_cancelled):
    """逐块给出安装包的内容；全部给完时大小和 SHA-256 都已核对过。"""
    url = installer.url
    for _ in range(4):
        with _open(url, is_cancelled) as response:
            if response.code in _REDIRECTS:
                url = response.headers.get("Location", "")
                target = urlsplit(url)
                if target.scheme != "https" or target.netloc not in _FILE_HOSTS:
                    raise ValueError("update.error.response")
                continue
            if response.code != 200:
                raise ValueError("update.error.response")
            digest, received = hashlib.sha256(), 0
            while chunk := response.read1(_MIB // 16):
                if is_cancelled():
                    raise InterruptedError
                received += len(chunk)
                if received > installer.size:
                    raise ValueError("update.error.verification")
                digest.update(chunk)
                yield chunk
            if received < installer.size:
                raise ValueError("update.error.network")
            if digest.hexdigest() != installer.sha256:
                raise ValueError("update.error.verification")
            return
    raise ValueError("update.error.response")
