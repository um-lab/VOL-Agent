# Review and repair

Return `{"plan": [], "review_done": false, "chosen_video": null}` with exactly this round's flat tool steps. Steps may specify `skills`, `inputs_override` and `material`. Use registered guidance suitable for each tool and the configured video format.

- **Initial round:** evaluate the rendered shot. Let the executor supply the prompt, references and prior state.
- **Repair round:** rewrite the prompt, generate a replacement using the appropriate source, then evaluate the replacement. Leave rewrite material unset so the executor can inject the original prompt, candidate prompt and complete findings. Save to a new `out_path` and review that same path with `video_override` and `save=false`. Keep the configured route and verified media bindings. Preserve a locked opening by leaving all four first-frame inputs unset. For a new cut without an opening anchor, set `first_frame`, `first_frame_out`, `follow_from_video` and `follow_last_frame` to null in rewriting and generation.
- **Finalization:** set `review_done=true` and record world state for the current shot with finalized scene memory guidance. Suggest the accepted candidate, or the strongest reviewed alternative, via `chosen_video`. Use a run-relative path. Run cross-film experience retrieval or recording only when explicitly enabled. Any recorded fix needs comparable before and after videos.

Follow the supplied stage and total budgets. Successful video assessments count toward the budget. Restore pending jobs before submitting candidates. Keep network, format and image failures out of visual conclusions.

When experience recording is explicitly enabled, provide repair evidence with `problem` (the specific visible failure), `condition` (necessary matching context), the local `before_prompt` and `after_prompt` excerpts, `observed_improvement`, optional `limits`, and `comparison_verified=true`. The excerpts must isolate one edit, with at most 600 characters combined; an empty before means insertion and an empty after means deletion. Set the flag only after actual comparable before/after video review establishes that this edit improved the target defect without unresolved relevant regressions. A higher aggregate score alone is insufficient. Pass `before_video` and `after_video` separately as local provenance only. The text model summarizes problem and conditions; the tool preserves the before -> after excerpts verbatim. Old undirected or unverified notes remain archived and are not recalled.

For experience-backed prompt repair, focus on one priority defect and one minimal wording intervention. Recall at most one applicable lesson. Record only that isolated prompt edit and its supported benefit; skip recording a bundled rewrite whose individual changes cannot be attributed. Do not record code, model-setting, reference-asset or editing changes as prompt lessons.

For recall, provide the problem context with `problem`, `condition` and `current_prompt` (the relevant current wording). The selector chooses at most one matching entry; the tool returns that entry unchanged. In rewriting, use its before -> after direction to make one analogous local change. Adapt case-specific wording only as needed for the current shot; do not blindly paste names or actions, reverse the direction, or strengthen the wording that the successful edit removed. If the current prompt already expresses the after-state, do not repeat that remedy. Reevaluate the same visible objective in the next candidate. If no supported remedy applies, keep the existing repair routing; experience never starts its own retry or upstream repair.

When `first_frame_fallback_eligible` is true, you may prepare a new first frame to begin a repair round. Use the approved still with the same complete whitebox and remap references to the actual upload order. Reuse that still for any remaining repair in the stage. End this branch if the still is rejected or the budget ends. An initial approved opening or inherited follow tail already serves as the opening and stays bound across repairs.


When `takewise_repair_eligible` is true, finalize per-take prompts, generate each take from the whitebox and evaluate the assembled result to repair a confirmed cut or phase failure against an accepted source. Set `execution_strategy=takewise`, check each take against the configured input and duration limits, and review the assembled action and audio seams.

## Host validation policy

This declaration is data read by the review host. It does not permit the host to
insert a repair or choose a candidate. If planning is unavailable, preserve a
review-only assessment; do not generate a hidden replacement.

```vol-review-policy
{
  "closing_tools": ["world-state-record", "experience-record"],
  "planning_failure_steps": [{"tool":"critic","skills":["critic-base"]}]
}
```

`first_frame_fallback_eligible` is an option, not an instruction to force an extra
stage. Select it only from actual source/candidate findings. At the budget boundary
return a closing plan and an explicit chosen_video from recorded ready candidates.
Choose acceptance and the strongest source-grounded result using the complete
reports; the host does not sort candidate scores. The final choice applies before
world-state recording so subsequent shots inherit the chosen film state.

## Run-selected knowledge bindings

```vol-knowledge
{"resource":"skills/workflows/knowledge-bindings.json"}
```
