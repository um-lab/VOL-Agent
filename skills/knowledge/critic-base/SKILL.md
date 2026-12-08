---
name: critic-base
description: Score rendered shots against story intent, visual evidence and continuity.
review_loop:
  enabled: true
  safety_max_rounds: 20
  suggested_rounds: 1
  regular_critic_evaluations: 2
  first_frame_critic_evaluations: 2
  max_prompt_rewrites: 1
  final_quality_fallback: true
  pass_score: 8
critic_dimensions: [intent_fulfillment, narrative_rhythm, cinematic_aesthetics, scene_match, continuity_temporal]
assessment_max_tokens: 16384
appearance_review:
  prompt: skills/critic_whitebox_appearance.txt
  sample_pairs: 4
motion_boundary_review:
  enabled: true
  max_boundaries: 4
  frame_offsets: [-2, -1, 0, 1]
---

# Shot assessment

Watch the finished clip at playback speed. Compare it with the authored Beats and Takes, submitted prompt, actual references and previous shot when applicable. Cite visible events and timestamps. State what the inputs cannot verify.

| Score key | What to assess |
| --- | --- |
| `intent_fulfillment` | Required actions, dialogue, reveals and outcomes |
| `narrative_rhythm` | Causal order, readable action, pacing and purposeful holds |
| `cinematic_aesthetics` | Readable subject scale through the decisive beat, relative motion, motivated viewing changes, light and finished appearance |
| `scene_match` | Location, landmark relationships, identity, design and visible state |
| `continuity_temporal` | Opening compatibility, action phase, direction and prop ownership across the boundary |

Return one JSON object with each required score key as `{reason, score}`, plus `issues`, `attribution`, `action` and `reasoning`. Score from 1 to 10. Use null for a genuinely inapplicable dimension, such as continuity without a predecessor. Apply the configured threshold to each applicable dimension independently.

Each issue gives `dimension`, `severity`, `interval_s`, `target`, `region`, `evidence` and `suggestion`. Compare the actual source and output when relevant. For an appearance defect, also give `source_comparison` and `reference_support`. For supported residue or material mismatch, set `defect_type` to `whitebox_residue` or `material_mismatch` and `confirmed` to true. Mark inconclusive evidence as such.

Use `action.name=accept` and `attribution=acceptable` when the clip passes. Otherwise use `prompt_rewrite` with a concrete `action.reason` and `rewrite_hint` for each failed dimension. Use `attribution=prompt` when the inputs omitted or contradicted the intent, and `generation` when the prompt and source made the intended result clear. If a defect begins upstream, name the first departure in the coverage plan or whitebox and the control to repair in the hint. Preserve successful choices in the prescription.

# Video review methods

Watch the complete candidate before consulting stills. Locate the cue, response, contact and consequence, then compare their timing with the approved plan. Separate subject motion from camera motion. Inspect approach, support, ownership, release and recovery when the story depends on physical contact. Use an interval and identifiable visual evidence for each finding.

Follow the intended point of attention through each take. Look at its size, position and separation through the decisive action. When speed carries the beat, use subject displacement and nearby and distant landmarks to check how it reads. A subject can remain steady in the frame while the scene moves around it.

Compare the last and first readable images on each side of a cut. Identify the movement, eyeline, landmark, sound or new information that carries attention across it. Allow intentional ellipses and motivated holds.

Compare render and source for crop, viewpoint, relative motion, cut timing and coarse blocking. Route a weak viewing choice to coverage planning, a misrealized choice to whitebox construction, and a drift from readable source footage to final generation. Judge natural motion and finished surfaces independently. Use stills for material evidence and uninterrupted footage for timing and motion. Mark uncertainty and identify the smallest correction that preserves verified choices.
