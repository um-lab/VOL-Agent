# VOL-Agent Usage Guide

[Back to the project](../README.md)

## Launch

Activate the installed environment from the project root, then run:

```sh
source .venv/bin/activate
python run.py --workflow vol --theme-file story_scripts/my_story.txt
```

For a short story, use `--theme-text "Your story"`. Add `--reference-video-dir references` for reference-video production, including director learning, generation, critic/regen, whole-film comparison, and knowledge maintenance.

The [project skill](../agent-skills/vol-project/skill.md) guides environment and service setup.

## Arguments

Run `python run.py --help` for all arguments. Arguments with values use `--argument VALUE`; flags such as `--blender-previs` take no `true` value.

| Argument | Purpose |
| --- | --- |
| `--workflow vol` | Main workflow; `vol` is the default; see help for alternatives |
| `--theme-file PATH` | UTF-8 script file; mutually exclusive with `--theme-text` |
| `--theme-text "Your story"` | Short story text; quote text containing spaces |
| `--reference-video-dir PATH` | Director-learning references; full production includes post-film knowledge maintenance |
| `--reference-dir PATH` | Initial reference assets; does not replace director-video references |
| `--reference-image PATH` | Single reference image; supported by selected workflows |
| `--llm-model NAME` | Override the corresponding model binding in `config/models.json` |
| `--vlm-model NAME` | Override the corresponding model binding in `config/models.json` |
| `--image-model NAME` | Override the corresponding model binding in `config/models.json` |
| `--video-model NAME` | Override the corresponding model binding in `config/models.json` |
| `--results-root PATH` | Parent directory for independent run folders |
| `--resume PATH` | Existing run directory; use the actual path from the log |
| `--video-resolution 720p` | `480p`, `720p`, or `1080p`; default: `720p` |
| `--target-w 1280` / `--target-h 720` | Assembly dimensions; usually inferred from the video resolution |
| `--target-fps 24` | Assembly frame rate; default: 24 |
| `--skip-pipeline` | Prepare text assets only; still calls text models |
| `--skip-llm` | Require complete existing text assets; not a free preview and may still generate images or videos |
| `--blender-previs` | Enable Blender clay-render previs (the default for new VOL runs) |
| `--no-blender-previs` | Use the direct video branch without whitebox previs; resume keeps its original branch |
| `--previs-initial-first-frame` | Prepare the first frame in advance; requires previs and a supported MiniMax-H3 model |
| `--director @NAME` | Select a published director style accessible to the current skill project; repeatable |
| `--relearn-director-skill` | Explicitly relearn from reference videos |
| `--flow STAGE=SKILL` | Select a registered stage workflow; repeatable |
| `--max-tokens N` | Maximum model output tokens, not a whole-film budget |
| `--target-duration N` | Target duration hint in seconds; selected workflows only, not a hard cutoff |
| `--clip-num N` | Clip count; selected workflows only |
| `--segment-mode` / `--fixed-segments` | Semantic or fixed segmentation in supported workflows; semantic mode is already the default |

## Resume

```sh
python run.py --workflow vol --resume results/vol_YYYYMMDD_HHMMSS
```

Use the actual directory from the startup log. Check the original script, models, and references before resuming. If a submitted video task times out, query its result before resubmitting.

## Outputs

Each run has an independent directory under `results/` by default:

| Path | Contents |
| --- | --- |
| `film/final.mp4` | Typical final-film path; use the actual assembly record |
| `execution_tables/` | Execution plans, step status, and checkpoints |
| `director_learning/` | Reference learning, whole-film feedback, and director-skill maintenance |
| `llm_calls/` | Model call records |
| `token_summary.json` | Token usage, not a monetary bill |

For complete reference tasks, report film completion and director-skill maintenance separately. Preserve the original film and exact knowledge snapshots used. An evidence-backed `keep` is a valid maintenance outcome.

## Model and channel routing

The configured bindings provide defaults. Select a different deployment with `--model-config PATH` and `--llm-channel`, `--vlm-channel`, `--image-channel` or `--video-channel`. Keep credentials in environment variables or the ignored local key file; channel configuration contains credential references. A requested model and channel must jointly support the supplied media.

For fal and OpenRouter model names, supported capabilities, and remaining migration limitations, see the [channel guide](fal-channel.md).

Tool order and attached knowledge belong in `skills/workflows/*/SKILL.md`. Change a stage using `--flow STAGE=SKILL`; stage defaults and conditional direct/whitebox routing are in `skills/workflows/defaults.json`. BUILD continues to validate and elaborate before RUN.

### Workflow planning

Workflow skills describe production goals, ordering, conditions, and quality requirements in natural language. For a new online execution, the planner receives the selected workflow, registered tool and operation descriptions, skill descriptions, and available run context; it generates and validates an execution table before execution. The saved table and skill snapshots are reused on resume. Registered tools are not necessarily healthy or configured in the current environment.

`--skip-llm` cannot generate a new plan from prose. Bundled workflows that support offline planning use the compatibility recipes in `skills/workflows/offline-recipes.json`; changing workflow prose does not automatically update those recipes. Existing saved execution tables continue to resume from their snapshots. Review contracts are stored separately in `skills/workflows/review-contracts.json`.
