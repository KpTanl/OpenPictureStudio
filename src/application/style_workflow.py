from __future__ import annotations

import copy
from dataclasses import dataclass, replace

import numpy as np

from ..core.photo_engine import curve_lut
from ..core.mixer_sampling import MIXER_CHANNELS
from ..core.tools.color import curve_channels, mixer_values
from ..core.tools.filter import is_empty
from .assistant_tools import (AGENT_CURVE_POINTS, TOOLS, filter_entries, filter_usable, path_covered, pin_paths,
                              with_adjustments, workflow_states)
from .filter_library import describe_filter
from .photo_analysis import ANALYSIS_EDGE, encode_jpeg, reference_thumbnail

PER_PHOTO_KEYS = ("exposure_amt", "temperature", "tint")
# 套用风格写入的那一步：用户点「套用」，成组套用，助手成组套用。标签随项目保存，界面据此写说明，再次套用时据此换掉上一次
STYLE_APPLY_LABEL = "ai.style.apply"
STYLE_LABELS = (STYLE_APPLY_LABEL, "batch.style", "ai.batch.style")


@dataclass(frozen=True)
class PhotoEdit:
    """一版工作流，以及它里面各工具的面板参数。"""
    workflow: object
    color: dict
    beauty: dict
    filter: dict

    @classmethod
    def of(cls, workflow):
        return cls(workflow, **workflow_states(workflow))


def before_style(core, session_id, workflow):
    """连续套用风格之前的那一版：再套一次是换掉上一次，不叠加。最后一步不是套用风格时就是当前这一版。"""
    timeline = core.history_timeline(session_id)
    if not timeline.success:
        raise ValueError("AI_PHOTO_CHANGED")
    line = timeline.data["revisions"][:timeline.data["current"] + 1]
    if line and line[-1].label in STYLE_LABELS and line[-1].workflow_hash == workflow.workflow_hash():
        earlier = next((revision for revision in reversed(line) if revision.label not in STYLE_LABELS), None)
        if earlier is not None:
            found = core.revision_workflow(session_id, earlier.revision_id)
            if not found.success:
                raise ValueError("AI_PHOTO_CHANGED")
            workflow = found.data
    return PhotoEdit.of(workflow)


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
    for tool in ("color", "beauty"):
        old, new = TOOLS[tool].full(before[tool]), TOOLS[tool].full(after[tool])
        result[tool] = {key: new[key] - old[key] for key in TOOLS[tool].ranges if new[key] != old[key]}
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
              "full_color": TOOLS["color"].full(after["color"]),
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


def filter_problem(sample):
    """样例的滤镜现在用不了的原因；能用或没有滤镜时为 None。"""
    recorded = sample.get("filter")
    if not recorded or not recorded.get("entry"):
        return None
    entry = next((item for item in filter_entries() if item.entry_id == recorded["entry"]), None)
    return "filter_missing" if entry is None else None if filter_usable(entry) else "lut_missing"


def style_changes(sample, photo, *, strength=100, preserve=(), beauty=True):
    """把样例的改动按强度加到照片自己的参数上，返回（各工具要写入的值，跳过的项目）。

    只算参数，不渲染也不测量；photo 只用到 color、beauty、filter 三组参数。"""
    scale, delta = strength / 100, reusable_delta(sample)
    changes, skipped = {}, []

    def write(tool, path, value, updated, *keys):
        if updated == value:
            return
        if path_covered(path, preserve):
            skipped.append({"field": path, "code": "locked"})
            return
        target = changes.setdefault(tool, {})
        for key in keys[:-1]:
            target = target.setdefault(key, {})
        target[keys[-1]] = updated

    def shift(tool, path, value, change, bounds, *keys):
        raw = value + change * scale
        if not bounds[0] <= raw <= bounds[1] and not path_covered(path, preserve):
            skipped.append({"field": path, "code": "at_upper_limit" if raw > bounds[1] else "at_lower_limit"})
        write(tool, path, value, int(round(np.clip(raw, *bounds))), *keys)

    color = TOOLS["color"].full(photo.color)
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
    retouch = TOOLS["beauty"].full(photo.beauty)
    for key, change in delta["beauty"].items():
        if beauty:
            shift("beauty", "beauty." + key, retouch[key], change, TOOLS["beauty"].ranges[key], key)
        else:
            skipped.append({"field": "beauty." + key, "code": "beauty_unavailable"})
    recorded, problem = sample.get("filter"), filter_problem(sample)
    if problem:
        skipped.append({"field": "filter", "code": problem})
    elif recorded and recorded.get("entry"):
        suggested = {"id": recorded["entry"], "strength": round(recorded["strength"] * scale)}
        if TOOLS["filter"].changed(photo, TOOLS["filter"].normalize(suggested, photo)):
            if path_covered("filter", preserve):
                skipped.append({"field": "filter", "code": "locked"})
            else:
                changes["filter"] = suggested
    return changes, skipped


def _without_sample(photo, sample, *, beauty=True):
    """照片的调色或美颜正好是样例的结果时，退回样例改前的取值；返回（退回之后的照片，退回了哪几组）。

    在存风格的那张照片上再套一次，因此也是换掉，不叠加。滤镜写的是绝对值，不用退。"""
    delta, groups = reusable_delta(sample), {}
    color, saved = TOOLS["color"].full(photo.color), TOOLS["color"].full(sample.get("full_color"))
    mixer, saved_mixer = mixer_values(color.get("color_mixer")), mixer_values(saved.get("color_mixer"))
    curves = curve_channels(color.get("curves"))
    if ((delta["color"] or delta["mixer"] or delta["curves"]) and sample.get("full_color")
            and all(color[key] == saved[key] for key in delta["color"])
            and all(mixer[name][part] == saved_mixer[name][part] for name, parts in delta["mixer"].items() for part in parts)
            and all(np.array_equal(curves[channel], after) for channel, (_before, after) in delta["curves"].items())):
        groups["color"] = {
            **photo.color, **{key: color[key] - change for key, change in delta["color"].items()},
            "color_mixer": {name: {part: value - delta["mixer"].get(name, {}).get(part, 0) for part, value in parts.items()}
                            for name, parts in mixer.items()},
            "curves": {**curves, **{channel: before for channel, (before, _after) in delta["curves"].items()}}}
    retouch, saved = TOOLS["beauty"].full(photo.beauty), sample.get("full_beauty") or {}
    if beauty and delta["beauty"] and all(retouch[key] == saved.get(key) for key in delta["beauty"]):
        groups["beauty"] = {**retouch, **{key: retouch[key] - change for key, change in delta["beauty"].items()}}
    return replace(photo, **groups), tuple(groups)


def _is_sample_result(photo, sample):
    """样例改过的调色和美颜，照片上都正好是样例的结果。"""
    delta = reusable_delta(sample)
    changed = {group for group, parts in (("color", ("color", "mixer", "curves")), ("beauty", ("beauty",)))
               if any(delta[part] for part in parts)}
    return bool(changed) and changed == set(_without_sample(photo, sample)[1])


def _without_groups(sample, groups):
    dropped = {"color": ("color", "mixer"), "beauty": ("beauty",)}
    keys = {key for group in groups for key in dropped[group]}
    return {**sample, "delta": {key: value for key, value in sample["delta"].items() if key not in keys},
            **({"curves": {"before": None, "after": None}} if "color" in groups else {})}


def restyle(photo, start, sample, *, strength=100, preserve=(), beauty=True):
    """换掉照片上一次套用的风格。start 是上一次套用之前的样子（before_style），preserve 列出的参数跟着 photo。

    曝光和白平衡是每张照片自己的，总是跟着 photo。返回（建议的改动，跳过的项目，套好之后的照片）。只算参数，不渲染。"""
    preserve = (*PER_PHOTO_KEYS, *preserve)
    start = pin_paths(start, photo, preserve)
    base, returned = _without_sample(start, sample, beauty=beauty)
    if not strength:
        return {}, [{"field": "strength", "code": "zero_strength"}], pin_paths(base, photo, preserve)
    if strength == 100 and returned:
        # 本来就是样例的结果：这几组照原样，不经过曲线取整
        base, sample = start, _without_groups(sample, returned)
    changes, skipped = style_changes(sample, base, strength=strength, preserve=preserve, beauty=beauty)
    return changes, skipped, pin_paths(styled(base, changes), photo, preserve)


def _tool_writes(photo, target, suggested):
    """把照片改成 target 的样子，写成模型能照原样交给编辑工具的取值；suggested 里现成的曲线与滤镜直接用。"""
    writes = {}
    for tool in ("color", "beauty"):
        now, goal = TOOLS[tool].written(getattr(photo, tool)), TOOLS[tool].written(getattr(target, tool))
        writes[tool] = {key: goal[key] for key in TOOLS[tool].ranges if goal[key] != now[key]}
        if tool == "color":
            ready = suggested.get("color", {}).get("curves", {})
            curves = {channel: ready.get(channel) or _shift_curve(points, points, points, 1)
                      for channel, points in goal["curves"].items() if points != now["curves"][channel]}
            mixer = {name: {part: value for part, value in parts.items() if value != now["color_mixer"][name][part]}
                     for name, parts in goal["color_mixer"].items() if parts != now["color_mixer"][name]}
            writes[tool].update({key: value for key, value in (("curves", curves), ("color_mixer", mixer)) if value})
    goal = TOOLS["filter"].written(target.filter)
    if goal != TOOLS["filter"].written(photo.filter):
        if "filter" in suggested:
            writes["filter"] = suggested["filter"]
        elif is_empty(goal):
            writes["filter"] = {"id": "none"}
        else:
            entries = filter_entries()
            info = describe_filter(goal, entries)
            entry = next((item for item in entries if item.entry_id == info["entry"]), None)
            if entry is not None and filter_usable(entry):
                writes["filter"] = {"id": entry.entry_id, "strength": info["strength"]}
    return {tool: values for tool, values in writes.items() if values}


def _suggest(context, start, style, *, measure, sample_id="", preserve=(), **options):
    """挑好样例，换掉上一次；返回（结果，套好之后的照片）。结果里的 adjustments 由调用方填写。"""
    own = (next((sample for sample in style["samples"] if _is_sample_result(start, sample)), None)
           if not sample_id and len(style["samples"]) > 1 else None)
    sample, reason = ((own, {"code": "own_sample"}) if own is not None else
                      select_style_sample(style, lambda: measure(start.workflow, ANALYSIS_EDGE), sample_id))
    changes, skipped, target = restyle(context, start, sample, preserve=preserve, **options)
    return {"adjustments": changes, "style": {key: style[key] for key in ("id", "name", "version")},
            "sample": sample["id"], "selection": reason, "skipped": skipped}, target


def replace_style_suggestion(context, start, style, **options):
    """给模型的建议：换掉上一次套用的风格，取值能直接交给编辑工具。"""
    result, target = _suggest(context, start, style, **options)
    result["adjustments"] = _tool_writes(context, target, result["adjustments"])
    result["status"] = "suggested" if result["adjustments"] else "no_changes"
    return result


def place_style(context, start, style, *, builder, **options):
    """用户直接套用：换掉上一次套用的风格，写进面板的整组取值。"""
    result, target = _suggest(context, start, style, **options)
    values = parameter_writes(start, target)
    result["adjustments"] = parameter_writes(context, target)
    result["workflow"] = builder(values.get("color", {}), workflow=start.workflow,
                                 beauty=values.get("beauty"), filter=values.get("filter"))
    return result


def styled(photo, changes):
    """照片并入 style_changes 给出的改动之后的样子。"""
    return with_adjustments(photo, {tool: TOOLS[tool].changed(photo, TOOLS[tool].normalize(values, photo))
                                    for tool, values in changes.items()})


def parameter_writes(photo, target):
    """把照片改成 target 的样子要写哪些面板参数，按工具分组；相同的不写。"""
    writes = {tool: TOOLS[tool].changed(photo, TOOLS[tool].written(getattr(target, tool))) for tool in TOOLS}
    return {tool: values for tool, values in writes.items() if values}
