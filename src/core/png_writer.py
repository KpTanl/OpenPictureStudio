"""8 位 PNG 写入，滤波、压缩和写盘都在原生模块里分带并行完成；每行的滤波选法与 Pillow 相同，解出的像素与 Pillow 写的一致。"""

import os


def write_png(pixels, target, *, channels, threads=1, level=6, cancelled=None):
    """pixels 为 HxWxC 的连续 uint8，写出前 channels 个通道（3 为 RGB，4 为 RGBA）；target 为路径或二进制流。
    cancelled 返回真时抛出 InterruptedError。"""
    import ops_accel

    options = dict(level=level, threads=max(1, threads), cancelled=cancelled)
    if isinstance(target, (str, os.PathLike)):
        ops_accel.png_write(pixels, channels, path=target, **options)
    else:
        target.write(ops_accel.png_write(pixels, channels, **options))
