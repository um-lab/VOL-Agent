# Identity reference

Prepare an image prompt. Align a supplied design with the description and bind the image as reference. Generate an image or reuse the seeded identity artifact. Bind supplied designs through grounding, leaving the generation step's reference override unset. Keep children in shot text without identity or state images.

## Run-selected knowledge bindings

```vol-knowledge
{"resource":"skills/workflows/knowledge-bindings.json"}
```


```vol-node-outputs
[
  {
    "when": "blender_previs",
    "unless": "assets_only",
    "workflow_stage": "entity-whitebox",
    "outputs": {
      "whitebox_asset": "blend_path",
      "whitebox_manifest": "manifest_path"
    }
  }
]
```
