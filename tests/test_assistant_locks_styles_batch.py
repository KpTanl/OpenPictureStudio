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


def test_six_locks_cover_all_assistant_tools_and_ignore_non_ai_fields():
    from src.application.assistant_context import AssistantContextBuilder
    from src.application.assistant_models import AssistantContext, AssistantModel, context_defaults
    from src.application.assistant_tools import BEAUTY, COLOR, drop_locked, lock_summary, pin_locked
    from src.core.tools.color import COLOR_UI_PARAMETERS

    assert list(LOCKS) == ["exposure", "white_balance", "curves", "other_color", "beauty", "filter"]
    assert set(LOCKS["other_color"][1]) == (set(COLOR.ranges) | {"color_mixer"}) - {
        "exposure_amt", "temperature", "tint", "curves",
    }
    assert LOCKS["beauty"][1] == tuple(BEAUTY.ranges)
    assert "face_locator_model" not in LOCKS["beauty"][1]

    # None 混色器与全零混色器等价，不含人脸模型字段误报
    assert locked_changes(
        {"color": {"color_mixer": None}},
        {"color": {"color_mixer": mixer_values(None)}},
        ["other_color"],
    ) == []
    assert locked_changes(
        {"color": {"color_mixer": None}},
        {"color": {"color_mixer": {**mixer_values(None), "orange": {"hue": 0, "sat": 10, "lum": 0}}}},
        ["other_color"],
    ) == ["other_color"]
    assert locked_changes(
        {"beauty": {}},
        {"beauty": {"face_locator_model": "mediapipe"}},
        ["beauty"],
    ) == []
    assert locked_changes(
        {"beauty": {"face_locator_model": "mediapipe"}},
        {"beauty": {"face_locator_model": "mediapipe", "skin_smooth": 25}},
        ["beauty"],
    ) == ["beauty"]

    # lock_paths / lock_of 覆盖全部六项
    assert "color_mixer" in lock_paths(["other_color"])
    assert "contrast_amt" in lock_paths(["other_color"])
    assert lock_paths(["beauty"]) == ("beauty",)
    assert lock_of("color_mixer.orange.sat", ["other_color"]) == "other_color"
    assert lock_of("vibrance_amt", ["other_color"]) == "other_color"
    assert lock_of("beauty.skin_smooth", ["beauty"]) == "beauty"
    assert lock_of("beauty", ["beauty"]) == "beauty"

    # drop_locked 与 pin_locked 保留人脸模型字段
    kept, blocked = drop_locked(
        {"color": {"exposure_amt": 10, "contrast_amt": 15}, "beauty": {"skin_smooth": 20}},
        ["other_color", "beauty"],
    )
    assert kept == {"color": {"exposure_amt": 10}} and blocked == ["other_color", "beauty"]

    class _W:
        nodes = ()
        def workflow_hash(self):
            return "h"

    defaults = COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version)
    base = AssistantContext("s", 1, {**defaults, "contrast_amt": 20}, _W(), "source:x", "x.jpg",
                            beauty={"face_locator_model": "custom", "skin_smooth": 40})
    source = AssistantContext("s", 1, {**defaults, "contrast_amt": 5}, _W(), "source:x", "x.jpg",
                              beauty={"skin_smooth": 10})
    pinned = pin_locked(base, source, ["other_color", "beauty"])
    assert pinned.color["contrast_amt"] == 5
    assert pinned.beauty["skin_smooth"] == 10 and pinned.beauty["face_locator_model"] == "custom"

    # 上下文说明由 LOCKS 表生成
    summary = lock_summary(["other_color", "beauty"])
    assert "other_color is " in summary and "color_mixer" in summary and "beauty.skin_smooth" in summary
    built = AssistantContextBuilder().build(
        [{"id": "u", "role": "user", "text": "调整", "status": "completed"}],
        {"context": {**context_defaults(), "image": False}, "context_start": ""},
        AssistantModel(connection_id="c", model="m", tool_calling=True),
        source, language="zh-CN", mode="agent", locks=["other_color", "beauty"],
    )
    assert built["data"]["locked"] == ["other_color", "beauty"]
    assert summary in built["instructions"]


def test_composer_lock_menu_lists_six_locks_and_hides_in_batch_scope(qapp):
    from src.i18n import TranslationService
    from src.ui.widgets.assistant_composer import AssistantComposer

    tr = TranslationService(default_language="zh-CN", fallback_language="en").translate
    composer = AssistantComposer()
    try:
        composer.set_state({"conversation": {"id": "c1", "preferences": {}}, "photo": "source:1",
                            "locks": ["other_color", "beauty"], "models": [], "connections": [], "messages": []}, tr)
        assert composer.lock.isVisibleTo(composer)
        assert composer.lock.text() == tr("assistant.lock.count", count=2)
        composer._select_scope("selected")
        assert not composer.lock.isVisibleTo(composer)
        composer._select_scope("current")
        assert composer.lock.isVisibleTo(composer)
    finally:
        composer.deleteLater()

