# Film program

A Scene contains Shots and groups action within a coherent physical setting and time. Divide Scenes at meaningful changes of location, spatial layout or time, while carrying entity states and story continuity across boundaries. Each Shot covers one generation request and contains ordered Beats. The runtime provides `film`. Declare entities with `film.entity(...)` and bind returned entities to the scenes and shots where they appear. Declare stable ASCII IDs. Keep children and offscreen-only voices in text.

Declare reusable characters and independently manipulated props as entities. Describe fixed architecture, fixtures and ordinary background objects in the scene setting. Divide Beats at changes in action or audience information. Setting facts provide context; their presence alone does not prescribe a separate reveal or its timing. Keep production settings in the tool context and story descriptions grounded in the supplied script.

```python
gardener = film.entity("gardener", "An adult gardener.")
with film.scene("greenhouse", setting="A greenhouse with a potting bench.", entities=[gardener]) as scene:
    with scene.shot(id="repot_seedling", entities=[gardener],
                    emotion="Make a small act of care feel consequential, moving from concern for the seedling to the reassurance of its new place.") as shot:
        shot.add_beat("repot", action="A gardener repots a seedling.",
            audience_information="The seedling has a larger pot.")
```

Use `dialogue` with `speaker` and exact `text`. Use `state_in` and `state_out` for material changes. Carry the same key and value forward while a state persists, and put softer context in `continuity`. Use declarations only. Use Shot.emotion for the passage's emotional and narrative framing in one or two concise sentences. Leave performance, Takes, camera and timing to elaboration. Interpret existing nested Take declarations as a coverage outline.
