from __future__ import annotations

import copy

import numpy as np

from ..core.photo_engine import curve_lut
from ..core.mixer_sampling import MIXER_CHANNELS
from ..core.tools.beauty import BEAUTY_PARAMETERS
from ..core.tools.color import COLOR_UI_PARAMETERS, curve_channels, mixer_values
from ..core.tools.filter import is_empty
from .assistant_tools import AGENT_CURVE_POINTS, TOOLS, filter_entries, filter_usable, with_adjustments
from .filter_library import describe_filter
from .photo_analysis import ANALYSIS_EDGE, encode_jpeg, reference_thumbnail

PER_PHOTO_KEYS = ("exposure_amt", "temperature", "tint")
# 用户点「套用」写入的那一步。标签随项目保存，界面据此写说明，再次套用时据此换掉上一次
STYLE_APPLY_LABEL = "ai.style.apply"


def reusable_delta(sample):
    """风格带走的改动：滑块与混色器的差值，以及改过的曲线在改前、改后的控制点。

    不含单张照片的曝光与白平衡修正；风格详情与套用共用。旧样例没有记改前的曲线，按直线算。"""
    delta = sample.get("delta") or {}
    curves = sample.get("curves") or {"before": None, "after": (sample.get("full_color") or {}).get("curves")}
    before, after = curve_channels(curves["before"]), curve_channels(curves["after"])
    return {
        "color": {key: value for key, value in delta.get("color", {}).items() if key not in PER_PHOTO_KEYS},
        "beauty": dict(delta.get("beauty", {})),
        "mixer": {color: dict(parts) for color, parts in delta.get("mixer", {}).items()},
        "curves": {channel: (before[channel], after[channel]) for channel in after if before[channel] != after[channel]},
    }


def style_parameters(before, after):
    result = {}
    for tool, contract in (("color", COLOR_UI_PARAMETERS), ("beauty", BEAUTY_PARAMETERS)):
        defaults = contract.defaults(contract.version)
        result[tool] = {key: after[tool].get(key, defaults[key]) - before[tool].get(key, defaults[key])
                        for key in TOOLS[tool].ranges
                        if after[tool].get(key, defaults[key]) != before[tool].get(key, defaults[key])}
    a, b = mixer_values(before["color"].get("color_mixer")), mixer_values(after["color"].get("color_mixer"))
    result["mixer"] = {color: {part: b[color][part] - a[color][part] for part in a[color]
                                if b[color][part] != a[color][part]} for color in a if a[color] != b[color]}
    return result


def capture_style(before, after, workflows, render, analyze):
    """before、after 是改前与结果的各组参数，workflows 是这两版的工作流。"""
    thumbnails, assets = {}, {}
    for label, workflow in zip(("before", "result"), workflows):
        with render(workflow, ANALYSIS_EDGE) as image:
            if label == "before":
                before_analysis = analyze(image, workflow)
            thumbnails[label] = reference_thumbnail(image)
            assets[label] = encode_jpeg(image, 1536, 90)
    filter_info = describe_filter(after.get("filter"), filter_entries()) if after.get("filter") else None
    recorded_filter = ({key: filter_info[key] for key in ("entry", "name", "builtin", "strength")}
                       if filter_info and filter_info["entry"] else None)
    sample = {"delta": style_parameters(before, after),
              "curves": {label: curve_channels(values["color"].get("curves"))
                         for label, values in (("before", before), ("after", after))},
              "before_analysis": before_analysis,
              "full_color": {**COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version), **after["color"]},
              "full_beauty": copy.deepcopy(after["beauty"]), "thumbnails": thumbnails,
              **({"filter": recorded_filter} if recorded_filter else {})}
    return sample, assets


def select_style_sample(style, measure, requested=""):
    """指定的样例，或唯一的样例；有多个又没指定时，才测量当前画面挑最接近的。"""
    samples = style["samples"]
    if requested:
        selected = next((sample for sample in samples if sample["id"] == requested), None)
        if selected is None:
            raise ValueError("AI_STYLE_MISSING")
        return selected, {"code": "explicit_sample"}
    if not samples:
        raise ValueError("AI_STYLE_EMPTY")
    if len(samples) == 1:
        return samples[0], {"code": "only_sample"}
    current = measure()
    if current.get("status") != "available":
        raise ValueError("AI_FIT_MEASUREMENT")
    scores = []
    for sample in samples:
        baseline = sample["before_analysis"]
        tone = float(np.mean([abs(current["luma_percentiles"][key] - baseline["luma_percentiles"][key])
                              for key in current["luma_percentiles"]]))
        a = np.array([current["hues"][name]["share"] for name in MIXER_CHANNELS])
        b = np.array([baseline["hues"][name]["share"] for name in MIXER_CHANNELS])
        overlap = float(np.minimum(a / a.sum(), b / b.sum()).sum()) if a.sum() and b.sum() else 0.0
        face = (abs(bool(current["face_count"]) - bool(baseline["face_count"]))
                if "face_count" in current and "face_count" in baseline else 0)
        scores.append((tone + (1 - overlap) + face, sample, {"code": "measured_similarity", "tone_distance": tone,
                       "color_overlap": overlap, "face_mismatch": bool(face),
                       "interpretation": "Measured resemblance does not establish semantic comparability."}))
    _score, selected, reason = min(scores, key=lambda item: item[0])
    return selected, reason


def _limit_points(points):
    """控制点多于助手可写的个数时，逐个去掉对曲线影响最小的点。"""
    target = curve_lut(points, 256)
    while len(points) > AGENT_CURVE_POINTS[1]:
        points = min((points[:index] + points[index + 1:] for index in range(1, len(points) - 1)),
                     key=lambda rest: float(np.abs(curve_lut(rest, 256) - target).max()))
    return points


def _int_curve(points):
    return (len(points) >= AGENT_CURVE_POINTS[0]
            and points[0][0] == 0 and points[-1][0] == 255
            and all(type(x) is int and type(y) is int and 0 <= x <= 255 and 0 <= y <= 255 for x, y in points)
            and all(a[0] < b[0] for a, b in zip(points, points[1:])))


def _shift_curve(current, before, after, scale):
    """现有曲线加上样例的改动：在三条曲线的控制点上取值。"""
    if current == before and scale == 1 and _int_curve(after):
        return _limit_points([[x, y] for x, y in after])
    levels = np.arange(256)
    current_lut, before_lut, after_lut = (curve_lut(points, 256).astype(np.float64) * 255
                                          for points in (current, before, after))
    shifted = np.clip(current_lut + scale * (after_lut - before_lut), 0, 255)
    if np.all(np.diff(current_lut) >= 0) and np.all(np.diff(after_lut) >= 0):
        # 两条都只升不降时，叠加结果也不许折返
        shifted = np.maximum.accumulate(shifted)
    positions = sorted({0, 255, *(int(np.clip(round(point[0]), 0, 255))
                                  for points in (current, before, after) for point in points)})
    return _limit_points([[int(x), int(round(float(np.interp(x, levels, shifted))))] for x in positions])


def style_changes(sample, photo, *, strength=100, preserve=(), beauty=True):
    """把样例的改动按强度加到照片自己的参数上，返回（各工具要写入的值，跳过的项目）。

    只算参数，不渲染也不测量；photo 只用到 color、beauty、filter 三组参数。"""
    scale, delta = strength / 100, reusable_delta(sample)
    changes, skipped = {}, []

    def locked(path):
        return any(path == key or path.startswith(key + ".") for key in preserve)

    def write(tool, path, value, updated, *keys):
        if updated == value:
            return
        if locked(path):
            skipped.append({"field": path, "code": "locked"})
            return
        target = changes.setdefault(tool, {})
        for key in keys[:-1]:
            target = target.setdefault(key, {})
        target[keys[-1]] = updated

    def shift(tool, path, value, change, bounds, *keys):
        raw = value + change * scale
        if not bounds[0] <= raw <= bounds[1] and not locked(path):
            skipped.append({"field": path, "code": "at_upper_limit" if raw > bounds[1] else "at_lower_limit"})
        write(tool, path, value, int(round(np.clip(raw, *bounds))), *keys)

    color = {**COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version), **dict(photo.color)}
    for key, change in delta["color"].items():
        shift("color", key, color[key], change, TOOLS["color"].ranges[key], key)
    mixer = mixer_values(color.get("color_mixer"))
    for name, parts in delta["mixer"].items():
        for part, change in parts.items():
            shift("color", f"color_mixer.{name}.{part}", mixer[name][part], change, (-100, 100), "color_mixer", name, part)
    curves = curve_channels(color.get("curves"))
    for channel, (before, after) in delta["curves"].items():
        write("color", "curves." + channel, curves[channel], _shift_curve(curves[channel], before, after, scale),
              "curves", channel)
    retouch = {**BEAUTY_PARAMETERS.defaults(BEAUTY_PARAMETERS.version), **dict(photo.beauty)}
    for key, change in delta["beauty"].items():
        if beauty:
            shift("beauty", "beauty." + key, retouch[key], change, TOOLS["beauty"].ranges[key], key)
        else:
            skipped.append({"field": "beauty." + key, "code": "beauty_unavailable"})
    recorded = sample.get("filter")
    if recorded and recorded.get("entry"):
        entry = next((item for item in filter_entries() if item.entry_id == recorded["entry"]), None)
        if entry is None:
            skipped.append({"field": "filter", "code": "filter_missing"})
        elif not filter_usable(entry):
            skipped.append({"field": "filter", "code": "lut_missing"})
        else:
            suggested = {"id": entry.entry_id, "strength": round(recorded["strength"] * scale)}
            if TOOLS["filter"].changed(photo, TOOLS["filter"].normalize(suggested, photo)):
                if locked("filter"):
                    skipped.append({"field": "filter", "code": "locked"})
                else:
                    changes["filter"] = suggested
    return changes, skipped


def apply_style_suggestion(context, style, *, measure, sample_id="", strength=100, preserve=(), beauty=True):
    sample, reason = select_style_sample(style, lambda: measure(context.workflow, ANALYSIS_EDGE), sample_id)
    changes, skipped = (style_changes(sample, context, strength=strength, preserve=preserve, beauty=beauty)
                        if strength else ({}, [{"field": "strength", "code": "zero_strength"}]))
    return {"status": "suggested" if changes else "no_changes", "adjustments": changes,
            "style": {key: style[key] for key in ("id", "name", "version")},
            "sample": sample["id"], "selection": reason, "skipped": skipped}


def _agent_curve(points):
    if _int_curve(points):
        return _limit_points([[x, y] for x, y in points])
    levels = np.arange(256)
    values = np.clip(curve_lut(points, 256).astype(np.float64) * 255, 0, 255)
    positions = sorted({0, 255, *(int(np.clip(round(point[0]), 0, 255)) for point in points)})
    return _limit_points([[int(x), int(round(float(np.interp(x, levels, values))))] for x in positions])


def _pin_preserved(photo, source, preserve):
    if not preserve:
        return photo

    def locked(path):
        return any(path == key or path.startswith(key + ".") for key in preserve)

    color = {**COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version), **copy.deepcopy(dict(photo.color))}
    source_color = {**COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version), **dict(source.color)}
    for key in TOOLS["color"].ranges:
        if locked(key):
            color[key] = source_color[key]
    curves = curve_channels(color.get("curves"))
    source_curves = curve_channels(source_color.get("curves"))
    for channel in curves:
        if locked("curves." + channel):
            curves[channel] = copy.deepcopy(source_curves[channel])
    color["curves"] = curves
    mixer = mixer_values(color.get("color_mixer"))
    source_mixer = mixer_values(source_color.get("color_mixer"))
    for name, parts in mixer.items():
        for part in parts:
            if locked(f"color_mixer.{name}.{part}"):
                parts[part] = source_mixer[name][part]
    color["color_mixer"] = mixer
    beauty = {**BEAUTY_PARAMETERS.defaults(BEAUTY_PARAMETERS.version), **copy.deepcopy(dict(photo.beauty))}
    source_beauty = {**BEAUTY_PARAMETERS.defaults(BEAUTY_PARAMETERS.version), **dict(source.beauty)}
    for key in TOOLS["beauty"].ranges:
        if locked("beauty." + key):
            beauty[key] = source_beauty[key]
    updates = {"color": color, "beauty": beauty}
    if locked("filter"):
        updates["filter"] = copy.deepcopy(dict(source.filter))
    return with_adjustments(photo, updates)


def _tool_writes(photo, target, suggested):
    adjustments = {}
    current_color = TOOLS["color"].written(photo.color)
    target_color = TOOLS["color"].written(target.color)
    color = {key: target_color[key] for key in TOOLS["color"].ranges if target_color[key] != current_color[key]}
    suggested_curves = suggested.get("color", {}).get("curves", {})
    curves = {channel: suggested_curves[channel] if channel in suggested_curves else _agent_curve(points)
              for channel, points in target_color["curves"].items() if points != current_color["curves"][channel]}
    if curves:
        color["curves"] = curves
    mixer = {name: {part: value for part, value in parts.items() if value != current_color["color_mixer"][name][part]}
             for name, parts in target_color["color_mixer"].items()}
    mixer = {name: parts for name, parts in mixer.items() if parts}
    if mixer:
        color["color_mixer"] = mixer
    if color:
        adjustments["color"] = color
    current_beauty = TOOLS["beauty"].written(photo.beauty)
    target_beauty = TOOLS["beauty"].written(target.beauty)
    beauty = {key: target_beauty[key] for key in TOOLS["beauty"].ranges if target_beauty[key] != current_beauty[key]}
    if beauty:
        adjustments["beauty"] = beauty
    current_filter = TOOLS["filter"].written(photo.filter)
    target_filter = TOOLS["filter"].written(target.filter)
    if target_filter != current_filter:
        if "filter" in suggested:
            adjustments["filter"] = suggested["filter"]
        elif is_empty(target_filter):
            adjustments["filter"] = {"id": "none"}
        else:
            info = describe_filter(target_filter, filter_entries())
            entry = next((item for item in filter_entries() if info and item.entry_id == info["entry"]), None)
            if entry is not None and filter_usable(entry):
                adjustments["filter"] = {"id": entry.entry_id, "strength": info["strength"]}
    return adjustments


def replace_style_suggestion(context, start, style, *, measure, sample_id="", strength=100, preserve=(), beauty=True):
    if start is context:
        return apply_style_suggestion(context, style, measure=measure, sample_id=sample_id,
                                      strength=strength, preserve=preserve, beauty=beauty)
    base = _pin_preserved(start, context, preserve)
    result = apply_style_suggestion(base, style, measure=measure, sample_id=sample_id,
                                    strength=strength, preserve=preserve, beauty=beauty)
    target = styled(base, result["adjustments"])
    adjustments = _tool_writes(context, target, result["adjustments"])
    result["adjustments"] = adjustments
    result["status"] = "suggested" if adjustments else "no_changes"
    return result


def styled(photo, changes):
    """照片并入 style_changes 给出的改动之后的样子。"""
    return with_adjustments(photo, {tool: TOOLS[tool].changed(photo, TOOLS[tool].normalize(values, photo))
                                    for tool, values in changes.items()})


def parameter_writes(photo, target):
    """把照片改成 target 的样子要写哪些面板参数，按工具分组；相同的不写。"""
    writes = {tool: TOOLS[tool].changed(photo, TOOLS[tool].written(getattr(target, tool))) for tool in TOOLS}
    return {tool: values for tool, values in writes.items() if values}
