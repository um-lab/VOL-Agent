---
name: whitebox
description: Build reference-grounded proxy assets, execute shot motion, camera and lighting, and verify the rendered result.
---

# Whitebox Production and Evaluation

Use the section that matches the current task. Entity and scene tasks build reusable assets. Shot tasks read the approved Take design and stage those assets on a shared clock. Review checks the rendered passage. Opening handoff supplies the selected frame for final imagery.

## Assets

### Entities

Read the entity references for silhouette, proportions, facing and major color groups. Treat multiple views as evidence about the same subject. Distinguish visible features from inferred depth and scale. Use the description and known actions to decide which volumes, joints, pivots and contact anchors the asset needs.

Choose proxy geometry for the subject’s silhouette, structure and required motion. For articulated bodies, preserve volume around joints and align segments to their motion axes; use the anatomy appropriate to that subject. Group small visual features into readable masses at the intended scale. Give props and vehicles the silhouette, pivots and support surfaces needed for their actions.

Create mesh data with `Mesh.from_pydata` or suitable Blender primitives and bake scale into the geometry. Use a stable root and real-world scale. Where limbs need articulation, create the major joints with `armature.edit_bones.new` and bind each rigid volume with a matching vertex group and an Armature modifier. Use named EMPTY anchors for meaningful supports and attachments. Choose mesh resolution, controls and anchor placement from the required silhouette and action. Check a representative pose and restore the reference pose before export.

### Scenes

Read the location reference for layout, material and color groups, landmarks and depth. Reconstruct where paths connect, which surfaces support the action, and which foreground, middle and background layers are visible from the planned viewpoints. Treat apparent image size as perspective evidence. Estimate world dimensions from the staging and available scale cues.

Build a connected set from simple meshes. Prioritize traversable paths, reliable contact surfaces, readable openings and landmarks the action crosses or the camera reveals. Name them for runtime lookup. Use matte color groups from the reference and represent visible fixtures that can motivate light. Check that the planned routes and views fit the set. Deliver the reusable environment with its layout intact for shot staging.

## Shot

### Motion

Read the Elaborate direction and emotional progression together with the Take performance, timing, action cues, cut handoff and required contacts. Make their changes readable through weight, pace, posture and the camera relationship, carrying emotional momentum through the cut. Establish one world path for continuous action on the supplied clock. Define motion beats such as preparation, commitment, contact, transfer and recovery where they occur. Derive speed, acceleration and easing from travel distance, event timing and the intended performance. Verify landmark crossings, direction and momentum across cuts before fitting the camera. Establish the motion profile from the directed energy and action cues, including purposeful constant speed or stillness. Keep this profile distinct from camera fitting: do not reduce travel or change event timing merely to satisfy screen bounds. If the intended movement and coverage conflict, report the measured conflict for a coordinated design decision.

Stage actors and props from evaluated asset controls. Use joint poses and reachable contacts to show weight, balance and intent while preserving rest geometry and limb lengths. Move supported parts in their carrier's frame and transfer attachments at the authored action beat. Keep the time-to-state calculation separate from asset lookup. Evaluate and bake transforms with `keyframe_insert` once the route and poses check out.

### Camera

Turn each Take description into an observable screen change. Set viewing side, height and distance for the intended perspective, then use `Camera.lens` and camera aim to fit the named subject region and required context. Preserve the authored point of view and fixed optics. Fit adjustable values to the actual geometry. Project the relevant evaluated meshes with `world_to_camera_view` and check sightlines where foreground objects may hide the cue.

Evaluate camera and subject on the same clock. Translate follow, hold, pass, reveal or push into a relative path with a clear trigger and landing. Derive the camera's speed and easing from when distance, angle or overlap should change. A steady framing can let performance or foreground passage carry the shot. Key position, aim and focus according to their roles. Check entry, decisive moment and exit against the intended crop, scale and screen direction. Match action phase and screen relationships across the cut.

### Light

Use the scene reference and lighting brief to locate plausible sources and choose their direction, color and softness. Use `bpy.data.lights.new` where another source is needed. Fit light type, energy, size and aim to the set and camera. Light the hero first. Give the key face, body region or action surface enough light to read, then use fill or edge light where the silhouette merges with the background. Keep supporting landmarks legible with local light where needed and retain the intended atmosphere.

Preview the opening, decisive action, dimmest interval and both sides of cuts. Check the actual pixels for a readable hero and for unintended black frames. Trace darkness to light placement, occlusion, exposure or render setup. Adjust the responsible source, surface or exposure and verify the affected interval.

## Evaluation

Watch the full passage at original speed. Check whether the intended change reads at the right moment, the motion has weight and continuity, and the camera and lighting direct attention to the hero. Inspect cut neighbors and the dimmest passage. Compare the intended energy with visible travel, landmark crossing time, subject scale change and background movement at original speed. Check relative velocity when the camera follows the subject. A completed path or correct wheel rotation does not establish the intended pace. Use evaluated geometry to diagnose projection and contact errors. Use precise surface witnesses when a cue requires local precision and measure them on the evaluated mesh at the target frame.

Record the time, visible consequence and stage responsible for each issue. Batch measurements for one unresolved question and reuse measurements from the same state. Repair local execution where possible and send infeasible design or missing asset capabilities back to their stage. Recheck the affected motion and neighboring cuts. Preserve the best available candidate with its actual review status.

## Opening handoff

Use the selected source's actual opening frame and retain viewpoint, crop, focus and actor state. Apply approved appearance references in the image stage. A continuous opening uses the selected predecessor's actual finished tail and action phase. Verify the seam and preserve the source and delivery records.


## Bounded scene construction

Treat a timed-out host execution as an operational failure, not a visual defect. A replay rebuilds the entire authored shot inside the native bridge call. Avoid nested per-frame/per-joint iterative solvers that refresh the full dependency graph at every iteration. Prefer analytic fixed-length two-bone solutions or Blender constraints, evaluate only the required action phases, and bake a justified sparse set of keys with interpolation where the actual action permits it. Reuse measured rest transforms and supplied rigs. Verify resulting continuous grip, joint lengths, collisions, action timing and camera readability using actual samples and previews. Never shrink actors, move the contact target, omit a necessary action, lower render/review quality or remove contact checks merely to save compute. If iteration is genuinely necessary, explain its bounded cost and test representative phases before baking the complete timeline. Preserve the original failed scripts and real execution errors; do not report their placeholder quality scores as observations.
