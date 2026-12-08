# Design the viewing progression

Choose a mode for the task: design only, design with a readiness review, compare viewing strategies before design and review, or revise autonomously from the configured review. All modes preserve source facts and use the same photography author. Readiness authorizes a prototype; unresolved image questions are checked on the actual preview. Publish an autonomous revision only after its declared gate passes.

## Flow variants

### default

1. Design continuous camera Takes and ordered narrative Beats with timing and performance details. Preserve story facts and admitted source evidence; return the updated Film. Apply the expertise to Design framing, movement, cuts, lighting and timing around the scene’s story beats.

### quality

1. Design continuous camera Takes and ordered narrative Beats with timing and performance details. Preserve story facts and admitted source evidence; return the updated Film. Apply the expertise to Design framing, movement, cuts, lighting and timing around the scene’s story beats.
2. Call the configured text model with caller-supplied instructions and material. Optionally save its result and enforce declared JSON or artifact requirements. Apply the expertise to Review audience experience and feasibility before constructing a whitebox prototype. Set user input to "Review the actual compiled shot design for prototype readiness. Return the required JSON; do not claim to have watched unprovided footage.". Set input text paths to ["program.py", "program.compiled.json"]. Set output path to "director_review.json". Set expected json to {"decision": "ready"}. Set max tokens to 6000.

### director

1. Call the configured text model with caller-supplied instructions and material. Optionally save its result and enforce declared JSON or artifact requirements. Apply the expertise to Design framing, movement, cuts, lighting and timing around the scene’s story beats. Set user input to "Compare exactly two materially different viewing strategies for the authored story, grounded in the supplied brief and evidence. Describe what catches attention first, what visibly develops and what the final image leaves the audience expecting. State the viewing tradeoff of each and choose one. Preserve the existing story facts, action order and reveal timing. Keep this at the level of audience experience and observable cues. Leave Take design and numerical camera settings to Elaborate. Return a single JSON object with decision set to selected, approaches containing two objects with id, experience, progression and tradeoff, selected_id matching one of those ids, and reason. Give each progression the three keys opening, development and ending. Use distinct ids and prose values. Output JSON only.". Set input text paths to ["program.py"]. Set output path to "directing_choices.json". Set expected json to {"decision": "selected"}. Set artifact only to true. Set max tokens to 2500.
2. Design continuous camera Takes and ordered narrative Beats with timing and performance details. Preserve story facts and admitted source evidence; return the updated Film. Apply the expertise to Design framing, movement, cuts, lighting and timing around the scene’s story beats. Set input text paths to ["directing_choices.json"].
3. Call the configured text model with caller-supplied instructions and material. Optionally save its result and enforce declared JSON or artifact requirements. Apply the expertise to Review audience experience and feasibility before constructing a whitebox prototype. Set user input to "Review the actual compiled shot design for prototype readiness. Trace how the compiled images and timing deliver the chosen viewing progression. Separate directing failures from feasibility conflicts and preview questions. Return the required JSON using the supplied text evidence.". Set input text paths to ["program.py", "program.compiled.json", "directing_choices.json"]. Set output path to "director_review.json". Set expected json to {"decision": "ready"}. Set max tokens to 6000.

### autonomous

1. Design continuous camera Takes and ordered narrative Beats with timing and performance details. Preserve story facts and admitted source evidence; return the updated Film. Apply the expertise to Design framing, movement, cuts, lighting and timing around the scene’s story beats.
2. Run independent stage-specific evidence checks on Film artifacts. The workflow selects the stage and supplies its review knowledge. Apply the expertise to Review audience experience and feasibility before constructing a whitebox prototype. Set user input to "Review the actual source and compiled design for prototype readiness. Return the required JSON. Assess directing intent, useful duration, action and cut handoffs, and the feasibility of visible cues. Distinguish known conflicts from questions requiring an actual preview.". Set input text paths to ["program.py", "program.compiled.json"]. Set artifact only to true. Set stage to "design". Set review to true. Set max tokens to 6000. Use the current “review_candidate_dir” context as work dir. Use the current “review_report_path” context as output path.

```vol-knowledge
{"resource":"skills/workflows/knowledge-bindings.json"}
```
