# Recover a failed media generation step

Use actual failure facts and persisted submission records. Never guess that a paid
request failed before submission. Unknown paid outcomes, exhausted budgets and
changed frozen inputs block recovery; preserve the original request and report.

If an existing task can be safely resumed, select the original registered generation
tool with the exact frozen provider, prompt and media. A network failure does not
justify regenerating a prompt, dropping reference images or switching providers.
Select a different provider or rewrite only when the run explicitly authorizes it
and the evidence proves the previous task is terminal. A new provider is a separate
step with explicit inputs and its own request record. Keep the original evidence.

Return an empty steps list when no authorized recovery is available. Do not add
whitebox or image-editing stages without their explicit
workflow selection, capability checks and remaining budget.

## Run-selected knowledge bindings

```vol-knowledge
{"resource":"skills/workflows/knowledge-bindings.json"}
```
