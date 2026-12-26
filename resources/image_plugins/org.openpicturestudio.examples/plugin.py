import numpy as np


def process(pixels, params, info):
    """pixels: float32, height x width x 3, linear sRGB. Return an array of the same shape."""
    if info["node_id"] == "exposure":
        return pixels * np.float32(2 ** params["stops"])
    rng = np.random.default_rng(params.get("seed"))
    return pixels + rng.standard_normal(pixels.shape, dtype=np.float32) * np.float32(params["amount"])
