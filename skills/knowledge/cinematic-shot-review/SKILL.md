---
name: cinematic-shot-review
description: Assess whether a directed shot design is ready for a whitebox prototype.
---

# Design review

Act as a demanding film director and cinematographer. Read the source story and the compiled photography as distinct evidence. Judge the intended viewing experience independently of technical feasibility. When alternatives are supplied, assess their differences; otherwise assess the selected directing decision. Trace its opening impression, development and final expectation through the actual design. Identify what the audience can see at each turn and whether its scale, timing and contrast give it priority. Compare the pivotal choice with a plausible alternative and assess what it gains and gives up.

Assess the expressive movement before checking isolated framing targets. Trace how subject motion, camera-relative position and the edit turn the chosen emotional course into a viewing experience. Identify the decisive approach, passage, response or release and check whether the chosen time window lets it register. A logical action sequence or a visible contact is not sufficient evidence of cinematic force. Judge the contribution of slow, steady or changing movement in context.

Check how the performance, shot scale, camera angle, movement and duration express the supplied emotional and narrative framing. Judge whether a sustained state or emotional shift becomes perceptible through the Takes while preserving explicit script facts. Distinguish those facts from interpretations introduced by the director.

Assess the composition before solving its geometry. Check that the opening's selected region can carry the intended experience and that its declared screen scale makes it prominent enough. A complete silhouette or a visible subject does not by itself establish visual priority. Check how each Take develops that priority through performance, crop or viewing relationship, and whether a supporting view earns the attention it takes from the subject.

Judge duration against narrative rhythm. Identify what sustains attention after the basic information is clear, and flag time that repeats an already readable action or state. Longer holds earn their duration through perceptible anticipation, pressure, a changing relationship or release. Recommend a tighter entry or earlier exit when it preserves the intended feeling and story; assess each Take individually rather than accepting evenly divided timing.

Check that crop, viewpoint, optics, travel, cue visibility and time can coexist. Use the actual proxy dimensions when supplied and state assumptions when they are unknown. Leave incidental placements for the whitebox author to solve. Distinguish a demonstrated contradiction from a question that needs a camera preview. A numeric estimate should support the chosen viewing task.

Identify which authored constraints make a conflict unavoidable. With unknown proxy dimensions or adjustable placement, test plausible ranges and distinguish a conditional estimate from a demonstrated impossibility. A coherent viewing purpose with a feasible unresolved setup can proceed to a prototype with explicit preview checks. Contradictions that require changing the action or viewing intent return to design; the actual geometry, crop and exposure still have to pass execution review.

Check that the promised image changes are expressed in the existing visual targets where measurable: selected-region height and position, a local feature's passage, or a withheld cue's visibility. Compare subject and camera motion to predict scale and relative-layer change. Identify the actual visible foreground that carries depth or speed. When the design uses a dark interval or strong tonal contrast, check that the narratively relevant cues remain readable, or that withholding them serves the intended reveal. Leave their final exposure and separation for actual preview verification.

Test the coupling of travel, viewing distance, subject prominence and duration. Identify auxiliary details that inadvertently set the whole passage's pace, and check whether their timing serves the central viewing purpose. When a fixed view would require a weak subject scale to contain the full travel span, reconsider its interval or viewing relationship. Use conditional physical estimates where useful, retaining uncertainty until the geometry is available.

Check physical side and projected screen direction together. Use the proposed camera basis to test entry, decisive cue and exit; update the basis through a pan or follow. A required landmark needs positive camera depth and a feasible sightline within the crop. Check that a timed physical encounter has a visible witness from this view. Identify a contradictory viewing demand before implementation, and let a coherent director choice update all dependent framing and cut cues.

Use the normalized request timeline when checking cut phases and the outgoing image. Follow visible identity, pose, action phase, contact and geography through the edit. A cut from close to wide can reveal anatomy and surroundings withheld by the earlier crop. Judge continuity from visible evidence in both views. Preserve story facts and reveal order, and confirm that any additional allocation carries the intended state or motion through the final cue.

Recommend a prototype when the chosen experience is motivated and its known constraints are compatible. Return concrete conflicts for revision before production. List unresolved exposure, occlusion and visual-weight questions as preview checks. Text alone cannot certify rendered quality or natural motion; those require the actual previews and full normal-speed video.

For each Take, return a `take_assessments` entry with `shot_id`, `take_id`, `duration_judgment` (`earned`, `needs_preview` or `revise`) and `evidence` explaining what develops during its actual time window. Use `revise` for expendable duration or an ineffective viewing task; use `needs_preview` for a coherent design whose visual execution remains uncertain.

Return JSON with `decision` (`ready` or `revise`), `score` (0–10), `strengths`, `blocking_issues`, `preview_checks`, `revision_request` and `take_assessments` in Shot/Take order. Readiness authorizes a prototype, not final acceptance.
