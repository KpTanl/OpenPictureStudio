import hashlib

from ..core.contracts.models import ModelDescriptor, ModelFile, ModelKey, ModelSnapshot
from ..core.tools.id_photo_alignment import face_cascade_path


def bundled_models():
    import cv2
    path = face_cascade_path()
    if path.is_file():
        content = path.read_bytes()
        file = ModelFile(path.name, len(content), hashlib.sha256(content).hexdigest(), "")
        descriptor = ModelDescriptor(ModelKey("opencv-haar", "cv" + cv2.__version__),
            "OpenCV Haar", "face_detection", "bundled", (file,), "OpenCV " + cv2.__version__, "BSD-3-Clause", runtime="")
        yield ModelSnapshot(descriptor, "bundled", installed_bytes=file.disk_size, paths=((file.name, str(path)),))
