# Location reference

Prepare an image prompt using the scene setting and `location_reference_layout`. Use `single_overview` with one three-quarter-view scene image for a whitebox location, and `dual_panel` otherwise: left cinematic view, right high-angle wide oblique layout view of the same place. Generate one image at 2048 × 1152 and save to the declared path. Reuse a ready artifact.

The rewritten prompt flows to image-gen as the previous tool result automatically.
Do not bind image-gen user_input to an invented context expression such as
`steps[0].output`, and do not replace it with the original scene brief. Bind only
real supplied context keys for the configured image model, size and output path.

## Run-selected knowledge bindings

```vol-knowledge
{"resource":"skills/workflows/knowledge-bindings.json"}
```


```vol-node-outputs
[
  {
    "when": "blender_previs",
    "unless": "assets_only",
    "workflow_stage": "scene-whitebox",
    "outputs": {
      "whitebox_asset": "blend_path",
      "whitebox_manifest": "manifest_path"
    }
  }
]
```
