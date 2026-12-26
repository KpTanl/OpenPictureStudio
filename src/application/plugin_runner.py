"""插件进程的入口。源码版直接运行本文件，打包版由 main.py 转到这里；只用标准库和 numpy，不载入 OPS 的其他部分。

参数是 <方式> <插件目录> <入口文件>：
  serve  入口文件里有 process(pixels, params, info)。进程留着重复用，照片走共享内存，任务和答复各占一行 JSON
  run    入口文件是一个脚本，自己从标准输入读请求、读写 NPY，算完退出
"""

from __future__ import annotations

import json
import os
import sys
import traceback

LARGE_SEGMENT = 64 * 1024 ** 2  # 超过这么大的共享内存用完就放掉，不跟着空闲的进程留着


def arrays(buffer, shapes):
    """共享内存里依次排着的几块 float32 数组。"""
    import numpy as np
    offset, result = 0, []
    for shape in shapes:
        array = np.ndarray(tuple(shape), np.float32, buffer, offset)
        offset += array.nbytes
        result.append(array)
    return result


class _Segment:
    """打开着的共享内存；宿主换了一块才重新打开。"""

    def __init__(self):
        self._memory = None

    def buffer(self, name):
        from multiprocessing import shared_memory
        if self._memory is None or self._memory.name != name:
            self._release()
            self._memory = shared_memory.SharedMemory(name=name)
        return self._memory.buf

    def _release(self):
        memory, self._memory = self._memory, None
        if memory is not None:
            try:
                memory.close()
            except BufferError:
                pass  # 插件还留着上一张照片的引用

    def trim(self):
        if self._memory is not None and self._memory.size > LARGE_SEGMENT:
            self._release()


def _compute(process, job, segment):
    import numpy as np
    from time import perf_counter
    buffer = segment.buffer(job["memory"])
    pixels, *alpha = arrays(buffer, job["input"])
    started = perf_counter()
    result = process(pixels, job["params"], {**job["info"], "alpha": alpha[0] if alpha else None})
    seconds = perf_counter() - started
    result, alpha = result if isinstance(result, tuple) else (result, None)
    # 结果写回同一块内存，所以透明度先拿出来，免得被像素盖掉
    values = [np.asarray(result)] if alpha is None else [np.asarray(result), np.array(alpha)]
    for value, target in zip(values, arrays(buffer, job["output"])):
        if value.shape != target.shape:
            raise ValueError(f"process() returned shape {value.shape}, expected {target.shape}")
        np.copyto(target, value, casting="same_kind")
    return {"alpha": alpha is not None, "seconds": seconds}


def _failure(error):
    traceback.print_exc()
    return {"error": traceback.format_exception_only(type(error), error)[-1].strip()}


def _serve(entry):
    # 答复走原来的标准输出；插件自己打印的内容改写到日志
    channel = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    def answer(value):
        channel.write(json.dumps(value) + "\n")
        channel.flush()

    try:
        from importlib import util
        import numpy  # noqa: F401  先载入，第一张照片不用等
        spec = util.spec_from_file_location("ops_plugin", entry)
        module = sys.modules["ops_plugin"] = util.module_from_spec(spec)
        spec.loader.exec_module(module)
        process = module.process
    except BaseException as error:
        answer(_failure(error))
        return 1
    answer({"ready": True})
    segment = _Segment()
    for line in sys.stdin:
        try:
            reply = _compute(process, json.loads(line), segment)
        except BaseException as error:
            reply = _failure(error)
        segment.trim()
        answer(reply)
    return 0


def _run(entry):
    import runpy
    sys.argv = [entry]
    try:
        runpy.run_path(entry, run_name="__main__")
    except SystemExit as stopped:
        return stopped.code if type(stopped.code) is int else int(stopped.code is not None)
    except BaseException:
        traceback.print_exc()
        return 1
    return 0


def run(arguments):
    mode, root, entry = arguments
    sys.dont_write_bytecode = True  # 不往插件目录里写 __pycache__，插件的指纹才不变
    sys.path[:0] = [root, os.path.join(root, "lib")]
    streams = [stream for stream in (sys.stdout, sys.stderr) if stream is not None]
    for stream in streams:
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        return {"serve": _serve, "run": _run}[mode](os.path.join(root, entry))
    finally:
        for stream in streams:
            stream.flush()


if __name__ == "__main__":
    sys.path.pop(0)  # 本文件所在的目录，不是插件的
    sys.exit(run(sys.argv[1:]))
