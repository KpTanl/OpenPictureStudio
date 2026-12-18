"""锁定、参考图拟合、风格复用与成组调整的自动化测试。"""

from __future__ import annotations

import hashlib
import os

import pytest

from src.application.assistant_models import photo_object_key
from src.application.assistant_tools import (
    LOCKS, TOOLS, lock_of, lock_paths, locked_changes,
)
from src.application.filter_library import FilterEntry, describe_filter
from src.application.photo_batch import normalize_batch_fields
from src.core.tools.color import COLOR_SYNC_FIELDS, mixer_values
from src.core.tools.filter import FILTER_PARAMETERS


def test_photo_object_key_handles_project_source_hash_and_path():
    assert photo_object_key(document_id="doc-1", source_hash="abc", path="a.jpg", project_path="a.ops") == "project:doc-1"
    assert photo_object_key(document_id="doc-1", source_hash="abc", path="a.jpg") == "source:abc"
    expected = hashlib.sha256(os.path.normcase(os.path.abspath("a.jpg")).encode("utf-8")).hexdigest()
    assert photo_object_key(path="a.jpg") == "source:" + expected
    assert photo_object_key() == ""


def test_describe_filter_returns_pure_entry_metadata():
    defaults = FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version)
    lut = "a" * 64
    entry = FilterEntry("builtin:film", "filter.builtin.film", "", {**defaults, "lut": lut, "strength": 80}, builtin=True)
    user = FilterEntry("u1", "My Warm", "", {**defaults, "lut": "b" * 64, "strength": 100}, builtin=False)
    entries = (entry, user)

    assert describe_filter({}, entries) is None
    assert describe_filter(None, entries) is None
    assert describe_filter({**defaults, "strength": 50}, entries) is None

    exact = describe_filter({**defaults, "lut": lut, "strength": 40}, entries)
    assert exact == {"entry": "builtin:film", "name": "filter.builtin.film", "builtin": True, "strength": 40, "modified": False}

    modified = describe_filter({**defaults, "lut": lut, "strength": 40, "grain": 25}, entries)
    assert modified == {"entry": "builtin:film", "name": "filter.builtin.film", "builtin": True, "strength": 40, "modified": True}

    unknown = describe_filter({**defaults, "lut": "c" * 64, "strength": 70}, entries)
    assert unknown == {"entry": None, "name": None, "builtin": False, "strength": 70, "modified": True}


def test_lock_value_uses_written_and_helpers_map_paths():
    assert lock_paths(["exposure", "white_balance", "curves", "filter"]) == (
        "exposure_amt", "temperature", "tint", "curves", "filter",
    )
    assert lock_of("exposure_amt", ["exposure"]) == "exposure"
    assert lock_of("temperature", ["white_balance"]) == "white_balance"
    assert lock_of("tint", ["white_balance"]) == "white_balance"
    assert lock_of("curves.rgb", ["curves"]) == "curves"
    assert lock_of("curves.r", ["curves"]) == "curves"
    assert lock_of("filter", ["filter"]) == "filter"
    assert lock_of("curves.rgb", ["exposure"]) is None

    defaults = FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version)
    assert locked_changes({"filter": {}}, {"filter": {**defaults, "strength": 20}}, ["filter"]) == []
    assert locked_changes(
        {"color": {"curves": None}},
        {"color": {"curves": {"rgb": [[0, 0], [255, 255]], "r": [[0, 0], [255, 255]],
                              "g": [[0, 0], [255, 255]], "b": [[0, 0], [255, 255]]}}},
        ["curves"],
    ) == []


def test_normalize_batch_fields_delegates_color_fields():
    assert normalize_batch_fields(["exposure_amt", "curves"]) == (
        "exposure_amt", "curves.rgb", "curves.r", "curves.g", "curves.b",
    )
    assert normalize_batch_fields(list(COLOR_SYNC_FIELDS)) == COLOR_SYNC_FIELDS
    with pytest.raises(ValueError, match="batch.invalid_fields"):
        normalize_batch_fields([])
