# Compact elaborate → execution handoff

For nested Shot→Take→Beat programs, read the admitted elaborate design and compiled
ranges. One Shot is one generation request; one Take is one camera view; Beats are
narrative/action phases. Do not infer cuts from Beat count. `transition_out` owns an
outgoing cut/continuation once. Code supplies Take/Beat durations and ranges.

## Route by actual runtime configuration

- Direct reference generation: `prompt-rewrite` uses the independent Shot prompt LLM
  to join source/design once, bind the real roster and write coherent prose, then
  `video-gen`. A text preview's unbound prompt is not proof of media bindings.
- Blender enabled: use the existing `video-previs-flow`. Its first `prompt-rewrite`
  projects compact design into the eight-block execution brief without another
  coverage invention. Then `previs-plan` translates it into actual cameras, geometry
  and motion; `previs-refine` renders/reviews the real MP4 under configured budgets.
- Only after a reviewed whitebox exists, optional opening-frame production follows
  the explicit flag. `previs-finalize-prompt` uses the matching model skill, actual
  selected source/cuts and real upload roster, then `video-gen-from-previs`.
  The internal execution brief and bare text preview are not the final multimodal prompt.

## Preserve information and identity

Keep Take IDs/order/count, framing, viewpoint, movement, blocking, phase timing,
source dialogue, ownership and reveal order. Optional focus/light/sound omission
means inherit explicit shared context or leave unspecified, not invent new designs.
The Shot asset list is a reference roster; visibility follows current Beat action
and blocking. Missing Take.on_screen never means an empty view. Conversely a subject
visible later is not automatically visible in the opening frame.

Use Take 1's opening state for a still/HD first frame, not a scene-wide cast tableau.
A follow uses the actual selected predecessor tail and does not fabricate an opening.
Keep the declared opening policy and technical lead-in. Use simple local controls
for the authored take's visible contacts and reactions. Preserve reusable rest
geometry and the selected source scope.

## Review and recovery

A plan is not evidence of execution. Compare actual whitebox footage with the admitted
camera/time/space contract; keep deviations and source limitations in review records.
Source photography errors go back to explicit whitebox/upstream repair and review;
do not conceal them by claiming a conflicting final prompt preserves both plans.
Appearance-only defects can be corrected within the actual registered review flow.
Keep the same source, reference list, task IDs and shared retry budgets unless an
explicit authorized revision changes inputs. No automatic extra video or model swap.
Do not count Beat nodes as camera cuts in review. Final acceptance is independent
of whitebox acceptance; finalized memory records actual delivered state.

Legacy prose shots retain their local beat-N photographic interpretation. Do not
apply that convention to nested Beat records or silently migrate frozen old runs.
