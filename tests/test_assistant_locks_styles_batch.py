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


def _synthetic_stats(*, luma_shift=0.0, split_a=0.0, split_b=0.0, orange_c=30.0, chroma_p50=25.0):
    from src.application.photo_analysis import MEASUREMENT_SPEC
    from src.core.mixer_sampling import MIXER_CHANNELS

    luma = {key: min(1.0, max(0.0, val + luma_shift))
            for key, val in (("p1", 0.05), ("p5", 0.1), ("p10", 0.15), ("p25", 0.3), ("p50", 0.5),
                             ("p75", 0.7), ("p90", 0.85), ("p95", 0.9), ("p99", 0.95))}
    hues = {name: {"share": 0.0, "status": "missing"} for name in MIXER_CHANNELS}
    hues["orange"] = {"share": 0.25, "status": "available", "L": 60.0, "C": orange_c, "hab": 55.0}
    return {
        "status": "available", "spec": dict(MEASUREMENT_SPEC),
        "histogram": {"luma": [1] * 256},
        "luma_percentiles": luma,
        "chroma_percentiles": {"p50": chroma_p50, "p75": chroma_p50 + 5, "p90": chroma_p50 + 10, "p99": chroma_p50 + 15},
        "split_tone": {
            "shadows": {"status": "weak", "share": 0.1, "a": split_a, "b": split_b, "L": 25.0, "rgb": [0.2, 0.2, 0.2]},
            "midtones": {"status": "weak", "share": 0.1, "a": 0.0, "b": 0.0, "L": 50.0, "rgb": [0.5, 0.5, 0.5]},
            "highlights": {"status": "missing", "share": 0.0},
        },
        "hues": hues,
    }


def test_fitter_records_locked_skips_only_when_change_is_needed_with_parameter_paths():
    from src.application.style_fit import ReferenceFitter

    base = _synthetic_stats()
    fitter = ReferenceFitter(lambda values: values, lambda _values, _edge: base, lambda: False)

    # 目标与当前一致：锁住全部参数也不记锁定
    same = fitter.fit({}, base, dimensions=["tone", "split_tone", "hue", "chroma"], colors=("orange",),
                      strength=100, preserve=lock_paths(["curves", "other_color"]))
    assert not any(item["code"] == "locked" for item in same["skipped"])

    # 目标在影调、暗部色调、橙色彩度与整体彩度上超过下限：只记录真正受阻的参数路径
    target = _synthetic_stats(luma_shift=0.05, split_a=3.0, orange_c=42.0, chroma_p50=35.0)
    blocked = fitter.fit({}, target, dimensions=["tone", "split_tone", "hue", "chroma"], colors=("orange",),
                         strength=100, preserve=("curves.rgb", "curves.r", "color_mixer.orange.sat",
                                                 "vibrance_amt", "saturation_amt"))
    locked_fields = [item["field"] for item in blocked["skipped"] if item["code"] == "locked"]
    assert locked_fields == ["curves.rgb", "curves.r", "color_mixer.orange.sat", "vibrance_amt", "saturation_amt"]


def test_apply_style_records_master_curve_lock_in_display_scale():
    import numpy as np
    from src.application.assistant_models import AssistantContext
    from src.application.style_workflow import apply_style_suggestion
    from src.core.tools.color import COLOR_UI_PARAMETERS

    class _W:
        nodes = ()
        def workflow_hash(self):
            return "h"

    base = _synthetic_stats()
    context = AssistantContext("s", 1, COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version), _W(), "source:1", "a.jpg")

    def run_with_transfer(transfer, strength=60):
        sample = {
            "id": "s1",
            "delta": {"color": {}, "beauty": {}, "mixer": {}},
            "paired": {
                "transfer": transfer, "transfer_status": "available",
                "split_tone": {k: {"status": "missing"} for k in ("shadows", "midtones", "highlights")},
                "hues": {k: {"status": "missing"} for k in base["hues"]},
            },
            "before_analysis": base,
        }
        style = {"id": "st1", "name": "Test", "version": 1, "samples": [sample]}
        return apply_style_suggestion(
            context, style, build=lambda values, **_: values, measure=lambda _w, _e: base,
            is_cancelled=lambda: False, sample_id="s1", strength=strength, preserve=("curves",),
        )

    identity = np.linspace(0, 1, 256).tolist()
    assert not any(item["code"] == "locked" for item in run_with_transfer(identity)["skipped"])

    shifted = np.clip(np.linspace(0, 1, 256) + 0.05, 0, 1).tolist()
    assert {"field": "curves.rgb", "code": "locked"} in run_with_transfer(shifted, strength=60)["skipped"]
    # 强度很低、乘以 255 后不超过 FIT_CURVE_ERROR (1.5) 时不误报锁定
    assert not any(item["code"] == "locked" for item in run_with_transfer(shifted, strength=10)["skipped"])


def test_agent_records_only_user_locked_skips_into_message_blocked():
    from types import SimpleNamespace
    from src.application.assistant_agent import AssistantAgentRuntime

    message = {"id": "m1"}
    published = []
    service = SimpleNamespace(
        runs={"r1": SimpleNamespace(runtime_state={}, photo=SimpleNamespace(object_key="source:1"))},
        records={"c1": {"messages": {"m1": message}}},
        locks=lambda _key: ["curves"],
        _save=lambda _record, touch=False: None,
        _publish=lambda: published.append(True),
    )
    runtime = AssistantAgentRuntime(service, {"run_id": "r1", "conversation": "c1", "message": "m1"})
    runtime._record_skipped_locks({
        "skipped": [
            {"field": "curves.rgb", "code": "locked"},
            {"field": "color_mixer.orange.sat", "code": "locked"},  # 仅模型保留，用户未锁
            {"field": "curves.r", "code": "at_upper_limit"},
        ],
    })
    assert message["blocked"] == ["curves"] and len(published) == 1


def test_capture_style_excludes_per_photo_exposure_wb_and_records_filter(monkeypatch):
    import numpy as np
    from PIL import Image
    from src.application import style_workflow
    from src.application.style_workflow import analyze_style_frames, capture_style, reusable_delta

    defaults = FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version)
    lut = "d" * 64
    film = FilterEntry("builtin:film", "filter.builtin.film", "", {**defaults, "lut": lut, "strength": 80}, builtin=True)
    monkeypatch.setattr(style_workflow, "filter_entries", lambda: (film,))

    def build(color, *, workflow=None):
        return {"color": dict(color), "workflow": workflow}

    rendered = []

    def render(candidate, _edge):
        rendered.append(candidate)
        color = candidate["color"] if isinstance(candidate, dict) else candidate[0]
        # 亮度随曝光变化，偏红随 contrast_amt 变化，模拟单张曝光 vs 可复用调色
        base_r = int(np.clip(120 + color.get("exposure_amt", 0) // 2 + color.get("contrast_amt", 0), 0, 255))
        base_gb = int(np.clip(120 + color.get("exposure_amt", 0) // 2, 0, 255))
        arr = np.full((64, 64, 3), (base_r, base_gb, base_gb), dtype=np.uint8)
        arr[:32, :32] = (20, 20, 20)
        arr[32:, 32:] = (230, 230, 230)
        return Image.fromarray(arr)

    # 1) 改了曝光和对比度并加了滤镜：渲染 4 帧，配对测量不含曝光，改前统计仍取真实改前，记录滤镜
    before = {"color": {"exposure_amt": 0, "contrast_amt": 0}, "beauty": {}}
    after = {"color": {"exposure_amt": 80, "contrast_amt": 20}, "beauty": {},
             "filter": {**defaults, "lut": lut, "strength": 60, "grain": 15}}
    sample, assets = capture_style(before, after, (after["color"],), build, render, analyze_style_frames)
    assert len(rendered) == 4 and set(assets) == {"before", "result"}
    assert sample["per_photo_neutral"] is True
    assert sample["filter"] == {"entry": "builtin:film", "name": "filter.builtin.film", "builtin": True, "strength": 60}
    assert sample["before_analysis"]["luma_percentiles"]["p50"] < sample["result_analysis"]["luma_percentiles"]["p50"]
    assert reusable_delta(sample)["color"] == {"contrast_amt": 20}
    assert "exposure_amt" not in reusable_delta(sample)["color"]

    # 2) 未改曝光和白平衡：只渲染 3 帧；无库中条目时不记滤镜
    rendered.clear()
    after_plain = {"color": {"contrast_amt": 10}, "beauty": {},
                   "filter": {**defaults, "lut": "e" * 64, "strength": 50}}
    sample3, _ = capture_style({"color": {}, "beauty": {}}, after_plain, (after_plain["color"],), build, render, analyze_style_frames)
    assert len(rendered) == 3 and "filter" not in sample3

    # 3) analyze_style_frames 兼容 3 帧旧调用
    three = [np.full((32, 32, 4), (100, 100, 100, 255), dtype=np.uint8) for _ in range(3)]
    paired3, stats3 = analyze_style_frames(three)
    assert len(stats3) == 2 and "transfer" in paired3


def test_apply_style_unifies_filter_space_skips_old_contaminated_and_handles_missing_filters(monkeypatch):
    import numpy as np
    from src.application import assistant_tools, style_workflow
    from src.application.assistant_models import AssistantContext
    from src.application.assistant_tools import STYLE_PRESERVE_FIELDS, agent_arguments
    from src.application.style_workflow import apply_style_suggestion
    from src.core.tools.color import COLOR_UI_PARAMETERS

    assert "filter" in STYLE_PRESERVE_FIELDS
    assert agent_arguments("apply_style", '{"style_id":"s","preserve":["filter"]}', {"apply_style"})["preserve"] == ["filter"]

    defaults_f = FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version)
    lut = "f" * 64
    film = FilterEntry("builtin:film", "filter.builtin.film", "", {**defaults_f, "lut": lut, "strength": 80}, builtin=True)
    usable = {"builtin:film": True}
    monkeypatch.setattr(style_workflow, "filter_entries", lambda: (film,))
    monkeypatch.setattr(style_workflow, "filter_usable", lambda entry: usable.get(entry.entry_id, False))
    monkeypatch.setattr(assistant_tools, "filter_entries", lambda: (film,))
    monkeypatch.setattr(assistant_tools, "filter_usable", lambda entry: usable.get(entry.entry_id, False))

    class _W:
        nodes = ()
        def workflow_hash(self):
            return "h"

    base_color = COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version)
    context = AssistantContext("s", 1, base_color, _W(), "source:1", "a.jpg")
    identity = np.linspace(0, 1, 256).tolist()
    base_no_filter = _synthetic_stats(split_a=0.0, orange_c=30.0)
    base_with_filter = _synthetic_stats(split_a=5.0, orange_c=40.0)

    measured_calls = []

    def build(values, *, workflow=None, beauty=None, filter=None):
        return {"color": dict(values), "filter": filter}

    def measure(wf, _edge):
        measured_calls.append(wf)
        if isinstance(wf, dict) and wf.get("filter"):
            return base_with_filter
        return base_no_filter

    # 1) 纯滤镜风格：起点与拟合都在「当前 + 建议滤镜」上，不反向抵消，也不因锁曲线/其他调色误报锁定
    filter_only_sample = {
        "id": "s-filter", "per_photo_neutral": True,
        "delta": {"color": {}, "beauty": {}, "mixer": {}},
        "filter": {"entry": "builtin:film", "name": "filter.builtin.film", "builtin": True, "strength": 60},
        "paired": {
            "transfer": identity, "transfer_status": "available",
            "split_tone": {"shadows": {"status": "paired", "a": 0.0, "b": 0.0},
                           "midtones": {"status": "paired", "a": 0.0, "b": 0.0},
                           "highlights": {"status": "missing"}},
            "hues": {k: {"status": "missing"} for k in base_no_filter["hues"]},
        },
        "before_analysis": base_no_filter,
    }
    style = {"id": "st1", "name": "Film", "version": 1, "samples": [filter_only_sample]}
    res = apply_style_suggestion(
        context, style, build=build, measure=measure, is_cancelled=lambda: False,
        sample_id="s-filter", strength=50, preserve=lock_paths(["curves", "other_color"]),
    )
    assert res["status"] == "suggested"
    assert res["adjustments"] == {"filter": {"id": "builtin:film", "strength": 30}}
    assert not any(item["code"] == "locked" for item in res["skipped"])
    # 终测复用拟合器结果：只需 initial + base_with_filter + fitter 初始渲染，共 3 次（没有第 4 次冗余终测）
    assert len(measured_calls) == 3 and res["analysis"] == base_with_filter

    # 2) 锁定滤镜：跳过并记 filter / locked
    res_locked = apply_style_suggestion(
        context, style, build=build, measure=measure, is_cancelled=lambda: False,
        sample_id="s-filter", strength=50, preserve=("filter",),
    )
    assert "filter" not in res_locked["adjustments"]
    assert {"field": "filter", "code": "locked"} in res_locked["skipped"]

    # 3) 已有相同滤镜和强度：不出建议也不记锁定
    same_ctx = AssistantContext("s", 1, base_color, _W(), "source:1", "a.jpg", filter=film.params(30))
    res_same = apply_style_suggestion(
        same_ctx, style, build=build, measure=measure, is_cancelled=lambda: False,
        sample_id="s-filter", strength=50, preserve=("filter",),
    )
    assert res_same["adjustments"] == {} and not any(item["code"] == "locked" for item in res_same["skipped"])

    # 4) 缺 LUT 与条目已删
    usable["builtin:film"] = False
    res_lut = apply_style_suggestion(context, style, build=build, measure=measure, is_cancelled=lambda: False, sample_id="s-filter", strength=50)
    assert {"field": "filter", "code": "lut_missing"} in res_lut["skipped"]
    usable["builtin:film"] = True
    missing_style = {"id": "st2", "name": "Gone", "version": 1, "samples": [
        {**filter_only_sample, "filter": {"entry": "removed", "name": "Old", "builtin": False, "strength": 80}},
    ]}
    res_missing = apply_style_suggestion(context, missing_style, build=build, measure=measure, is_cancelled=lambda: False, sample_id="s-filter", strength=50)
    assert {"field": "filter", "code": "filter_missing"} in res_missing["skipped"]

    # 5) 旧风格（无 per_photo_neutral 且含曝光差值）：跳过分区色调/色相校正并保留可复用差值
    old_sample = {
        "id": "s-old",
        "delta": {"color": {"exposure_amt": 80, "contrast_amt": 20}, "beauty": {}, "mixer": {}},
        "paired": {
            "transfer": identity, "transfer_status": "available",
            "split_tone": {"shadows": {"status": "paired", "a": 4.0, "b": 2.0},
                           "midtones": {"status": "missing"}, "highlights": {"status": "missing"}},
            "hues": {**{k: {"status": "missing"} for k in base_no_filter["hues"]},
                     "orange": {"status": "paired", "L": 2.0, "C": 5.0, "hab": 3.0}},
        },
        "before_analysis": base_no_filter,
    }
    res_old = apply_style_suggestion(
        context, {"id": "old", "name": "Old", "version": 1, "samples": [old_sample]},
        build=build, measure=measure, is_cancelled=lambda: False, sample_id="s-old", strength=100,
    )
    assert res_old["adjustments"] == {"color": {"contrast_amt": 20}}
    assert {"field": "split_tone", "code": "per_photo_correction"} in res_old["skipped"]
    assert {"field": "hue", "code": "per_photo_correction"} in res_old["skipped"]


def test_style_details_and_fit_rows_display_filter_without_exposure_wb(qapp, tmp_path):
    import sqlite3
    from src.application.assistant_styles import AssistantStyles
    from src.i18n import TranslationService
    from src.ui.edit_descriptions import parameter_name
    from src.ui.widgets.assistant_styles import StyleManager
    from src.ui.widgets.assistant_transcript import fit_result_rows

    tr = TranslationService(default_language="zh-CN", fallback_language="en").translate
    thumb = {"size": [1, 1], "rgb": "AAAA"}
    style = {
        "id": "st1", "name": "胶片暖调", "description": "", "status": "active", "version": 1,
        "samples": [{
            "id": "sp1", "scene": "日落", "thumbnails": {"before": thumb, "result": thumb},
            "delta": {"color": {"exposure_amt": 100, "temperature": 25, "tint": -10, "contrast_amt": 15},
                      "beauty": {}, "mixer": {"orange": {"sat": 20}}},
            "filter": {"entry": "u1", "name": "自定义胶片", "builtin": False, "strength": 60},
            "per_photo_neutral": True,
            "feedback": [], "before_revision": "r1", "result_revision": "r2",
            "source": {"object_key": "source:1"},
        }],
    }
    # view_records 带上新字段且兼容缺这两个字段的旧样本
    db = sqlite3.connect(":memory:")
    styles = AssistantStyles(db, tmp_path)
    new_sample = {**style["samples"][0]}
    old_sample = {k: v for k, v in new_sample.items() if k not in ("filter", "per_photo_neutral")}
    record, _ = styles.save_sample(new_sample, {"before": b"1", "result": b"2"}, name="新风格")
    styles.save_sample(old_sample, {"before": b"1", "result": b"2"}, name="新风格", style_id=record["id"], version=record["version"])
    viewed = styles.view_records()[0]["samples"]
    assert viewed[0]["filter"] == new_sample["filter"] and viewed[0]["per_photo_neutral"] is True
    assert "filter" not in viewed[1] and "per_photo_neutral" not in viewed[1]
    db.close()

    manager = StyleManager()
    try:
        manager.set_state({"styles": [style], "style_preferences": [], "photo": "source:1"}, tr)
        manager.select_sample("sp1")
        text = manager.details.text()
        assert "自定义胶片" in text and "60" in text
        assert parameter_name("color_adjust", "exposure_amt", tr) not in text
        assert parameter_name("color_adjust", "temperature", tr) not in text
        assert parameter_name("color_adjust", "tint", tr) not in text
        assert parameter_name("color_adjust", "contrast_amt", tr) in text
    finally:
        manager.deleteLater()

    rows = fit_result_rows({
        "status": "no_fittable_dimensions",
        "skipped": [
            {"field": "filter", "code": "filter_missing"},
            {"field": "filter", "code": "lut_missing"},
            {"field": "split_tone", "code": "per_photo_correction"},
        ],
    }, tr)
    assert any(tr("assistant.filter.row") in row and tr("assistant.fit.reason.filter_missing") in row for row in rows)
    assert any(tr("assistant.filter.row") in row and tr("assistant.fit.reason.lut_missing") in row for row in rows)
    assert any(tr("assistant.fit.reason.per_photo_correction") in row for row in rows)


from contextlib import contextmanager


@contextmanager
def _batch_workspace(tmp_path):
    import time
    from src.application.core_api import CoreAPI
    from src.application.edit_sessions import EditSessionService
    from src.core.draft_store import DraftStore

    core = CoreAPI(artifact_dir=str(tmp_path / "artifacts"))
    core.tools.lut_assets.directory = tmp_path / "luts"
    generation, stable_since = core.tools.generation, time.monotonic()
    while time.monotonic() - stable_since < 0.3:
        time.sleep(0.05)
        if core.tools.generation != generation:
            generation, stable_since = core.tools.generation, time.monotonic()
    drafts = DraftStore()
    sessions = EditSessionService(core, drafts, supported_tools=("color_adjust", "filter"))
    try:
        yield core, drafts, sessions
    finally:
        core.tools.close()
        core.image_sources.close()


def _make_photo(path, color=(120, 90, 60)):
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), color).save(path, quality=95)
    return str(path)


def test_batch_sync_filter_end_to_end_preflight_apply_undo_and_missing_lut(tmp_path):
    from src.application.output_writer import OperationCancellation
    from src.application.photo_batch import BATCH_SYNC_FIELDS, PhotoBatchService, PhotoSelection
    from src.core.filters.lut import cube_text, lattice
    from src.core.tools.color import COLOR_UI_PARAMETERS

    assert BATCH_SYNC_FIELDS[0] == "filter"
    assert normalize_batch_fields(["filter"]) == ("filter",)
    assert normalize_batch_fields(["filter", "curves"]) == (
        "filter", "curves.rgb", "curves.r", "curves.g", "curves.b",
    )

    with _batch_workspace(tmp_path) as (core, _drafts, sessions):
        lut_a = core.tools.lut_assets.put(cube_text(lattice(2), "FilmA").encode("utf-8"))
        lut_b = core.tools.lut_assets.put(cube_text(lattice(2), "WarmB").encode("utf-8"))
        f_defaults = FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version)
        film = {**f_defaults, "lut": lut_a, "strength": 60, "grain": 30}
        warm = {**f_defaults, "lut": lut_b, "strength": 80}
        c_defaults = COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version)

        p_sample = _make_photo(tmp_path / "sample.jpg")
        p_t1 = _make_photo(tmp_path / "t1.jpg")
        p_t2 = _make_photo(tmp_path / "t2.jpg")
        p_t3 = _make_photo(tmp_path / "t3.jpg")

        def open_session(path):
            bound = core.bind_source(path).unwrap()
            created = core.create_bound_session(bound).unwrap()
            session = sessions.adopt(created, path=path).unwrap()
            return session, bound

        s_sample, _ = open_session(p_sample)
        s_sample.color_params = {**c_defaults, "exposure_amt": 100, "contrast_amt": 25}
        s_sample.set_stage("filter", film)
        assert s_sample.sync("sample").success

        # t1 无滤镜、无调色节点；t2 有暖调滤镜与曝光 +20；t3 与样片滤镜完全相同
        s_t1, _ = open_session(p_t1)
        s_t2, _ = open_session(p_t2)
        s_t2.color_params = {**c_defaults, "exposure_amt": 20}
        s_t2.set_stage("filter", warm)
        assert s_t2.sync("t2").success
        s_t3, _ = open_session(p_t3)
        s_t3.set_stage("filter", film)
        assert s_t3.sync("t3").success

        batches = PhotoBatchService(sessions)
        sel = PhotoSelection((p_sample, p_t1, p_t2, p_t3), (p_sample, p_t1, p_t2, p_t3), p_sample, 1, 1)
        ctx = batches.capture(sel)
        assert ctx["fields"][0] == "filter" and "filter" not in ctx["default_fields"]

        # 1) 仅同步滤镜：预检标出替换，相同的 t3 不标；执行后保留各自曝光，可整批撤销与重做
        bid = batches.create(ctx["scope"], "sync", fields=["filter"], sample_snapshot=ctx["sample_snapshot"])
        pre = batches.preflight(bid)
        assert [item["warnings"] for item in pre["items"]] == [["batch.filter_replace"], ["batch.filter_replace"], []]
        for index, path in enumerate((p_t1, p_t2, p_t3)):
            bound = core.bind_source(path).unwrap()
            batches.apply_item(bid, index, bound, OperationCancellation())
        done = batches.summary(bid)
        assert [item["status"] for item in done["items"]] == ["success", "success", "unchanged"]
        assert s_t1.tool_params["filter"] == film
        assert s_t2.tool_params["filter"] == film and s_t2.color_params["exposure_amt"] == 20

        for index in range(3):
            batches.restore_item(bid, index, False, OperationCancellation())
        assert "filter" not in s_t1.tool_params and s_t2.tool_params["filter"] == warm
        for index in range(3):
            batches.restore_item(bid, index, True, OperationCancellation())
        assert s_t1.tool_params["filter"] == film and s_t2.tool_params["filter"] == film

        # 2) 同时勾滤镜和对比度：先滤镜后调色，原图无调色节点（t1）与有调色节点（t2）都一次写入两项
        s_t1.set_stage("filter", {})
        assert s_t1.sync("clear-t1").success
        ctx2 = batches.capture(sel)
        bid2 = batches.create(ctx2["scope"], "sync", fields=["filter", "contrast_amt"], sample_snapshot=ctx2["sample_snapshot"])
        batches.preflight(bid2)
        for index, path in enumerate((p_t1, p_t2, p_t3)):
            batches.apply_item(bid2, index, core.bind_source(path).unwrap(), OperationCancellation())
        assert s_t1.tool_params["filter"] == film and s_t1.color_params["contrast_amt"] == 25 and s_t1.color_params["exposure_amt"] == 0
        assert s_t2.tool_params["filter"] == film and s_t2.color_params["contrast_amt"] == 25 and s_t2.color_params["exposure_amt"] == 20

        # 3) 样片去掉滤镜后仅勾滤镜：预检标 batch.filter_remove，执行后移除滤镜
        s_sample.set_stage("filter", {})
        assert s_sample.sync("remove-sample-filter").success
        ctx3 = batches.capture(sel)
        bid3 = batches.create(ctx3["scope"], "sync", fields=["filter"], sample_snapshot=ctx3["sample_snapshot"])
        pre3 = batches.preflight(bid3)
        assert all(item["warnings"] == ["batch.filter_remove"] for item in pre3["items"])
        for index, path in enumerate((p_t1, p_t2, p_t3)):
            batches.apply_item(bid3, index, core.bind_source(path).unwrap(), OperationCancellation())
        assert all("filter" not in s.tool_params for s in (s_t1, s_t2, s_t3))

        # 4) 仅勾滤镜时不报调色观感差异；缺 LUT 时建批即报错
        s_sample.set_stage("filter", {**f_defaults, "lut": "0" * 64, "strength": 50})
        assert s_sample.sync("missing-lut").success
        ctx4 = batches.capture(sel)
        with pytest.raises(ValueError, match="batch.filter_lut_missing"):
            batches.create(ctx4["scope"], "sync", fields=["filter"], sample_snapshot=ctx4["sample_snapshot"])

        # 5) 仅勾调色不勾滤镜：滤镜不同时仍报 batch.look_difference
        s_sample.set_stage("filter", film)
        assert s_sample.sync("restore-film").success
        ctx5 = batches.capture(sel)
        bid5 = batches.create(ctx5["scope"], "sync", fields=["contrast_amt"], sample_snapshot=ctx5["sample_snapshot"])
        pre5 = batches.preflight(bid5)
        assert pre5["items"][0]["warnings"] == ["batch.look_difference"]


def test_batch_dialog_keeps_filter_independent_of_presets_and_shows_remove_count(qapp, tmp_path):
    from PySide6.QtCore import QObject, QSettings, Qt, Signal
    from src.i18n import TranslationService, get_translation_service, set_translation_service
    from src.ui.dialogs.photo_batch_dialog import PhotoBatchDialog

    class _Service:
        def __init__(self):
            self.started = False
            self.warnings = ["batch.filter_remove"]

        def batches(self):
            return ("b1",)

        def paths(self, _bid):
            return ("a.jpg", "b.jpg")

        def summary(self, _bid, *, offset=0, limit=50):
            return {
                "batch": "b1", "operation": "sync", "total": 2,
                "counts": {"pending": 2, "preparing": 0, "success": 0, "unchanged": 0,
                           "conflict": 0, "failed": 0, "cancelled": 0, "skipped": 0},
                "expired": False, "reference_version": None, "active": False, "started": self.started,
                "save_state": "pending", "save_error": None, "sample_name": "s.jpg", "offset": 0,
                "items": [
                    {"name": "a.jpg", "status": "pending", "error": None, "before_revision": "",
                     "after_revision": "", "history": "unavailable", "warnings": list(self.warnings), "photo": "b1:0"},
                    {"name": "b.jpg", "status": "pending", "error": None, "before_revision": "",
                     "after_revision": "", "history": "unavailable", "warnings": [], "photo": "b1:1"},
                ][:limit],
                "has_more": False, "runtime_only": True,
            }

    class _Runner(QObject):
        changed = Signal(str)
        def __init__(self):
            super().__init__()
            self.service = _Service()

    previous = get_translation_service()
    set_translation_service(TranslationService(default_language="zh-CN", fallback_language="en"))
    settings = QSettings(str(tmp_path / "batch.ini"), QSettings.Format.IniFormat)
    runner = _Runner()
    dialog = PhotoBatchDialog(runner, lambda: {}, lambda _p: None, settings=settings)
    try:
        # 滤镜在顶部且默认不勾
        assert dialog._fields.topLevelItem(0) is dialog._field_items["filter"]
        assert "filter" not in dialog._selected_fields()
        assert dialog._preset.currentData() == "style"

        # 勾选滤镜后切换预设：保留滤镜勾选
        dialog._field_items["filter"].setCheckState(0, Qt.CheckState.Checked)
        assert "filter" in dialog._selected_fields()
        assert dialog._preset.currentData() == "style"
        dialog._select_preset(dialog._preset.findData("all"))
        assert "filter" in dialog._selected_fields()
        dialog._select_preset(dialog._preset.findData("basic"))
        assert "filter" in dialog._selected_fields()

        # 保存自定义范围不含 filter
        dialog._ranges["mine"] = list(dialog._selected_color_fields())
        assert "filter" not in dialog._ranges["mine"]

        # 开始执行前显示将移除滤镜张数，开始后不再显示
        dialog.show_batch("b1")
        assert "将移除 1 张照片的滤镜" in dialog._status.text()
        runner.service.started = True
        dialog._refresh()
        assert "将移除 1 张照片的滤镜" not in dialog._status.text()
    finally:
        dialog.deleteLater()
        set_translation_service(previous)


def test_store_prefix_query_uses_range_without_like_wildcards(tmp_path):
    from src.application.assistant_store import AssistantStore

    store = AssistantStore(str(tmp_path / "assistant"))
    try:
        store.set_setting("locks:source:a_1", ["filter"])
        store.set_setting("locks:project:p%2", ["exposure", "curves"])
        store.set_setting("locks;other", ["filter"])
        store.set_setting("lock:source:x", ["filter"])
        store.set_setting("photo:source:a", "conv-1")
        found = store.settings_by_prefix("locks:")
        assert found == {
            "locks:source:a_1": ["filter"],
            "locks:project:p%2": ["exposure", "curves"],
        }
    finally:
        store.close()


def test_agent_batch_tool_schema_sample_filter_and_per_photo_locks(tmp_path, monkeypatch):
    import json
    from src.application import assistant_tools
    from src.application.assistant_tools import agent_arguments
    from src.application.output_writer import OperationCancellation
    from src.application.photo_batch import BATCH_SYNC_FIELDS, PhotoBatchService, PhotoSelection
    from src.core.filters.lut import cube_text, lattice
    from src.core.tools.color import COLOR_UI_PARAMETERS
    from src.ui.services.assistant_batch_bridge import AssistantBatchBridge

    # sync_batch_adjustments 接受 filter 以及全部 BATCH_SYNC_FIELDS
    args_filter = agent_arguments(
        "sync_batch_adjustments",
        json.dumps({"scope": "sc", "sample_snapshot": "sc:sample", "fields": ["filter"]}),
        {"sync_batch_adjustments"},
    )
    assert args_filter["fields"] == ["filter"]
    args_all = agent_arguments(
        "sync_batch_adjustments",
        json.dumps({"scope": "sc", "sample_snapshot": "sc:sample", "fields": list(BATCH_SYNC_FIELDS)}),
        {"sync_batch_adjustments"},
    )
    assert len(args_all["fields"]) == len(BATCH_SYNC_FIELDS)

    with _batch_workspace(tmp_path) as (core, _drafts, sessions):
        lut_a = core.tools.lut_assets.put(cube_text(lattice(2), "FilmLock").encode("utf-8"))
        f_defaults = FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version)
        film = {**f_defaults, "lut": lut_a, "strength": 60}
        c_defaults = COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version)
        entry = FilterEntry("builtin:film", "filter.builtin.film", "", {**f_defaults, "lut": lut_a, "strength": 80}, builtin=True)
        monkeypatch.setattr(assistant_tools, "filter_entries", lambda: (entry,))

        p_sample = _make_photo(tmp_path / "sample.jpg", color=(120, 90, 60))
        p_locked = _make_photo(tmp_path / "locked.jpg", color=(100, 90, 60))
        p_open = _make_photo(tmp_path / "open.jpg", color=(80, 90, 60))

        def open_session(path):
            bound = core.bind_source(path).unwrap()
            created = core.create_bound_session(bound).unwrap()
            return sessions.adopt(created, path=path).unwrap(), bound

        s_sample, _ = open_session(p_sample)
        s_sample.set_stage("filter", film)
        assert s_sample.sync("sample").success
        s_locked, bound_locked = open_session(p_locked)
        s_locked.color_params = {**c_defaults, "exposure_amt": 250}  # +2.50 EV，若再加 +1.00 EV 会越界
        assert s_locked.sync("locked-init").success
        s_open, _ = open_session(p_open)

        batches = PhotoBatchService(sessions)
        sel = PhotoSelection((p_sample, p_locked, p_open), (p_sample, p_locked, p_open), p_sample, 1, 1)
        ctx = batches.capture(sel)

        # sample_filter 在顶层返回纯描述，不在分页 sample_values 里
        assert batches.sample_filter(ctx["scope"]) == {
            "entry": "builtin:film", "name": "filter.builtin.film", "builtin": True, "strength": 60, "modified": False,
        }
        assert all(row["field"] != "filter" for row in batches.sample_values(ctx["scope"], limit=100))

        # 桥接 _photo_context 带上滤镜与统一标识
        preview = core.preview(s_sample.core_id, s_sample._raw_workflow)
        assert preview.success
        preview.data.close()
        class _DummyRunner:
            service = batches
        bridge = AssistantBatchBridge(_DummyRunner(), lambda: ctx)
        sample_ctx = bridge._photo_context(ctx["sample_snapshot"])
        assert sample_ctx.filter == film
        assert sample_ctx.object_key == photo_object_key(
            document_id=sample_ctx.document_id, source_hash=sample_ctx.source_hash, path=p_sample,
        )

        locked_key = photo_object_key(source_hash=bound_locked.file_hash, path=p_locked)
        lock_snapshot = {locked_key: ["filter", "exposure"]}

        # 1) 助手同步滤镜：锁定的那张记为 unchanged + blocked=["filter"]，清掉 batch.filter_replace；另一张正常替换
        bid = batches.create(ctx["scope"], "sync", fields=["filter"], sample_snapshot=ctx["sample_snapshot"],
                             origin="agent", locks=lock_snapshot)
        pre = batches.preflight(bid)
        assert pre["items"][0]["warnings"] == ["batch.filter_replace"]
        for index, path in enumerate((p_locked, p_open)):
            batches.apply_item(bid, index, core.bind_source(path).unwrap(), OperationCancellation())
        done = batches.summary(bid)
        assert done["items"][0]["status"] == "unchanged"
        assert done["items"][0]["blocked"] == ["filter"]
        assert done["items"][0]["warnings"] == []
        assert "filter" not in s_locked.tool_params
        assert done["items"][1]["status"] == "success" and done["items"][1]["blocked"] == []
        assert s_open.tool_params["filter"] == film

        # 2) 助手曝光增减：已锁定时先剔除再判越界，记 unchanged + blocked=["exposure"]，不报 batch.ev_range
        bid_ev = batches.create(ctx["scope"], "exposure", delta_ev=1.0, origin="agent", locks=lock_snapshot)
        batches.preflight(bid_ev)
        for index, path in enumerate((p_sample, p_locked, p_open)):
            batches.apply_item(bid_ev, index, core.bind_source(path).unwrap(), OperationCancellation())
        done_ev = batches.summary(bid_ev)
        assert done_ev["items"][1]["status"] == "unchanged" and done_ev["items"][1]["error"] is None
        assert done_ev["items"][1]["blocked"] == ["exposure"]
        assert s_locked.color_params["exposure_amt"] == 250
        assert s_open.color_params["exposure_amt"] == 100

        # 3) 手动成组调整不传锁定快照，不受目标锁定影响
        bid_manual = batches.create(ctx["scope"], "sync", fields=["filter"], sample_snapshot=ctx["sample_snapshot"], origin="manual")
        batches.apply_item(bid_manual, 0, core.bind_source(p_locked).unwrap(), OperationCancellation())
        assert s_locked.tool_params["filter"] == film


def test_batch_dialog_translates_structured_blocked_across_languages(qapp, tmp_path):
    from PySide6.QtCore import QObject, QSettings, Signal
    from src.i18n import TranslationService, get_translation_service, set_translation_service
    from src.ui.dialogs.photo_batch_dialog import PhotoBatchDialog

    class _Service:
        def batches(self):
            return ("b1",)

        def paths(self, _bid):
            return ("locked.jpg",)

        def summary(self, _bid, *, offset=0, limit=50):
            return {
                "batch": "b1", "operation": "sync", "total": 1,
                "counts": {"pending": 0, "preparing": 0, "success": 0, "unchanged": 1,
                           "conflict": 0, "failed": 0, "cancelled": 0, "skipped": 0},
                "expired": False, "reference_version": None, "active": False, "started": True,
                "save_state": "saved", "save_error": None, "sample_name": "s.jpg", "offset": 0,
                "items": [{
                    "name": "locked.jpg", "status": "unchanged", "error": None,
                    "before_revision": "r1", "after_revision": "r1", "history": "applied",
                    "warnings": [], "blocked": ["filter", "exposure"], "photo": "b1:0",
                }][:limit],
                "has_more": False, "runtime_only": True,
            }

    class _Runner(QObject):
        changed = Signal(str)
        def __init__(self):
            super().__init__()
            self.service = _Service()

    previous = get_translation_service()
    i18n = TranslationService(default_language="zh-CN", fallback_language="en")
    set_translation_service(i18n)
    settings = QSettings(str(tmp_path / "batch_lang.ini"), QSettings.Format.IniFormat)
    dialog = PhotoBatchDialog(_Runner(), lambda: {}, lambda _p: None, settings=settings)
    try:
        dialog.show_batch("b1")
        assert dialog._results.topLevelItem(0).text(3) == "已锁定，未修改：滤镜、曝光"
        i18n.set_language("en")
        dialog.retranslate_ui()
        assert dialog._results.topLevelItem(0).text(3) == "Locked, not changed: Filter, Exposure"
        i18n.set_language("fr")
        dialog.retranslate_ui()
        assert dialog._results.topLevelItem(0).text(3) == "Verrouillé, non modifié : Filtre, Exposition"
    finally:
        dialog.deleteLater()
        set_translation_service(previous)





