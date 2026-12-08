# Reference learning output contract

Observe the complete supplied reference. Write the guide, evidence instructions and Critic in English. Preserve a supplied original guide as a prefix; distinguish a supported correction from inherited knowledge.

Selected sequences use 2–18 chronological nodes from one continuous source passage, as required by the existing evidence interface.

## Output

Return one JSON object:

- `reference_analysis`, `reference_screenplay`: observed mechanisms and source events.
- `director_skill`: complete Markdown with YAML `name` equal to `style_name`, a description and `critic_dimensions: [director_style]`. Include the three exact Markdown section headings `## Visual Evidence`, `## Directing Dimensions`, and `## Critic`, and stable rule/evidence IDs. Do not add numbers, suffixes or synonyms to these headings; the interface validates their exact text. Preserve a supplied original guide as a prefix; clarify superseding conditions in the new knowledge.
- `dimension_coverage`: one substantive row per supplied dimension with `dimension`, `finding`, `guide_location`, `limitations`. Explicitly identify unknowns.
- `rules`: `id`, `priority` (`core` or `supporting`), `condition`, `visible_relation`, `stage`, `evidence_ids`, `verify`, `limits`. Each rule connects purpose, choice and observable result.
- `input_coverage`: one row per board with `id`, `observed`, `visible_summary`.
- `selected_style_frames`: `id` (`S1` etc.), `input_board_id`, `cell` (1-based), `frame` (0-based), `reason`, `information`, `usage_instruction`, `stage_uses`, `use_when`, `transfer`, `exclude`, `limits`.
- `selected_sequences`: `id` (`B1` etc.), `interval_s`, chronological `nodes` (`input_board_id`, `cell`, `frame`), `reason`, `information`, `usage_instruction`, `narrative_role`, `stage_uses`, `use_when`, `transfer`, `exclude`, `limits`.

Stage names: `script`, `storyboard`, `scene`, `whitebox`, `first_frame`, `prompt`, `film`. A sequence board is staging/narrative evidence, not a first-frame style image. State what the images cannot establish. Do not infer exact equipment or optical settings without metadata. This task learns transferable directing knowledge, not a new film with a prescribed shot count.

`stage_uses` must be a nonempty JSON object mapping applicable stage names to substantive usage instructions, for example `{"storyboard": "Use the selected passage to plan when the action detail becomes readable.", "film": "Compare the completed passage with the selected source for that reveal."}`. Do not return an array of stage names. Each value must explain how that stage should use this specific evidence. The separate rule field `stage` remains an array of stage names.

For each selected sequence, `interval_s` is `[start_seconds, end_seconds]` in the original source, containing every selected node; it is not a sampling interval or duration. Copy each node's board ID, cell and frame exactly from the supplied roster.
