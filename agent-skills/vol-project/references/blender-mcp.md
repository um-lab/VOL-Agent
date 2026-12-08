# Blender MCP Setup

Skip this setup when `--blender-previs` is not used. Previs creates a clay-render camera and motion preview in Blender before final video production.

Start with the [official Blender MCP Server instructions](https://www.blender.org/lab/mcp-server/). Installation alone does not establish compatibility with VOL; verify the execution-bridge protocol below.

### Automated Setup

First use the main skill to confirm local or remote deployment, the target assistant, and the installation scope. Then automate the available steps:

1. Read the official page and [Setup](https://projects.blender.org/lab/blender_mcp/wiki/Setup) for current requirements. The official page currently specifies Blender 5.1+; check it again when installing.
2. Inspect existing Blender, `uv`, add-ons, and assistant configuration. Reuse installed components and use the agreed deployment path.
3. For a source installation, run `git clone https://projects.blender.org/lab/blender_mcp.git` in the selected parent directory. If the directory exists, check its source rather than overwriting it. Obtain the add-on from the official installation page. Enable it automatically through available UI or Blender configuration interfaces; otherwise request only the necessary manual activation.
4. Merge the service entry using the target assistant's current configuration format. Use the actual `uv` executable path with arguments `--directory /actual/path/blender_mcp/mcp run blender-mcp`. Back up existing configuration, preserve other entries, and replace example paths with real ones.
5. Start the service and check both assistant-side MCP calls and the VOL bridge below. For an existing remote service, configure the connection without installing another local Blender instance.

Official MCP installation and VOL's underlying TCP connection are separate checks. If protocols differ, preserve completed setup and report the mismatch rather than rewriting transport code or repeatedly reinstalling.

VOL directly connects to the Blender add-on's TCP execution bridge. Adding a generic Blender tool to an assistant's MCP settings does not establish VOL connectivity. Products sharing the name "Blender MCP" may use different protocols.

The project expects NUL-terminated JSON requests containing `type: execute`, `strict_json: true`, and `code`, with NUL-terminated JSON responses. Check `execute_blender_mcp` in `tools/blender_render.py`; do not assume any public add-on is a compatible replacement.

### Host and Port

| Deployment | Project default | Configuration |
| --- | --- | --- |
| Local Blender | `127.0.0.1:9876` | No extra arguments if the add-on uses the same port |
| Remote Blender | Port `19000` when a remote host is specified | `--blender-mcp-host HOST --blender-mcp-port PORT` |

Project defaults do not change the add-on's listening port; both sides must match. Use a hostname or IP without an `http://` prefix. Environment alternatives are `VOL_BLENDER_MCP_HOST` and `VOL_BLENDER_MCP_PORT`.

Run a read-only protocol check:

```sh
python -c 'from tools.blender_render import execute_blender_mcp; print(execute_blender_mcp("import bpy; print(bpy.app.version_string)", host="127.0.0.1", port=9876))'
```

Replace `host` and `port` for your deployment. This does not call film-generation models. A successful response verifies bridge execution, not the entire previs rendering pipeline.

- **Connection refused**: check Blender, the add-on service, and the listening port.
- **Timeout**: check the host address, remote reachability, and firewall settings.
- **HTTP response or JSON protocol error**: verify that the port, proxy route, and add-on protocol are correct.

The remote bridge transfers inputs and outputs without a shared disk. Allow only trusted project executors to access it because it can execute Blender Python.
