"""证件照的人像对齐：找出画面里最主要的人脸，并按指引的位置算出裁切范围。

坐标都是输入画面的像素，矩形是（左、上、右、下）。检测较慢，由调用方放到后台执行。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from .id_photo import PORTRAIT_GUIDE


def face_cascade_path() -> Path:
    """OpenCV 自带的正面人脸检测文件。"""
    import cv2

    return Path(cv2.data.haarcascades) / "haarcascade_frontalface_alt2.xml"


def detect_primary_face(image: Image.Image) -> tuple[int, int, int, int] | None:
    """画面里最大的正面人脸；没有时为 None，不拿颜色相近的天空、沙滩去猜。"""
    import cv2

    gray = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
    # OpenCV 打不开带中文或重音字母的路径，所以读成内容再交给它
    data = cv2.FileStorage(face_cascade_path().read_text("utf-8"), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
    cascade = cv2.CascadeClassifier()
    cascade.read(data.getFirstTopLevelNode())
    side = max(40, min(image.size) // 12)
    faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(side, side))
    if len(faces) == 0:
        return None
    x, y, width, height = max(faces, key=lambda rect: rect[2] * rect[3])
    return int(x), int(y), int(x + width), int(y + height)


def portrait_crop_rect(image_size, ratio, face) -> tuple[int, int, int, int]:
    """符合宽高比 ratio 的裁切范围：头顶与下巴落在指引的位置上，左右以人脸居中，收在画面以内。"""
    image_width, image_height = image_size
    x1, y1, x2, y2 = face
    face_width, face_height = max(1, x2 - x1), max(1, y2 - y1)
    head_top = max(0.0, y1 - face_height * PORTRAIT_GUIDE["head_top_pad_ratio"])
    chin = min(float(image_height), y2 + face_height * PORTRAIT_GUIDE["chin_bottom_pad_ratio"])
    height = (chin - head_top) / (PORTRAIT_GUIDE["chin_ratio"] - PORTRAIT_GUIDE["head_top_ratio"])
    # 很窄的自定义规格：至少容得下整个头
    height = max(height, face_width * 1.2 / ratio)
    height = min(height, float(image_height), image_width / ratio)
    width, height = max(1, int(round(height * ratio))), max(1, int(round(height)))
    left = int(round(x1 + face_width / 2 - width / 2))
    top = int(round(head_top - height * PORTRAIT_GUIDE["head_top_ratio"]))
    left = max(0, min(image_width - width, left))
    top = max(0, min(image_height - height, top))
    return left, top, left + width, top + height
