# Elaborate field contract

After the core filming concept, the final JSON code block contains {"shots": [...]}.
Return exactly the Shot IDs in `active_scene_shot_ids`, in their supplied order. Use the rest of `film_context` and `previous_scene_photography` as context.

Each Shot contains:
- id: supplied Shot ID.
- direction: directing concept, emotional progression and viewing experience.
- look: {light, palette}.
- takes: ordered continuous camera views.

Each Take contains:
- id.
- purpose: what this view contributes.
- camera: {viewpoint, framing, lens_mm, movement, focus}.
- blocking: spatial staging and routes of subjects, objects and environmental elements.
- beats: [{id, duration_s, performance}].

Beat rows reference Program Beat IDs and describe timed action, attention or environmental development in the Take.
Take durations determine cut times. The final Take ends the Shot.
Their sum matches a supported generation duration supplied by the tool; individual Take and Beat durations may be fractional.

## Downstream independent prompt LLM

Its input is a single merged packet: shared setting/identity/actual reference roster,
the original script as context for inherited music/reveal order (not events to render),
then the Elaborate direction and look, followed by each Take's camera, blocking,
performance and timing joined with source Beat action and audience information.
Adjacent-Shot context retains its directed emotional course. No duplicate full program/photo blobs.
It returns a common description and integrated prose for each Take, plus exact take/
beat IDs for mechanical coverage validation. Code renders one coherent video prompt
and supplies exact time ranges/cut labels. Dialogue must survive verbatim. Coverage
metadata verifies structure, not semantic or visual correctness of future video.


## Beat and pacing field contract

The pipeline compiles your JSON against the original Program. Beat rows must use EXACTLY
the Program Beat IDs supplied in `film_context`. Never invent,
rename or translate a Beat ID. A Beat ID may appear at most once within a single Take.
When a Shot has only one Program Beat, give each Take exactly ONE beat row carrying that ID
and put the Take's entire duration in that row's `duration_s`. Do not split one Take into
several rows sharing the same ID — split into more Takes instead.
`pacing_geometry` is required in every Shot and must be preserved on retries; it is not optional.
`scene_unit_length_m` must be taken from the actual scene geometry when known; otherwise state
it explicitly as an assumption rather than inventing a number.

