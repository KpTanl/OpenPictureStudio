"""拖动时的预览：插件步骤换成它最近的效果，画面不等插件；插件在后台按最新的画面接着算。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import logging
from threading import Event, Lock, Thread

from ..core.contracts.image_plugins import plugin_digest
from ..core.contracts.result import CoreOperationError
from ..core.contracts.tools import ToolReference
from ..core.contracts.workflow import WorkflowGraph
from ..core.workflow.executor import geometry_prefix, input_fingerprint
from .plugin_effects import EFFECT_REFERENCE, effect_key, effect_params

logger = logging.getLogger(__name__)
QUICK_SECONDS = .1  # 拖插件自己的滑块时，比这快就按正常大小真算
HALF_SECONDS = .4   # 比这快用 1/2 大小算效果，更慢用 1/4


def has_plugins(workflow):
    return any(node.node_type == "tool" and plugin_digest(ToolReference.from_dict(node.params).resources) is not None
               for node in workflow.nodes)


@dataclass
class _Refresh:
    session: object
    workflow: WorkflowGraph
    options: dict
    cancellation: Event = field(default_factory=Event)

    def leads_to(self, session, workflow):
        nodes = self.workflow.nodes
        return self.session.core_id == session.core_id and nodes == workflow.nodes[:len(nodes)]


class PluginPreview:
    def __init__(self, tools, render):
        """render(session, workflow, options) 真正算一遍工作流，算完返回 True；算到的插件步骤会记下新的效果。"""
        self._tools, self._render = tools, render
        self.refreshed = None  # 后台算完一次时调用（在后台线程里）
        self._lock = Lock()
        self._running = self._waiting = None

    def estimate(self, session, options):
        """返回 (画这一帧用的工作流, 用到的效果)；效果要留到这一帧画完。"""
        tools, workflow = self._tools, session.workflow
        registry = tools.preview_snapshot(workflow).registry
        nodes, effects, stale = list(workflow.nodes), [], 0
        for index, node in enumerate(workflow.nodes):
            reference = ToolReference.from_dict(node.params) if node.node_type == "tool" else None
            if reference is None or plugin_digest(reference.resources) is None:
                continue
            spec = registry.get(node.node_type, node.version)
            if not spec.inspect_params(node.params).success or not spec.preserves_geometry(node.params):
                continue
            before = workflow.nodes[:index]
            key = effect_key(options["source_identity"].path, geometry_prefix(before, registry).nodes, reference)
            effect = tools.plugin_effects.latest(key)
            if effect is None:
                continue
            scale = self._pixels(effect, options["max_dimension"]) / effect.pixels
            if effect.params != effect_params(node.params["settings"]):
                # 拖的是插件自己的滑块：缩小了算出效果，再放大乘到清楚的照片上
                seconds = effect.seconds * scale
                if seconds <= QUICK_SECONDS or not tools.supports_tool_proxy(reference.tool_id, reference):
                    continue
                self._render(session, self._until(workflow, index),
                             {**options, "max_dimension": options["max_dimension"] // (2 if seconds <= HALF_SECONDS else 4)})
                effect = tools.plugin_effects.latest(key)
            elif effect.upstream != input_fingerprint(before):
                stale = index + 1
            elif scale < 2 and spec.cacheable(node.params):
                continue  # 前面没有变，上次又是按正常大小算的：真结果还留着，直接用
            effects.append(effect)
            nodes[index] = replace(node, params=EFFECT_REFERENCE.to_params({"effect": effect.id}))
        if stale:
            self._refresh(_Refresh(session, self._until(workflow, stale - 1), options))
        return replace(workflow, nodes=tuple(nodes)), effects

    @staticmethod
    def _until(workflow, index):
        return replace(workflow, nodes=workflow.nodes[:index + 1])

    @staticmethod
    def _pixels(effect, side):
        height, width = effect.ratio.shape[:2]
        return side * side * min(height, width) / max(height, width)

    def _refresh(self, job):
        with self._lock:
            self._waiting = job
            if self._running is None:
                self._running, self._waiting = job, None
                Thread(target=self._work, name="ops-plugin-refresh", daemon=True).start()

    def _work(self):
        while True:
            job = self._running
            source_cancelled = job.options["source_is_cancelled"]
            cancelled = lambda: job.cancellation.is_set() or source_cancelled()
            finished = False
            try:
                finished = self._render(job.session, job.workflow, {**job.options, "is_cancelled": cancelled})
            except CoreOperationError as error:
                logger.debug("插件后台计算失败 key=%s details=%s", error.error.message_key, error.error.details)
            except Exception:
                logger.exception("插件后台计算出错")
            with self._lock:
                self._running, self._waiting = self._waiting, None
                following = self._running is not None
            if finished and self.refreshed is not None:
                try:
                    self.refreshed()
                except RuntimeError:
                    logger.debug("OPS 预览接收方已关闭")
            if not following:
                return

    def settle(self, session):
        """松手后算真结果：后台那次如果正是它的前半段就留着给它用，否则停掉，让出插件进程。"""
        with self._lock:
            self._waiting = None
            if self._running is not None and not self._running.leads_to(session, session.workflow):
                self._running.cancellation.set()
