# VOL-Agent

### Programming Your Film via Video Orchestration Language Agentic System

A programmable filmmaking framework built on Video Orchestration Language.

- [Introduction](#introduction)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Project Structure](#project-structure)
- [Tools and Skills](#tools-and-skills)

## Introduction

VOL-Agent generates minute-scale, multi-shot films using **Video Orchestration Language (VOL)**. It separates film structure declaration and validation from generation, coordinating production through skills, memory, and critique.

- **Programmable orchestration**: explicitly declare entities, scenes, and shot dependencies, then validate the structure before video generation.
- **Skill-driven execution**: extend tool sequences and production strategies through natural-language workflows and domain knowledge.
- **Structured multimodal memory**: preserve entity identities, scenes, and observed world states for cross-shot continuity.
- **Self-improving director knowledge**: learn from reference videos and accumulate filmmaking knowledge through critic-guided revision and whole-film comparison.

![Figure 1: VOL-Agent framework](docs/assets/vol-agent-overview.svg)

**Figure 1.** CODING declares the film structure; BUILD validates dependencies and elaborates the storyboard; RUN selects workflows, tools, and knowledge skills for generation.

![Figure 2: Structured multimodal memory](docs/assets/vol-agent-memory.svg)

**Figure 2.** Entity, scene, and shot memory support continuity. Optional Blender clay renders provide layout, motion, and camera references.

## Installation

Requires **Python 3.12+**, **FFmpeg** (including `ffprobe`), and access to the selected model services. Clay-render previs additionally requires Blender and a compatible MCP add-on.

```sh
cd /path/to/VOL-Agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Verify that `python3 --version`, `ffmpeg -version`, and `ffprobe -version` run successfully.

## Quick Start

### 1. Prepare Configuration

Configure `FAL_KEY` and `OPENROUTER_API_KEY` for your own accounts as described in the [channel guide](docs/fal-channel.md). The default text and vision routes use OpenRouter; media generation and local file uploads use fal.

### 2. Generate a Film

The following command starts the VOL entry point.

```sh
python run.py --workflow vol \
  --theme-file story_scripts/my_story.txt
```

Save your script as UTF-8 text, or pass a short story directly with `--theme-text "Your story"`.

### 3. Direct with Reference Videos

```sh
python run.py --workflow vol \
  --theme-file story_scripts/my_story.txt \
  --reference-video-dir references
```

Place reference videos in `references/`. The complete workflow includes reference learning, film generation with critic/regen, whole-film comparison, and director-skill maintenance.

### 4. Blender Previs (Optional)

Install and start a compatible MCP add-on in Blender, then run:

```sh
python run.py --workflow vol \
  --theme-file story_scripts/my_story.txt \
  --blender-previs \
  --blender-mcp-host 127.0.0.1 \
  --blender-mcp-port 9876
```

For installation, see the [official Blender MCP Server instructions](https://www.blender.org/lab/mcp-server/).

### 5. Resume

```sh
python run.py --workflow vol --resume results/vol_YYYYMMDD_HHMMSS
```

Use the actual run directory. Outputs are saved under `results/` by default; the final film is typically at `film/final.mp4` within the run directory.

### Common Arguments

| Argument | Purpose |
| --- | --- |
| `--theme-file` / `--theme-text` | Script file or story text; choose one |
| `--reference-video-dir` | Reference videos for director learning |
| `--llm-model` / `--vlm-model` | Text / visual understanding model |
| `--image-model` / `--video-model` | Image / video generation model |
| `--video-resolution` | `480p`, `720p`, or `1080p`; default: `720p` |
| `--results-root` / `--resume` | Output parent directory / existing run directory |
| `--blender-previs` | Enable clay-render previs |
| `--flow STAGE=SKILL` | Override a stage workflow |

For all arguments, run `python run.py --help`.

## Project Structure

```text
VOL-Agent/
├── run.py                    # Entry point
├── requirements.txt          # Python dependencies
├── workflows/vol/            # Workflow planning and execution
├── vol/                      # Shared program, artifact and context contracts
├── tools/                    # Authoring, director, review, memory and media capabilities
├── models/                   # Unified clients and protocol adapters
├── config/models.json        # Channels, model features and default bindings
├── tools/blender_render.py   # Blender execution and rendering
├── tools/blender_remote.py   # Remote connections and file transfer
├── skills/                   # Internal workflow and knowledge skills
├── story_scripts/            # Input scripts
├── docs/                     # Usage guide and paper figures
└── results/                  # Local run outputs
```

## Tools and Skills

Tools perform operations; skills define workflows and domain knowledge. Selected examples are listed below.

### Tools

| Tool | Purpose |
| --- | --- |
| `image-gen` | Generate images from prompts and identity or scene references |
| `video-gen` | Generate a clip with the selected model and save the video and first/last frames |
| `vol` | Author a program, validate it, elaborate photography and assemble prompts |
| `review` | Critic, source-grounded review and whole-film comparison |
| `media` | Extract frames, inspect and assemble completed shots |
| `memory` | Retrieve and record continuity state and verified experience |
| `director` | Learn and maintain directing knowledge using original source evidence |

### Skills

| Skill | Type | Purpose |
| --- | --- | --- |
| `film-production-flow` | Workflow | Organize production from story to finished film |
| `video-r2v-flow` | Workflow | Generate a clip from shot design, reference images, or an opening frame |
| `video-previs-flow` | Workflow | Build and review previs, then generate a shot using the previs video |
| `narrative-planning` | Knowledge | Plan causal events and the order of information reveals |
| `cinematic-shot-breakdown` | Knowledge | Design framing, camera movement, cuts, and shot rhythm |
| `video-generation-prompts-minimax-h3` | Knowledge | Write timed video prompts for MiniMax-H3 |
| `style-craft-skill` | Knowledge | Extract transferable directing methods and refine them through film feedback |
| `critic-base` | Knowledge | Define review criteria for story intent, visual evidence, and continuity |

See the [tool registry](tools/registry.json) and [skill registry](skills/skill_registry.json) for the full catalog.

Model and channel bindings are configured in [config/models.json](config/models.json). Use `--model-config` and the four `--*-channel` options to select deployments without modifying tools. Explicit `--*-model` arguments override configuration defaults. See the [architecture](docs/vol-python-map-and-skill-architecture.md) for phase and skill ownership.
