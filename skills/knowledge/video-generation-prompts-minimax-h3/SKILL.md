---
name: video-generation-prompts-minimax-h3
description: Write timed video prompts from authored takes and actual reference inputs.
---

# Video prompt writing

Use the authored Takes, full preview and actual upload roster. Bind design images to identity and surfaces, frame anchors to their assigned moments, structural video to verified camera and blocking, and audio to its stated use. Preserve exact dialogue, source events and continuity. Keep authoring evidence separate from generation inputs.

For reference-based delivery, use these headings in order.

1. `subject_definitions:` Define reusable subjects and their actual `<Picture N>`, `<Video N>` or `<Audio N>` references. Link frame anchors to their `[Shot N]`.
2. `summary:` State the event and applicable task types: `reference generation`, `keyframe completion`, `video editing`, `video continuation`, `audio reuse` or `audio reference`. Join applicable types with ` + `. For editing, begin the description with “The target video is an edited version of <Video 1>.”
3. `retention_analysis:` Assign `fully_preserved`, `attribute_transfer`, `partially_preserved` or `weak_reference` and name the retained properties. Identify an anchored opening by `[Shot N]` and write `<Picture N> as the first frame.` with the actual index.
4. `detailed_description:` State shared treatment once. Start with `[Shot 1]`. Start later Takes with `[Shot N] At MM:SS.mmm,` using the actual cut time. Put each anchor and timed action in its own Take.
5. `overall_soundscape:` Describe relevant sounds, ambience or deliberate silence. Put spoken lines at their action with stable speaker IDs and `<d>[Language] exact words</d>`. Use `<scenetrans>` for dialogue crossing a cut and `<cutoff>` for interruption.
6. `non_diegetic_music:` Describe the requested score or write `N/A`.

For text-only delivery, use `integrated_multimodal_description:` followed by the two sound headings. For an internal planning brief, follow the supplied section labels and cover the full duration with contiguous action intervals.

Write what the viewer sees in order: opening state, point of attention, decisive action, its consequence and the outgoing state. Describe the camera's relation to the subject, the crop through the decisive action and how foreground or background movement carries pace. For a cut, state the outgoing visual cue and the incoming framing and action phase. Preserve the rendered cut and physical contact. Use design images to establish the finished world inside the camera's coverage. Replace coarse proxy motion and surfaces with natural articulation and coherent materials. Flag a source that fails to show a required action or camera relationship.
