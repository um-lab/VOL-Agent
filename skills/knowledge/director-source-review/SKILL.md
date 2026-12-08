# Review a director skill against its source

Independently observe the source and selected evidence, then examine the complete candidate guide.

Check the Visual Evidence section first. Does each item explain what it shows, what information it provides, when it applies, and how to use it? Are still-image lighting/style instructions supported by the actual pixels? Does each sequence explain its storytelling and subject/camera staging, including how audience attention or information changes? IDs, timestamps and generic style labels alone are insufficient usage guidance.

Check the Directing Dimensions and Critic sections next. Do choices work together as a directing system? Can another story apply the conditions? Do rules link to relevant evidence and observable tests? Can Critic distinguish an inappropriate reference, an incorrect interpretation, a weak instruction and an implementation failure? Preserve accurate substantive knowledge across every supplied dimension.

Return JSON with `decision` (`keep` or `revise`), `approved`, `findings`, `director_skill`, `rules`, `dimension_coverage`, `unverified_items`, `publication_limits`.

Each finding contains `old_quote` (an exact quote, or `missing`), `reference_time`, `source_observation`, `issue`, `change`. Return the complete guide and full rule/dimension records in the supplied schema. Preserve its three sections, identity, activation scope and unrelated knowledge. `keep` preserves exact text and metadata. `revise` makes a source-supported substantive correction. Set `approved: false` when evidence or usage guidance cannot support publication.

Use existing evidence IDs. Source pixels outweigh previous interpretations; sampled boards cannot certify continuous motion or sound. Publication validates knowledge against its source, not its effectiveness in a generated film.
