---
name: vol-project
description: Ask about the user's Blender environment and setup scope, then automate Blender MCP installation, configuration, and connection checks. Provide ready-to-use VOL-Agent launch commands based on the story, reference videos, and model choices. For Codex, Claude Code, and Workbuddy.
---

# VOL-Agent Setup and Launch

This skill has two purposes: automate Blender MCP setup and provide launch commands. First locate the project root containing `run.py`, `requirements.txt`, and `tools/registry.json`. Read `AGENTS.md` and `README.md`, and check current arguments with `python run.py --help`. The skill installation directory is not necessarily the project directory.

## 1. Ask the User, Then Configure Blender MCP

Inspect available environment information first, then ask for the missing details together:

- Will the user use Blender previs? Is Blender local or remote, and what is its installation path or host address?
- Which assistant should connect to it (Codex, Claude Code, or Workbuddy)? Is configuration project-scoped or user-scoped?
- May you install missing MCP components and add-ons, update the relevant configuration, and start the connection? For an existing remote service, ask for its actual port.

Skip this section if the user does not need previs. Do not repeat answered questions or request the same authorization again. Once the scope is confirmed, complete the authorized installation, configuration, and checks instead of only providing a manual tutorial.

Read [Blender MCP Setup](references/blender-mcp.md) as needed:

1. Check version requirements and installation methods against the [official Blender instructions](https://www.blender.org/lab/mcp-server/). Inspect Python, Blender, service dependencies, and existing assistant configuration.
2. Install missing components in the agreed location. Back up existing assistant configuration before editing it; change only the Blender entry and preserve other services. Use the format supported by the installed assistant version and actual absolute paths.
3. Start or connect to the Blender service and perform a read-only version check. Then check the project's actual execution bridge using `execute_blender_mcp`. Verify assistant-side MCP access and VOL bridge connectivity separately.
4. Record the working host and port for the launch command. If the protocol check fails, report it without claiming success or rewriting the project's transport implementation.

If enabling an add-on, restarting, or signing in requires manual user action, request only that necessary step and resume verification afterward. Do not close Blender sessions or other services the user is using. Report configuration locations, changes made, and connection results.

## 2. Provide Launch Commands

Ask for or infer from the current task: the script file or story text, reference videos, whether previs is needed, model choices, and output location. For API access, check whether the `FAL_KEY` environment variable is set; never ask the user to paste secret keys into chat. Consult the project model configuration and [fal channel guide](../../docs/fal-channel.md) for supported models and their limitations.

Replace templates with actual paths and verified connection details. Quote paths correctly and provide copyable commands with brief parameter explanations. Check the actual configured defaults before presenting commands; the complete VOL workflow is still being migrated to fal. Do not claim a fal-only launch works until its bindings and required capabilities have been verified.

```sh
# Generate a film from a script
python run.py --workflow vol \
  --theme-file "story_scripts/my_story.txt"

# Complete reference-video production
python run.py --workflow vol \
  --theme-file "story_scripts/my_story.txt" \
  --reference-video-dir "references"

# Enable Blender previs; use the verified host and port
python run.py --workflow vol \
  --theme-file "story_scripts/my_story.txt" \
  --blender-previs \
  --blender-mcp-host 127.0.0.1 \
  --blender-mcp-port 9876

# Resume an existing run
python run.py --workflow vol --resume "results/vol_YYYYMMDD_HHMMSS"
```

- Choose either `--theme-file` or `--theme-text`. Combine reference-video and previs arguments when both are requested. Add models, resolution, and output location according to the user's choices.
- Specify that commands run from the project root using the environment with dependencies installed. A request for commands alone does not authorize starting production; run them when execution is explicitly requested.
- Complete reference tasks include reference learning, film generation, critic/regen, whole-film comparison, and director-skill improvement. Preserve the original film and exact knowledge snapshots used; publish revisions to the task-private copy. An evidence-backed `keep` is valid.
- If production is executed, report film completion and director-skill maintenance separately. Query existing paid tasks with unknown outcomes before submitting duplicates.
