"""Project resources independent of the caller or provider working directory."""
from pathlib import Path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
TOOLS_ROOT = PROJECT_ROOT / 'tools'
PROMPTS_ROOT = PROJECT_ROOT / 'skills/prompts'
_SOURCE_MODULES = {
    'tool_previs': 'tools.blender.tool',
    'entity_previs': 'tools.blender.assets',
    'style_runtime': 'tools.director.binding',
}
def source_path(name):
    return str(PROJECT_ROOT / (_SOURCE_MODULES[name].replace('.', '/') + '.py'))
