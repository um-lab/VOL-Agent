# Location comparison

Prepare one image-generation prompt. Generate two 2048 × 1152 images with the same prompt and reference bindings. Save them to separate paths and record both candidates. Examine them visually and choose the stronger image by layout, scene fidelity, light, color and material clarity. Register the winner with `key=final` and `kind=location_reference_image`.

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
