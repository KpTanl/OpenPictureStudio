# 图像插件

[简体中文](image-plugins.md) | [English](image-plugins.en.md) | [Français](image-plugins.fr.md)

[返回首页](../README.md) · [文档目录](README.md)

这一页写给想给 OPS 写插件的人。一个插件是一个文件夹，里面有一份声明和一段处理照片的代码。装好后，它出现在编辑工作区工具栏的「插件」里，和自带工具一样可以撤销、保存和导出。

> **安全**：插件以你的身份运行，能读写你的文件，也能联网。单独的进程只能防止它崩溃时连累 OPS，不能防止它做坏事。只安装你信任的插件。

## 先试一个

仓库里有一个[示例插件](../resources/image_plugins/org.openpicturestudio.examples)。把它打成插件包：

```powershell
Compress-Archive resources/image_plugins/org.openpicturestudio.examples/* example.zip
Rename-Item example.zip example.opsplugin
```

然后打开 OPS 的「设置」→「工具」，点「安装插件…」，选 `example.opsplugin`。

`.opsplugin` 就是 ZIP。直接打包文件夹里的内容，或者打包整个文件夹，两种都可以。

## 最小的插件

`plugin.json` 说明插件是什么、有哪些参数：

```json
{
  "manifest_version": "2.0",
  "runtime": "subprocess_python",
  "plugin_id": "my_name.brighten",
  "version": "1.0",
  "name": "提亮",
  "entrypoint": "plugin.py",
  "declared_nodes": [
    {
      "node_id": "brighten",
      "label": "提亮",
      "contract_version": "image/2",
      "supports_proxy": true,
      "parameters": [
        {"name": "stops", "label": "档数", "type": "number", "default": 0.5, "minimum": -3, "maximum": 3, "step": 0.1}
      ]
    }
  ]
}
```

`plugin.py` 里写一个 `process` 函数：

```python
import numpy as np


def process(pixels, params, info):
    return pixels * np.float32(2 ** params["stops"])
```

面板由 OPS 按声明生成，不用写界面。

## 声明

**插件**

| 字段 | 说明 |
| --- | --- |
| `manifest_version` | 固定写 `"2.0"` |
| `runtime` | `"subprocess_python"`，入口是 `.py`；或者 `"subprocess_executable"`，入口是 `.exe` |
| `plugin_id` | 发布者加插件名，例如 `my_name.brighten`。只用小写字母、数字、下划线和点 |
| `version` | 版本。内容改了就换一个版本号：版本号相同、内容不同的包装不上 |
| `name` | 给人看的名称，可以不写 |
| `entrypoint` | 入口文件 |
| `declared_nodes` | 插件里的工具，至少一个 |

**工具**

| 字段 | 说明 |
| --- | --- |
| `node_id` | 工具的标识 |
| `label` | 工具的名称。不写时显示标识 |
| `contract_version` | `"image/2"` 是写函数，`"image/1"` 是自己读写文件 |
| `parameters` | 参数，可以没有 |
| `supports_proxy` | 能不能处理缩小的照片，默认 `false`。写 `true`，预览会快很多 |
| `cache` | `"deterministic"`（默认）：同样的输入得到同样的结果。`"seeded"`：有随机，但由参数里的种子决定。`"never"`：每次都不同，不保留结果 |
| `timeout_sec` | 最多算多少秒，1–300，默认 30 |

**参数**

| 字段 | 说明 |
| --- | --- |
| `name`、`label` | 标识和名称 |
| `type` | `number`、`integer` 是滑块，`boolean` 是开关，`string` 是输入框 |
| `default` | 默认值 |
| `minimum`、`maximum` | 滑块的两端，必须写 |
| `step` | 滑块每格是多少，可以不写。两端和默认值都要是它的整数倍 |
| `choices` | 可选的几个值。写了就变成下拉菜单 |

名称可以写成一句话，也可以按语言写：

```json
"label": {"zh-CN": "档数", "en": "Stops", "fr": "Diaphragmes"}
```

## 处理照片

`process(pixels, params, info)` 的三个参数：

- `pixels`：高 × 宽 × 3 的 `float32` 数组，线性 sRGB。数值可以大于 1。
- `params`：参数的值。
- `info`：`node_id` 是哪个工具；`size` 是这次的宽高；`reference_size` 是照片原来的宽高；`proxy` 表示这次是不是缩小的预览；`alpha` 是透明度，没有时是 `None`。

返回同样大小的数组。

写的时候注意：

- **半径按比例缩放。** 写了 `supports_proxy: true`，预览时收到的是小图。模糊半径这类以像素计的数值，要乘上 `info["size"][0] / info["reference_size"][0]`，预览和导出才一致。
- **模型放在模块开头载入。** 进程会留着重复用，只载入一次。30 秒没有用到时结束。
- **不要往插件自己的文件夹里写东西。** 文件一变，OPS 就认为插件被改过，会停用它，要重新安装。临时文件写到系统的临时目录。
- **出错就抛异常。** 用户会看到插件的名称和异常的最后一行。`print` 的内容用户看不到。
- **第三方库放进 `lib/`。** 能直接用的只有 Python 3.13 标准库（不含 tkinter）和 NumPy。插件文件夹和其中的 `lib/` 都可以导入。

## 拖动滑块时

用户拖别的滑块时，画面不等插件。OPS 记着插件上一次把每个像素改了多少倍，先乘到新画面上，插件在后台接着算。松手后换成真正的结果。

拖插件自己的滑块时，如果插件较慢又写了 `supports_proxy: true`，OPS 会用更小的图来算，松手后再按正常大小算。

## 改变透明度或尺寸

默认要求透明度和尺寸都不变。要改时，在工具里声明 `image`：

- `"image": {"alpha": "transform"}`：返回 `(pixels, alpha)`，`alpha` 是高 × 宽的数组，值在 0–1。
- `"image": {"geometry": "resize"}`，再写 `"output_size": [宽, 高]`：返回这个尺寸的照片。

## 自带程序

需要别的语言或大型依赖时，把程序放进插件，声明 `"runtime": "subprocess_executable"` 和 `"contract_version": "image/1"`。每处理一次照片，OPS 启动它一次。

程序从标准输入读一段 JSON：

```json
{
  "protocol": "image/1",
  "node_id": "brighten",
  "params": {"stops": 0.5},
  "input": {"pixels": "…/input.npy", "alpha": null, "size": [1600, 1067], "reference_size": [6048, 4032], "proxy": true},
  "output": {"pixels": "…/output.npy", "alpha": "…/output-alpha.npy", "size": [1600, 1067]}
}
```

照片是 `float32` 的 NPY 文件。把结果写到 `output.pixels`，再往标准输出写：

```json
{"protocol": "image/1", "status": "ok", "alpha": false}
```

写了透明度文件时，`alpha` 写 `true`。出错时用非 0 的退出码结束，并把原因写到标准错误，用户会看到最后一行。

取消或超时时，OPS 会结束这个程序，连同它自己启动的其他程序。

Python 脚本也可以用 `image/1`，但每次都要重新启动，比写函数慢。

## 版本

- 照片记着自己用的是哪个版本。装了新版，旧照片仍用旧版，画面不变。在这张照片上复位这一步，再用时才换成新版。
- 新旧版本可以同时装着。「更多」菜单里可以换回旧版，或者卸载。
- 照片用到的版本没有装时，OPS 写明缺哪个插件、哪个版本，参数不会丢。装回同一个版本，或者去掉这一步，就能继续编辑。

## 限制

- 一个插件包最多 2 GB、10000 个文件，不能有链接。
- 插件步骤排在裁剪之后、滤镜之前。
- 没有插件市场，也不会自动更新插件。

## 相关文档

- [架构与原生加速](architecture.md)
- [开发与构建](building.md)
- [发展路线图](roadmap.md)
