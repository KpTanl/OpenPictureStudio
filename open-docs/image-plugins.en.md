# Image Plugins

[简体中文](image-plugins.md) | [English](image-plugins.en.md) | [Français](image-plugins.fr.md)

[Back to Home](../README.en.md) · [Documentation](README.en.md)

This page is for people who want to write a plugin for OPS. A plugin is a folder with a manifest and some code that processes a photo. Once installed, it appears under “Plugins” in the editing toolbar. Undo, saving and export work as they do for built-in tools.

> **Security:** A plugin runs as you. It can read and write your files and use the network. The separate process only keeps a crash away from OPS; it does not stop a malicious plugin. Install only plugins you trust.

## Try One First

The repository contains an [example plugin](../resources/image_plugins/org.openpicturestudio.examples). Turn it into a package:

```powershell
Compress-Archive resources/image_plugins/org.openpicturestudio.examples/* example.zip
Rename-Item example.zip example.opsplugin
```

Then open “Settings” → “Tools” in OPS, click “Install Plugin…” and choose `example.opsplugin`.

An `.opsplugin` file is a ZIP. You can zip the contents of the folder or the folder itself.

## The Smallest Plugin

`plugin.json` says what the plugin is and which parameters it has:

```json
{
  "manifest_version": "2.0",
  "runtime": "subprocess_python",
  "plugin_id": "my_name.brighten",
  "version": "1.0",
  "name": "Brighten",
  "entrypoint": "plugin.py",
  "declared_nodes": [
    {
      "node_id": "brighten",
      "label": "Brighten",
      "contract_version": "image/2",
      "supports_proxy": true,
      "parameters": [
        {"name": "stops", "label": "Stops", "type": "number", "default": 0.5, "minimum": -3, "maximum": 3, "step": 0.1}
      ]
    }
  ]
}
```

`plugin.py` contains a `process` function:

```python
import numpy as np


def process(pixels, params, info):
    return pixels * np.float32(2 ** params["stops"])
```

OPS builds the panel from the manifest. You do not write any interface.

## Manifest

**Plugin**

| Field | Description |
| --- | --- |
| `manifest_version` | Always `"2.0"` |
| `runtime` | `"subprocess_python"` with a `.py` entry point, or `"subprocess_executable"` with an `.exe` |
| `plugin_id` | Publisher and plugin name, such as `my_name.brighten`. Lowercase letters, digits, underscores and dots only |
| `version` | Version. Change it whenever the contents change: a package with the same version and different contents is refused |
| `name` | Name shown to people. Optional |
| `entrypoint` | Entry file |
| `declared_nodes` | The tools in the plugin, at least one |

**Tool**

| Field | Description |
| --- | --- |
| `node_id` | Identifier of the tool |
| `label` | Name of the tool. The identifier is shown when it is missing |
| `contract_version` | `"image/2"` for a function, `"image/1"` to read and write files yourself |
| `parameters` | Parameters. Optional |
| `supports_proxy` | Whether the tool can work on a reduced photo, `false` by default. `true` makes previews much faster |
| `cache` | `"deterministic"` (default): the same input gives the same result. `"seeded"`: random, but decided by a seed parameter. `"never"`: different every time, results are not kept |
| `timeout_sec` | Longest run in seconds, 1–300, 30 by default |

**Parameter**

| Field | Description |
| --- | --- |
| `name`, `label` | Identifier and name |
| `type` | `number` and `integer` are sliders, `boolean` is a switch, `string` is a text field |
| `default` | Default value |
| `minimum`, `maximum` | Both ends of the slider. Required |
| `step` | Size of one slider step. Optional. Both ends and the default must be multiples of it |
| `choices` | The allowed values. Turns the control into a drop-down menu |

A name can be one text, or one text per language:

```json
"label": {"zh-CN": "档数", "en": "Stops", "fr": "Diaphragmes"}
```

## Processing a Photo

The three arguments of `process(pixels, params, info)`:

- `pixels`: a height × width × 3 `float32` array in linear sRGB. Values can be above 1.
- `params`: the parameter values.
- `info`: `node_id` is the tool; `size` is the width and height of this run; `reference_size` is the original width and height of the photo; `proxy` tells whether this is a reduced preview; `alpha` is the transparency, or `None`.

Return an array of the same size.

Keep in mind:

- **Scale radii.** With `supports_proxy: true`, previews receive a smaller photo. Multiply values measured in pixels, such as a blur radius, by `info["size"][0] / info["reference_size"][0]`, so that the preview matches the export.
- **Load models at the top of the module.** The process is kept and reused, so they load once. It ends after 30 seconds without use.
- **Do not write into the plugin’s own folder.** When a file changes, OPS treats the plugin as modified and disables it until it is installed again. Use the system’s temporary folder.
- **Raise an exception on errors.** People see the plugin’s name and the last line of the exception. They do not see what you `print`.
- **Put third-party libraries in `lib/`.** Only the Python 3.13 standard library (without tkinter) and NumPy are provided. Both the plugin folder and its `lib/` can be imported from.

## While a Slider Is Dragged

When someone drags another slider, the picture does not wait for the plugin. OPS remembers how much the plugin last multiplied each pixel, applies that to the new picture, and lets the plugin catch up in the background. The real result replaces it after release.

When someone drags the plugin’s own slider, and the plugin is slow and declares `supports_proxy: true`, OPS runs it on an even smaller photo, then at normal size after release.

## Changing Transparency or Size

By default, transparency and size must stay the same. To change them, declare `image` in the tool:

- `"image": {"alpha": "transform"}`: return `(pixels, alpha)`, where `alpha` is a height × width array with values in 0–1.
- `"image": {"geometry": "resize"}` with `"output_size": [width, height]`: return a photo of that size.

## Bringing Your Own Program

For another language or large dependencies, put a program in the plugin and declare `"runtime": "subprocess_executable"` and `"contract_version": "image/1"`. OPS starts it once per run.

The program reads JSON from standard input:

```json
{
  "protocol": "image/1",
  "node_id": "brighten",
  "params": {"stops": 0.5},
  "input": {"pixels": "…/input.npy", "alpha": null, "size": [1600, 1067], "reference_size": [6048, 4032], "proxy": true},
  "output": {"pixels": "…/output.npy", "alpha": "…/output-alpha.npy", "size": [1600, 1067]}
}
```

The photo is a `float32` NPY file. Write the result to `output.pixels`, then write this to standard output:

```json
{"protocol": "image/1", "status": "ok", "alpha": false}
```

Set `alpha` to `true` if you wrote the transparency file. On errors, exit with a non-zero code and write the reason to standard error; people see its last line.

On cancellation or timeout, OPS ends the program together with any other programs it started.

A Python script can use `image/1` too, but it starts again for every run and is slower than a function.

## Versions

- A photo remembers which version it uses. After an update, older photos keep the old version and look the same. Reset the step on a photo to move it to the new version.
- Old and new versions can be installed together. The “More” menu switches back to an old version or uninstalls one.
- When a photo needs a version that is not installed, OPS names the plugin and the version and keeps the parameters. Install that version again, or remove the step, to keep editing.

## Limits

- A package holds at most 2 GB and 10,000 files, and no links.
- Plugin steps run after cropping and before filters.
- There is no plugin store, and plugins do not update themselves.

## Related Documentation

- [Architecture and Native Acceleration](architecture.en.md)
- [Development and Building](building.en.md)
- [Roadmap](roadmap.en.md)
