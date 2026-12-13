from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import logging
import math
import time

from .github_release import is_version, newer, query_version, version_parts
from .storage_paths import file_lock

logger = logging.getLogger(__name__)
MIN_INTERVAL = 10 * 60  # 两次自动查询至少隔这么久：反复重启、开多个窗口时不会连着查
RESULT_VALID = 24 * 60 * 60  # 查到的新版本提醒多久；断网太久就不再提醒
QUIET_SECONDS = 7 * 24 * 60 * 60  # 「7 天内不再提醒更新」


@dataclass(frozen=True)
class UpdateState:
    enabled: bool = True
    status: str = "idle"
    version: str = ""
    checked_at: float = 0
    error: str = ""
    warning: str = ""
    cached: bool = False
    busy: bool = False
    saving: bool = False
    notification: bool = False
    skipped_version: str = ""  # 「不再提醒这个版本的更新」记下的版本
    quiet_until: float = 0  # 「7 天内不再提醒更新」的到期时间，UTC 秒

    def skipping(self):
        """当前查到的版本是否被「不再提醒这个版本的更新」跳过；查到更新的版本时自动不再跳过。"""
        return bool(self.version) and self.version == self.skipped_version

    def quiet(self, now=None):
        return (time.time() if now is None else now) < self.quiet_until


class VersionCheckService:
    def __init__(self, store_factory, lock_path):
        self._store_factory = store_factory
        self._lock_path = lock_path

    @contextmanager
    def _store(self, is_cancelled):
        deadline = time.monotonic() + 5

        def cancelled():
            if is_cancelled():
                raise InterruptedError
            if time.monotonic() >= deadline:
                raise ValueError("update.error.settings")
            return False

        with file_lock(self._lock_path, blocking=True, is_cancelled=cancelled):
            cancelled()
            store = self._store_factory()
            store.sync()
            if not store.ok():
                raise ValueError("update.error.settings")
            yield store

    @staticmethod
    def _read(store):
        enabled = str(store.value("enabled", "true")).lower() in ("true", "1")
        version = str(store.value("latest_version", ""))
        try:
            version_parts(version)
            checked_at = float(store.value("last_success_utc", 0))
            if not math.isfinite(checked_at) or checked_at < 0 or checked_at > time.time():
                raise ValueError
        except (ValueError, TypeError):
            version, checked_at = "", 0
        skipped = str(store.value("skipped_version", ""))
        try:
            version_parts(skipped)
        except ValueError:
            skipped = ""
        try:
            quiet_until = float(store.value("quiet_until_utc", 0))
            if not math.isfinite(quiet_until) or quiet_until < 0 or quiet_until > time.time() + QUIET_SECONDS:
                raise ValueError
        except (ValueError, TypeError):
            quiet_until = 0
        return UpdateState(enabled=enabled, version=version, checked_at=checked_at, cached=bool(version),
                           skipped_version=skipped, quiet_until=quiet_until)

    @staticmethod
    def _save(store, values):
        for key, value in values.items():
            store.set_value(key, value)
        store.sync()
        if not store.ok():
            raise ValueError("update.error.settings")

    def load(self, is_cancelled):
        with self._store(is_cancelled) as store:
            return self._read(store)

    def save(self, values, is_cancelled):
        """保存提醒偏好：enabled、skipped_version（空串表示不跳过）、quiet_until_utc（0 表示不静默）。"""
        checks = {"enabled": lambda value: type(value) is bool,
                  "skipped_version": lambda value: value == "" or is_version(value),
                  "quiet_until_utc": lambda value: type(value) in (int, float) and math.isfinite(value) and value >= 0}
        if not values or any(key not in checks or not checks[key](value) for key, value in values.items()):
            raise ValueError("update.error.settings")
        with self._store(is_cancelled) as store:
            self._save(store, values)
            return self._read(store)

    def check(self, manual, is_cancelled):
        from dataclasses import replace

        warning = ""
        attempted = time.time()
        state = UpdateState()
        try:
            with self._store(is_cancelled) as store:
                state = self._read(store)
                if not manual and not state.enabled:
                    return state
                try:
                    previous = float(store.value("last_attempt_utc", 0))
                    if not math.isfinite(previous) or previous < 0 or previous > attempted:
                        raise ValueError
                except (ValueError, TypeError):
                    self._save(store, {"last_attempt_utc": attempted})
                    if not manual:
                        return state
                    previous = 0
                if not manual and attempted - previous < MIN_INTERVAL:
                    return state
                self._save(store, {"last_attempt_utc": attempted})
        except InterruptedError:
            raise
        except (OSError, ValueError):
            logger.warning("更新查询偏好读取或保存失败", exc_info=True)
            if not manual:
                return replace(state, warning="update.error.settings")
            warning = "update.error.settings"
        if is_cancelled():
            raise InterruptedError
        try:
            version = query_version(is_cancelled)
        except ValueError as error:
            logger.info("版本查询失败：%s", error)
            return replace(state, status="failed", error=str(error), warning=warning)
        checked_at = time.time()
        try:
            with self._store(is_cancelled) as store:
                state = self._read(store)
                self._save(store, {"latest_version": version, "last_success_utc": checked_at})
        except InterruptedError:
            raise
        except (OSError, ValueError):
            logger.warning("更新查询结果保存失败", exc_info=True)
            warning = "update.error.settings"
        return replace(state, status="available" if newer(version) else "current", version=version,
                       checked_at=checked_at, error="", warning=warning, cached=False)
