# Execution table compilation contract

Read the selected workflow, actual context facts, tool catalog and knowledge skills.
Return a flat ordered tool table following the workflow. Bind appropriate knowledge
skills, exact context inputs and explicit output paths. Do not create hidden stages,
recursive tasks, new model routes or extra paid operations. Include applicable
review and recovery operations only when selected workflow guidance declares them.
Do not omit director maintenance from a full reference-video run. Retain the used
knowledge snapshot and original film; post-film revisions belong to a private copy.
Return only JSON: {"steps":[{"tool":"registered name","skills":[],
"inputs_override":{},"inputs_from_context":{}}],"reason":"brief reason"}.

The operations catalog describes registered operations of each public tool; choose
the tool and set its operation in inputs_override. The catalog is a registry, not a
live health check. Decide the table from the workflow, task and current facts.
For a shot with blender_previs disabled, use direct video production and do not
schedule whitebox operations. With blender_previs enabled, prepare and review the
whitebox and use the video operation that accepts the complete whitebox; never
submit the direct video-generation operation. Do not create whitebox work for
identity or location image generation: those are common assets for either lane.
Entity and scene whitebox assets are prepared by their own node workflows; shot
nodes must never call entity-previs-build or scene-previs-build directly. Whole-film
sequence review belongs to the render workflow, not an individual shot.
For the top-level production stage, use the resumable authoring capability followed
by the production render capability. Do not expand their internal coding, build,
asset, shot, review or video steps into this table; those capabilities plan their
own work. Configure continuity and load selected style resources only when needed.
Mount knowledge skills on steps, not other workflow skills.
Preserve required safety, ordering and stop boundaries. A step may use when, unless,
defer_if_skipped, material_from_context, publish_context and recovery_workflow.
Conditions can reference actual context keys, including keys listed
in available_context_keys whose values are not serializable. Do not expose private
object values or invent context keys. Prefer conditional steps when a condition may
change during a resumed execution.
Conditions are either a single exact context key, or JSON objects with `eq`
(a two-item array of context key and literal), `all`, `any`, or `not`. For example,
use {"eq":["stop_after","coding"]} or {"any":[{"eq":["stop_after","coding"]},{"eq":["stop_after","build"]}]}; never write an expression string.
Valid stop_after values include coding, elaborate, build, prompt, assets, whitebox,
whitebox-draft, first-frame-prompt and first-frame. Use these exact values; do not
replace prompt with prompts or elaborate with photography.
`skip_pipeline` skips media production only; it must not skip coding, build,
photography, prompt preparation, or task planning in the authoring workflow.
The elaborate stop means finish the build including photography, then stop before
prompt preparation. It must not skip the build step itself.

`inputs_from_context` values are exact keys present in the supplied context facts
or available_context_keys,
not expressions or references into the execution table. Do not invent keys such
as `steps[0].output`, `previous.output` or `result`. By default each tool receives
the previous tool's result as its material. For prompt-rewrite followed by
image-gen, let that implicit material carry the rewritten prompt; omit a
`user_input` context binding or override on image-gen. Use exact existing context
keys only for independent facts such as model, size and output path. Explicit
material or user_input overrides replace the implicit previous result and must
not accidentally discard a rewritten prompt.

A step may declare `publish_context: ["field"]` for named fields in its tool result `context_updates`. Only these fields reach later steps. Keep memory retrieval as an explicit step when the selected workflow requires it, and publish both `world_state_context` and `keyframe_references`.
