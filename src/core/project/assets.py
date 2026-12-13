from __future__ import annotations

from pathlib import Path


class ProjectAssetError(ValueError):
    """项目资源缺失或损坏。

    message_key 由资源所在的仓给出；core 只知道资源类型时留空，由应用层的资源类型表按 asset_type 取文案。
    """

    def __init__(self, path, asset_type, message_key=None):
        super().__init__(message_key or "error.project.invalid")
        self.path = str(path)
        self.asset_type = asset_type
        self.message_key = message_key


def verify_digest(path, digest, asset_type, cancelled=lambda: False, message_key=None):
    """只核对文件在、内容的 SHA-256 等于摘要；格式和尺寸由各自的仓校验。"""
    from .project_store import hash_file
    try:
        matches = hash_file(Path(path), cancelled) == digest
    except (OSError, ValueError) as error:
        raise ProjectAssetError(path, asset_type, message_key) from error
    if not matches:
        raise ProjectAssetError(path, asset_type, message_key)
