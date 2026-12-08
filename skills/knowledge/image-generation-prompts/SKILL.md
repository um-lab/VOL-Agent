---
name: image-generation-prompts
description: Write image prompts for character identity sheets, props, locations and shot openings.
---

# Image prompts

Write a self-contained prompt for the actual asset type and preserve the supplied story, reference bindings and intentional visual style. Keep subject and reference indices consistent with the supplied roster. Apart from the character studio setup specified below, do not impose an independent lighting recipe, color palette, percentage, grade or cinematographer style: use only choices established by the actual story, references or mounted director guidance.

## Character identity and state references

Produce **one three-panel image** of the same character, arranged left to right:

1. **Left — front body:** straight-on front view cropped at the neck, showing the body and wardrobe down to the feet, standing straight in a neutral pose with arms relaxed at the sides. The entire head and face are outside the frame. This is photographic framing, not a depiction of injury.
2. **Middle — back body:** straight-on rear view of the same standing pose, character and outfit, showing the complete back silhouette and relevant costume details.
3. **Right — close-up:** a clearly readable head-and-shoulders portrait showing the character's facial identity and hair.

Use three studio photographs with soft directional cinematic lighting from one side and gentle natural shadow falloff. Frame the subject as a cinematic film character in a film costume and makeup test or film wardrobe test, photographed as an actor in character. Call it a "film character sheet", "film character costume test photographs" or "studio photographs"; do not use "character reference sheet" or "painterly". Describe the panels in flowing prose, not separate uppercase LEFT/MIDDLE/RIGHT blocks. Anchor consistency explicitly with "same real person in all three, consistent across panels" and describe the wardrobe as "consistent in all panels". Describe identity through age, build, ethnicity-as-type, facial features, hair, facial hair and distinctive marks as supplied; describe any real-person reference through features, never by name. Include distinctive props or signature items where relevant. Keep panel layouts clear; do not insert extra views, text labels, captions or decorative elements. For a state reference, retain the same identity and panel order, apply only the specified change consistently to the panels where it is visible, and bind the provided base or prior-state image according to the actual roster.

Example prompt (replace bracketed details with the actual character description):

```text
Three studio photographs of the same [person] arranged side by side, a cinematic film character costume and makeup test, photographed as an actor in character, a film character sheet: front body photo on the left cropped at the neck, full-body back photo in the middle, close-up portrait photo on the right, the same real person in all three, consistent across panels. Soft directional cinematic studio lighting from one side, gentle natural shadow falloff. The [person]: [age, build, ethnicity-as-type, face features, hair, facial hair and distinctive marks as supplied]. [Wardrobe, consistent in all panels: ...]. [Distinctive props or signature items.] On the left the [person] stands straight facing the camera in a neutral pose, arms relaxed at the sides, with the frame cropped at the neck so the entire head and face are outside the image while the outfit and body down to the feet remain visible. In the middle the same standing pose is seen from behind. On the right, a close-up head-and-shoulders portrait, [expression and key face details]. No extra views, text, captions or decorative elements.
```

## Props and objects

Produce **one isolated single-view image** of the complete object, without a scene or background. Choose the view that most clearly shows its silhouette, proportions, construction and identifying functional details. Do not create a multi-view sheet, duplicate the object or add unrelated objects. Preserve only the requested condition and story-specific details.

## Location references

The selected `location_reference_layout` is a call-site fact:

- **`dual_panel` (no whitebox):** produce one side-by-side two-panel image of the same physical place. The **left** panel is a filmable cinematic view into the playing space with readable depth. The **right** panel is a high-angle, wide, oblique-axis overview that reveals the spatial layout and fixed landmarks. Keep the same architecture, object positions and orientation in both panels; no mirrored or invented layout. The left may crop elements but must show a usable scene, not an isolated object. Describe shared spatial facts before the left and right camera views.
- **`single_overview` (whitebox):** produce one **three-quarter-view location image**, showing a recognizable portion of the place and readable depth in a single continuous view. Do not produce split panels or a layout diagram; whitebox provides the staging and actual shot cameras.

A reusable environment reference should show its architecture, landmarks and useful set dressing unobstructed. Include people only when the requested scene reference explicitly requires them.

Example prompt for `dual_panel` only (replace bracketed details with the actual scene description):

```text
BASE
One two-panel location reference image of [location description]. No people unless explicitly requested; no text or captions.

LOCKED SCENE
[Shared architecture, landmarks, object positions and spatial relationships; preserve the same orientation in both views.]

Panel A (LEFT)
Cinematic view into the playing space, with a filmable composition and readable depth.

Panel B (RIGHT)
High-angle, wide, oblique view showing the same location's spatial layout and fixed landmarks.
```

Both panels show the same location. This example does not apply to `single_overview`.

## Shot opening frame

Produce a single image of the opening instant. Match the approved shot's viewpoint, crop, subject scale, landmarks and opening pose; use the provided character, prop and location references for their declared roles. Translate visible proxies into their intended real objects, preserving the approved composition and spatial relationships. Do not reproduce reference-sheet panel layouts, diagnostic guides or markers. Preserve story and director choices without inventing additional constraints.

Return only the requested image prompt, using the call site's output format. Do not add execution commentary.
