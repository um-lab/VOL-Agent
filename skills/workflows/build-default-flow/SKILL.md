# BUILD: validate, ground and elaborate

Check the Film and bind supplied images to the corresponding entities and locations. The GPT-grounding mode uses the existing explicit model override; validation and grounding are otherwise identical.

## Flow variants

### default

1. Normalize and mechanically validate the supplied Film object without calling a generation model.
2. Observe supplied reference images, bind them to the Film entities and locations and fill grounded visual descriptions. Only when (“reference_dir” is present and enabled) or (“has_reference_inputs” is present and enabled).
3. Design the film’s photography. Skip when “compile_stop_after” equals "GROUND".

### gpt-grounding

1. Normalize and mechanically validate the supplied Film object without calling a generation model.
2. Observe supplied reference images, bind them to the Film entities and locations and fill grounded visual descriptions. Only when (“reference_dir” is present and enabled) or (“has_reference_inputs” is present and enabled). Set model to "gpt-6.1-sol".
3. Design the film’s photography. Skip when “compile_stop_after” equals "GROUND".

```vol-knowledge
{"resource":"skills/workflows/knowledge-bindings.json"}
```
