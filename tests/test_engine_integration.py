"""引擎集成验收。

覆盖来源的 color_pipeline 对 base curve 的门控。RAW 经 DCP 的真路径由
test_dcp_color_science（无 RAW 时 skip）覆盖；此处用非 RAW 图隔离验证，不依赖 rawpy。
"""

import numpy as np
import pytest
from dataclasses import replace
from PIL import Image

from src.core.looks import look_stages
from src.core.photo_engine import _src_from_pil
from tests.support import apply_chain_v2


@pytest.fixture
def png_path(tmp_path):
    p = tmp_path / "sample.png"
    a = np.random.default_rng(7).integers(0, 256, (40, 60, 3), np.uint8)
    Image.fromarray(a, "RGB").save(p)
    return str(p)


# --------------------------------------------------- base curve 门控
def test_color_pipeline_gates_base_curve_for_raw_dcp_tonecurve(png_path):
    """RAW 经 DCP → 不施加 OPS 观感（防 double tone map）；默认 libraw /
    srgb-direct → 施加。门控由来源的 color_pipeline 驱动。"""
    base = _src_from_pil(Image.open(png_path).convert("RGB"))

    dcp_tc = replace(base, color_pipeline="dcp:Camera Standard",
                     dcp_has_tone_curve=True, source_format="raw")
    assert look_stages("ops_v2", dcp_tc.color_pipeline) == ()

    libraw = replace(base, color_pipeline="libraw", source_format="raw")
    assert look_stages("ops_v2", libraw.color_pipeline)

    assert look_stages("ops_v2", base.color_pipeline)  # srgb-direct


# --------------------------------------------------- 带 DCP 来源信息的渲染
def test_dcp_source_neutral_roundtrip_le_1_lsb(png_path):
    """来源带 DCP tone curve 时，零调整仍 ≤1 LSB。"""
    img = Image.open(png_path).convert("RGB")
    out = apply_chain_v2(img, {}, color_pipeline="dcp:Test", dcp_has_tone_curve=True, source_format="raw")
    assert out.size == img.size and out.mode == "RGB"
    assert np.abs(np.asarray(img, np.int16) - np.asarray(out, np.int16)).max() <= 1


def test_dcp_source_edits_render_finite_values(png_path):
    img = Image.open(png_path).convert("RGB")
    out = apply_chain_v2(img, {"exposure": 0.2, "shadows": 20}, color_pipeline="dcp:X",
                         dcp_has_tone_curve=True, source_format="raw")
    assert out.size == img.size and out.mode == "RGB"
    assert np.isfinite(np.asarray(out)).all()
