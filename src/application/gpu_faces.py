from dataclasses import dataclass
import hashlib

from ..core.contracts.gpu import GpuExecutionError
from ..core.contracts.beauty import FaceAnalysisSnapshot
from ..core.face_regions import OVAL


ROW = 486


@dataclass(frozen=True)
class DeviceFaceSnapshot:
    identity: tuple
    reference_size: tuple
    detection_size: tuple
    artifact: object
    session: object

    @property
    def backend_identity(self):
        return self.artifact.backend_identity

    def regions(self, index, size, cancelled=lambda: False, *, include_support=True, required=None):
        from .gpu_face_regions import prepare_regions
        return prepare_regions(self, index, size, cancelled, include_support=include_support, required=required)


class FaceGeometry:
    def __init__(self, backend, identity):
        self.backend, self.identity = backend, identity

    def op(self, source, mode, size, cancelled, *, auxiliary=None, tensor=None, args=(), data=()):
        artifact = self.backend.resolve(source.gpu_image if hasattr(source, "gpu_image") else source, cancelled)
        other = self.backend.resolve(auxiliary or artifact, cancelled)
        identity = (self.identity, mode, size, tuple(args), tuple(data), other.resident.identity,
                    tensor.resident.identity if tensor is not None else ())
        return self.backend.operate(artifact, "face." + str(mode), identity, size, lambda device, abort:
            device.face_op(artifact.resident.carrier, other.resident.carrier, mode, list(args), list(data), *size,
                tensor.resident.carrier if tensor is not None else None, abort), cancelled)


def upload_face_snapshot(backend, source, snapshot, cancelled):
    import numpy as np
    from concurrent.futures import CancelledError
    if not isinstance(snapshot, FaceAnalysisSnapshot) or snapshot.reference_size != source.orig_size:
        raise GpuExecutionError("beauty_input", "CPU face snapshot reference size mismatch")
    if len(snapshot.faces) > 50:
        raise GpuExecutionError("face_metadata", "CPU face snapshot exceeds the face limit")
    count = max(1, len(snapshot.faces))
    with backend.compute.suspend(cancelled), backend.resources.working_memory(ROW * count * 16, cancelled):
        with backend.compute.borrow(cancelled, threads=1):
            records = np.zeros((count, ROW, 4), np.float32)
            for index, face in enumerate(snapshot.faces):
                if cancelled():
                    raise CancelledError()
                records[index, 4, 1] = 1
                records[index, 2, 0] = {"ready": 1, "face_too_small": 2, "insufficient_landmarks": 3}[face.status]
                if face.status != "ready":
                    continue
                points = np.asarray(face.points, np.float32)
                if points.shape != (478, 2) or not np.isfinite(points).all():
                    raise GpuExecutionError("face_metadata", "CPU face landmarks do not match the GPU geometry contract")
                records[index, 8:, :2] = points
                records[index, 8:, 3] = 1
                records[index, 0, :2], records[index, 0, 2:] = points.min(axis=0), points.max(axis=0)
                oval = points[list(OVAL)]
                records[index, 1, :2], records[index, 1, 2:] = oval.min(axis=0), oval.max(axis=0)
            if not snapshot.faces and snapshot.status == "insufficient_landmarks":
                records[0, 7, 0] = 1
            records.setflags(write=False)
            identity = ("cpu-face-snapshot-v2", snapshot.reference_size, snapshot.detection_size,
                        hashlib.sha256(records).hexdigest())
        artifact = backend.operate(source.gpu_image, "face.cpu_snapshot", identity, (ROW, count),
            lambda device, abort: device.upload_packed(records, abort), cancelled, input_identity=())
    return DeviceFaceSnapshot(snapshot.identity, snapshot.reference_size, snapshot.detection_size, artifact,
        FaceGeometry(backend, identity))
