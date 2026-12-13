"""项目资源类型表：按资源条目的 type 找到它的仓。

项目保存、打开、引用核对、导出快照、导出保护和报错都只经过这张表，不按资源类型写分支。
每个仓自己说明：
  - asset_type：条目里的类型名；suffix：文件后缀；
  - schema_version：用到这种资源的项目至少是几版；error_key：缺失或损坏时的文案键；
  - bundled(digest)：是否程序自带（程序自带的不拷进项目）；
  - entry(digest, reference)：把工具交出的引用补成清单条目（type、size）；
  - path(digest)、validate(path, digest, size, cancelled)、import_asset(path, digest, size, cancelled)。
哪些参数引用了资源，由各工具在 tool_modules 里登记的 asset_references 交出。
"""
from __future__ import annotations

from ..core.contracts import WorkflowGraph
from ..core.project.assets import ProjectAssetError
from .tool_modules import MODULES


def _tool_settings(node):
    if node.node_type == "tool":
        return node.params.get("tool_id"), node.params.get("settings", {})
    # 旧版内置节点（如 color_adjust）以工具名作节点类型，参数就是设置
    return node.node_type, node.params


class ProjectAssets:
    def __init__(self, stores):
        self._stores = {store.asset_type: store for store in stores}

    def store(self, asset_type):
        store = self._stores.get(asset_type)
        if store is None:
            raise ValueError("项目资产清单无效")
        return store

    @property
    def directories(self):
        return tuple(store.directory for store in self._stores.values())

    def error_key(self, error: ProjectAssetError):
        if error.message_key:
            return error.message_key
        store = self._stores.get(error.asset_type)
        return store.error_key if store is not None else "error.project.invalid"

    def references(self, workflows):
        """这些工作流用到、要随项目走的资源：{摘要: 条目}，跳过程序自带的。"""
        result = {}
        for workflow in workflows:
            for node in workflow.nodes:
                tool_id, settings = _tool_settings(node)
                module = MODULES.get(tool_id)
                if module is None or module.asset_references is None:
                    continue
                for digest, entry in module.asset_references(settings).items():
                    store = self.store(entry["type"])
                    if store.bundled(digest):
                        continue
                    if result.setdefault(digest, entry) != entry:
                        raise ValueError(store.error_key)
        return result

    def manifest(self, workflows):
        """项目的资源清单：条目加上本机的文件位置。"""
        return {digest: {**self.store(entry["type"]).entry(digest, entry), "path": str(self.local_path(digest, entry))}
                for digest, entry in self.references(workflows).items()}

    def schema_version(self, assets):
        return max((self.store(entry["type"]).schema_version for entry in assets.values()), default=1)

    def local_path(self, digest, entry):
        return self.store(entry["type"]).path(digest)

    def project_path(self, digest, entry):
        return "assets/" + digest + self.store(entry["type"]).suffix

    def validate(self, path, digest, entry, cancelled):
        """条目没有 size 时（工具交出的引用不带格点数）不核对尺寸。"""
        self.store(entry["type"]).validate(path, digest, entry.get("size"), cancelled)

    def import_asset(self, path, digest, entry, cancelled):
        self.store(entry["type"]).import_asset(path, digest, entry["size"], cancelled)

    def check_document(self, document):
        """清单里的类型都认得；工作流引用的资源都在清单里，且条目一致。"""
        for entry in document.assets.values():
            self.store(entry["type"])
        graphs = (*document.workflows.values(), document.draft)
        for digest, entry in self.references(WorkflowGraph.from_dict(graph) for graph in graphs).items():
            actual = document.assets.get(digest)
            if actual is None or any(actual[key] != value for key, value in entry.items()):
                store = self.store(entry["type"])
                raise ProjectAssetError(digest, store.asset_type, store.error_key)
