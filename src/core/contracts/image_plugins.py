from .tools import ToolReference


IMAGE_PLUGIN_API = 1
IMAGE_PLUGIN_RESOURCE = "image-plugin-api-1"
EFFECT_TOOL = "plugin_effect"  # 拖动时代替插件步骤的那一步（application/plugin_effects.py）


def is_plugin_tool(tool_id):
    """插件里的工具叫“发布者.插件.工具”，自带的工具名里没有点。"""
    return "." in tool_id


def plugin_digest(resources):
    """工具引用的资源里那个插件包的指纹；不是插件工具时为 None。"""
    return dict(resources).get(IMAGE_PLUGIN_RESOURCE)


def workflow_plugin_dependencies(graphs):
    dependencies = {}
    for graph in graphs:
        for node in graph.nodes:
            if node.node_type != "tool":
                continue
            reference = ToolReference.from_dict(node.params)
            digest = plugin_digest(reference.resources)
            if digest is not None:
                entry = {"tool_id": reference.tool_id, "params_version": reference.params_version,
                         "implementation_id": reference.implementation_id,
                         "implementation_version": reference.implementation_version, "api_version": IMAGE_PLUGIN_API}
                if entry not in dependencies.setdefault(digest, []):
                    dependencies[digest].append(entry)
    return {digest: sorted(entries, key=lambda entry: (entry["tool_id"], entry["implementation_version"]))
            for digest, entries in sorted(dependencies.items())}
