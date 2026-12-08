from models.capabilities import model_features
"""Implementation contract."""
import argparse
import json
import datetime
from pathlib import Path
import token_tracker as ct
import video_api as va
from workflows import list_workflows
from workflows import load_workflow
PROJECT_ROOT = Path(__file__).parent
RESULTS_ROOT_CONFIG = PROJECT_ROOT / '.results-root'
DEFAULT_RESULTS_ROOT = Path(RESULTS_ROOT_CONFIG.read_text().strip()).expanduser() if RESULTS_ROOT_CONFIG.is_file() else PROJECT_ROOT / 'results'
DEFAULT_LLM_MODEL = 'openrouter-gemini-2.5-flash'
DEFAULT_WORKFLOW = 'vol'
GAME_THEME_PROMPT = '\n\n'.strip()

def _resolve_resume_dir(arg: str, results_root: Path) -> Path:
    p = Path(arg).expanduser()
    if '/' in arg or p.is_absolute():
        return p.resolve()
    cand = results_root / arg
    if cand.exists():
        return cand.resolve()
    legacy = PROJECT_ROOT / arg
    if legacy.exists():
        return legacy.resolve()
    return cand.resolve()

def _select_workflow(cli_workflow: str | None, resume: str | None, available: list[str]) -> str:
    if cli_workflow:
        return cli_workflow
    if resume:
        base = Path(resume).expanduser().name
        for name in sorted(available, key=len, reverse=True):
            if base == name or base.startswith(f'{name}_'):
                print(f'[run] workflow inferred from resume dir: {name}')
                return name
    return DEFAULT_WORKFLOW

def _select_previs(requested: bool | None, resume: str | None, results_root: Path) -> bool:
    if resume:
        config_path = _resolve_resume_dir(resume, results_root) / 'previs_config.json'
        saved = json.loads(config_path.read_text()).get('enabled', False) if config_path.is_file() else False
        if requested is not None and requested != saved:
            raise ValueError('Cannot switch whitebox mode when resuming a run; start a new run')
        return saved
    return True if requested is None else requested

def main():
    available = list_workflows()
    workflows_help = ', '.join(available) if available else '<none>'
    ap = argparse.ArgumentParser(description='Workflow 调度薄壳：决定使用哪个 workflow 并把控制权移交。')
    ap.add_argument('--workflow', default=None, help=f"{'使用哪个 workflow（位于 workflows/<name>/）。默认 '}{DEFAULT_WORKFLOW}{'；resume 时若未指定则从目录名推断；可用：'}{workflows_help}")
    ap.add_argument('--llm-model', default=None, help='Override the configured llm model binding.')
    ap.add_argument('--vlm-model', default=None, help='Override the configured vlm model binding.')
    ap.add_argument('--image-model', default=None, help='Override the configured image model binding.')
    ap.add_argument('--video-model', default=None, help='Override the configured video model binding.')
    ap.add_argument('--results-root', default=str(DEFAULT_RESULTS_ROOT), help=f"{'results 父目录，每次跑会在它下面建 <workflow>_<时间戳>/。默认 '}{DEFAULT_RESULTS_ROOT}")
    ap.add_argument('--resume', default=None, help='续跑已有 run 目录（位于 results 下；也接受相对/绝对路径）。已存在的文本 / 图像 / 视频产物会被自动跳过 (resume-safe)')
    ap.add_argument('--skip-pipeline', action='store_true', help='只生成文本资产，不跑图像/视频/ffmpeg')
    ap.add_argument('--skip-llm', action='store_true', help='安全断言开关：要求 run 目录已有完整文本资产，否则报错；不传该参数时若文本已齐也会自动跳过 LLM，所以日常无需用它，通常用于在协作 / CI 环境里防止误触发昂贵的 LLM 调用')
    ap.add_argument('--stop-after', default=None, help='部分 workflow 支持的分阶段停止点（vol: style/coding/elaborate/build/assets/prompt/whitebox/whitebox-draft/first-frame-prompt/first-frame；elaborate 在摄影分镜后、最终 prompt 写作前停止；assets 完成实体及场景参考资产后停止，保留镜头任务待续跑；whitebox 完成全部白模及评审、拼接预演后停止；whitebox-draft 在下一条白模草稿导出后停止，保留未评审状态与待办，评审顺序由所选 workflow 指定；两者须 --blender-previs；style 仅学习导演 skill；prompt 预览首段文字；first-frame-prompt 在白模验收及首帧编辑词完成后、出首帧图与视频前停止，须启用前置首帧；first-frame 在首帧图完成评审后、视频提交前停止）。传给不支持该参数的 workflow 会被忽略并 warn。')
    ap.add_argument('--stop-after-n-tasks', type=int, default=None, help='开发用：RUN 阶段 Orchestrator 拿到 tasks 列表后，只执行前 N 条 task 就停下（用于验证 _plan_run 输出 + 首个 task 产物回记链路是否通畅，避免烧钱跑完整片）。传给不支持该参数的 workflow 会被忽略并 warn。')
    ap.add_argument('--max-tokens', type=int, default=None, help='LLM 最大输出 token 数。不传则使用 workflow 自身的默认值（不同 workflow 输出量差异大：short ~16k，long ~32k）')
    ap.add_argument('--theme-file', default=None, help='从指定 .txt 文件读入 theme prompt（与 --theme-text 二选一，不能同时传）。都不传则用本文件中的 GAME_THEME_PROMPT 常量；常量为空则回退到 workflow 的 DEFAULT_THEME_PROMPT')
    ap.add_argument('--theme-text', default=None, help='直接在命令行传入 theme prompt 文本本身（与 --theme-file 二选一，不能同时传），适合临时跑一个简短剧本/点子，不用单独建文件。示例：--theme-text "一个男人在雨中等一辆永远不会来的公交车"')
    ap.add_argument('--target-w', type=int, default=None, help='ffmpeg concat 阶段的目标宽度。默认跟随 --video-resolution 对应的物理像素（720p→1280, 1080p→1920），避免 720p 视频被无谓 upscale 到 1080p。')
    ap.add_argument('--target-h', type=int, default=None, help='ffmpeg concat 阶段的目标高度。默认跟随 --video-resolution 对应的物理像素（720p→720, 1080p→1080）。')
    ap.add_argument('--target-fps', type=int, default=24)
    ap.add_argument('--video-resolution', default=None, choices=[None, '480p', '720p', '1080p'], help='视频生成阶段的输出分辨率。不传则使用 video_api.VIDEO_RESOLUTION （当前默认 720p；1080p 大约 2.2x 价格）。同时也是图像生成后对每张首帧/末帧 / panel 归一化的目标分辨率。')
    ap.add_argument('--clip-num', type=int, default=None, help='部分 workflow 支持的 clip 段数。不传则用 workflow 自身默认；传给不支持该参数的 workflow 会被忽略并 warn。')
    ap.add_argument('--target-duration', type=int, default=None, help='部分 workflow 支持的目标成片时长提示（秒）。只影响节奏，不会为了凑时长而删场；剧本更长就会更长。5 分钟可传 300 作参考。不传则完全按剧本覆盖。传给不支持该参数的 workflow 会被忽略并 warn。')
    ap.add_argument('--reference-image', default=None, help='部分 workflow 支持的本地参考图路径（如 city-roam 用于 P1 image-to-image 控制城市画风）。传给不支持该参数的 workflow 会被忽略并 warn。')
    ap.add_argument('--reference-dir', default=None, help='部分 workflow 支持的「用户初始参考图」文件夹（如 a2rd）。文件夹内的图片会被纳入参考图体系，作用等效于 AI 生成的参考图并存进 run 目录的 refs/ 下。VOL 的片后导演 skill 修订须另行显式指定 --reference-video-dir；不会合并本目录的视频来触发修订。传给不支持该参数的 workflow 会被忽略并 warn。')
    ap.add_argument('--reference-video-dir', default=None, help='VOL：显式指定导演风格参考视频文件夹（mp4/mov/mkv/webm/avi/m4v）。每次启动生成一部完整片，完成后结合参考片和本次反馈/经验修订导演 skill 并结束。首次学习；下次用户启动时复用同一参考片已修订的 skill。不合并 --reference-dir 中的视频。学出的 style-* 可用 @视频名指定，并作用于扩写、分镜、镜头和 critic。传给不支持该参数的 workflow 会被忽略。')
    ap.add_argument('--relearn-director-skill', action='store_true', help='VOL：显式重新分析参考视频并学习导演 skill；新输出目录配合 --stop-after style 仅学习并停止')
    ap.add_argument('--director', '--style', dest='director_tags', action='append', default=[], metavar='@NAME', help='VOL：使用已学习的导演风格，如 --director @film-look；可重复指定。也可直接在剧本中写 @film-look。')
    ap.add_argument('--flow', action='append', default=[], metavar='STAGE=SKILL', help='VOL: use a registered workflow skill for a stage, e.g. --flow shot=my-shot-flow. Repeat to set multiple stages.')
    branch = ap.add_mutually_exclusive_group()
    branch.add_argument('--blender-previs', dest='blender_previs', action='store_true', default=None, help='VOL：启用白模分支（新任务默认启用）。')
    branch.add_argument('--no-blender-previs', dest='blender_previs', action='store_false', help='VOL：使用无白模的直接视频分支。')
    ap.add_argument('--blender-mcp-host', '--blender-ip', default=None, help='VOL：远端 Blender MCP 的 IP 地址或主机名。只传 IP 时默认端口 19000，自动传输输入及产物；续跑沿用已保存地址。也可设 VOL_BLENDER_MCP_HOST。')
    ap.add_argument('--blender-mcp-port', type=int, default=None, help='VOL：覆盖 Blender MCP 端口（远端默认 19000，本机默认 9876）。')
    ap.add_argument('--previs-initial-first-frame', action='store_true', help='VOL：前置完成首帧，默认关闭。须同时 --blender-previs，且使用 MiniMax-H3 整段参考；从已接受白模真实第 1 帧高清渲染后编辑、审核并上传。续跑沿用已保存设置。')
    ap.add_argument('--segment-mode', action='store_true', help='分段（语义）模式，现已默认开启（如 a2rd）：把 theme 当作一段『用户脚本』交给 R1 语义解析——脚本可混排指令行（如『做成 24 个片段』『每段约 8s』）与正文，R1 自行判断切成几段（N 由 agent 语义决定，不是行数）。该 flag 保留仅为向后兼容，不加也是分段模式；要回到固定段数请用 --fixed-segments。')
    ap.add_argument('--fixed-segments', action='store_true', help='回退到旧的固定段数模式（如 a2rd）：把一句 theme 自动拆成恰好 N_SEGMENTS（默认 8）段，忽略剧本里的 clip 数量指令。与默认的分段（语义）模式互斥。传给不支持该参数的 workflow 会被忽略并 warn。')
    ap.add_argument('--model-config', default=None, help='Model/channel configuration file; defaults to config/models.json.')
    ap.add_argument('--llm-channel', default=None, help='Configured text-model channel.')
    ap.add_argument('--vlm-channel', default=None, help='Configured vision-model channel.')
    ap.add_argument('--image-channel', default=None, help='Configured image-generation channel.')
    ap.add_argument('--video-channel', default=None, help='Configured video-generation channel.')
    args = ap.parse_args()
    from models.routing import use_model_config, configuration
    with use_model_config(args.model_config, channels={
        'text': args.llm_channel, 'vision': args.vlm_channel,
        'image': args.image_channel, 'video': args.video_channel,
    }):
        bindings = configuration()['bindings']
        for argument, kind in [('llm_model', 'text'), ('vlm_model', 'vision'),
                               ('image_model', 'image'), ('video_model', 'video')]:
            if getattr(args, argument) is None:
                setattr(args, argument, bindings[kind]['model'])
        return _execute(args, ap, available)


def _execute(args, ap, available):
    if args.theme_file and args.theme_text:
        raise SystemExit('[run] --theme-file 与 --theme-text 不能同时传，请二选一')
    selected_workflow = _select_workflow(args.workflow, args.resume, available)
    if selected_workflow == 'vol':
        args.blender_previs = _select_previs(args.blender_previs, args.resume, Path(args.results_root).expanduser().resolve())
    if args.previs_initial_first_frame:
        if selected_workflow != 'vol' or not args.blender_previs:
            raise SystemExit('[run] --previs-initial-first-frame 仅支持 VOL，须同时 --blender-previs')
        if not model_features(args.video_model).get('initial_first_frame'):
            raise SystemExit('[run] --previs-initial-first-frame 支持 MiniMax-H3 整段参考')
    workflow = load_workflow(selected_workflow)
    print(f'[run] workflow = {workflow.NAME}  ({workflow.DESCRIPTION})')
    results_root = Path(args.results_root).expanduser().resolve()
    results_root.mkdir(parents=True, exist_ok=True)
    if args.resume:
        run_dir = _resolve_resume_dir(args.resume, results_root)
        run_dir.mkdir(parents=True, exist_ok=True)
        print(f'[run] resume run dir: {run_dir}')
    else:
        ts = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        if selected_workflow == 'vol' and args.theme_file and RESULTS_ROOT_CONFIG.is_file() and (results_root == DEFAULT_RESULTS_ROOT.resolve()):
            script_name = Path(args.theme_file).stem.strip()
            if script_name and script_name not in ('.', '..'):
                results_root = results_root / script_name
        run_dir = results_root / f'{selected_workflow}_{ts}'
        run_dir.mkdir(parents=True, exist_ok=True)
        print(f'[run] new run dir: {run_dir}')
    import os
    os.environ.setdefault('VOL_PAID_JOURNAL_DIR', str(run_dir / 'paid_journal'))
    ct.init_usage_file(str(run_dir / 'token_usage.jsonl'))
    try:
        from models.runtime import set_llm_log_dir as set_llm_log_dir
        import os as _os
        if not _os.environ.get('VOL_LLM_LOG_DIR', '').strip():
            set_llm_log_dir(run_dir)
        print(f"[run] llm debug log -> {run_dir / 'llm_calls'}")
    except Exception as _e:
        print(f'[run] [warn] llm debug log not enabled: {_e}')
    saved_theme_file = run_dir / 'theme.txt'
    if args.theme_file:
        theme_prompt = Path(args.theme_file).read_text(encoding='utf-8').strip()
        if not theme_prompt:
            raise RuntimeError(f'--theme-file is empty: {args.theme_file}')
        print(f'[run] theme loaded from {args.theme_file} ({len(theme_prompt)} chars)')
    elif args.theme_text:
        theme_prompt = args.theme_text.strip()
        if not theme_prompt:
            raise RuntimeError('--theme-text is empty')
        print(f'[run] theme loaded from --theme-text ({len(theme_prompt)} chars)')
    elif args.resume and saved_theme_file.exists() and saved_theme_file.read_text(encoding='utf-8').strip():
        theme_prompt = saved_theme_file.read_text(encoding='utf-8').strip()
        print(f'[run] theme reused from resume dir {saved_theme_file} ({len(theme_prompt)} chars)')
    elif GAME_THEME_PROMPT:
        theme_prompt = GAME_THEME_PROMPT
        print(f'[run] theme from run.py constant ({len(theme_prompt)} chars)')
    else:
        theme_prompt = workflow.DEFAULT_THEME_PROMPT
        print(f'[run] theme from workflow.DEFAULT_THEME_PROMPT ({len(theme_prompt)} chars)')
    effective_video_resolution = args.video_resolution if args.video_resolution is not None else va.VIDEO_RESOLUTION
    auto_w, auto_h = va.resolution_to_wh(effective_video_resolution, ratio='16:9')
    target_w = args.target_w if args.target_w is not None else auto_w
    target_h = args.target_h if args.target_h is not None else auto_h
    print(f'[run] video_resolution={effective_video_resolution}, concat target={target_w}x{target_h} (fps {args.target_fps})')
    workflow_kwargs = dict(theme_prompt=theme_prompt, llm_model=args.llm_model, image_model=args.image_model, video_model=args.video_model, skip_llm=args.skip_llm, skip_pipeline=args.skip_pipeline, target_w=target_w, target_h=target_h, target_fps=args.target_fps)
    if args.max_tokens is not None:
        workflow_kwargs['max_tokens'] = args.max_tokens
    if args.video_resolution is not None:
        workflow_kwargs['video_resolution'] = args.video_resolution
    import inspect
    run_sig_params = set(inspect.signature(workflow.run).parameters.keys())
    if 'vlm_model' in run_sig_params:
        workflow_kwargs['vlm_model'] = args.vlm_model
        print(f'[run] vlm_model={args.vlm_model}')
    if 'blender_previs' in run_sig_params:
        workflow_kwargs['blender_previs'] = args.blender_previs
    for key in ('blender_mcp_host', 'blender_mcp_port'):
        value = getattr(args, key)
        if value is not None:
            if key in run_sig_params:
                workflow_kwargs[key] = value
            else:
                print(f"[run] [warn] workflow '{workflow.NAME}' does not accept {key}; ignored")
    if 'previs_initial_first_frame' in run_sig_params:
        workflow_kwargs['previs_initial_first_frame'] = args.previs_initial_first_frame
    elif args.previs_initial_first_frame:
        raise SystemExit(f"""[run] workflow '{workflow.NAME}{"' 未接入前置完成首帧"}""")
    if args.clip_num is not None:
        if 'clip_num' in run_sig_params:
            workflow_kwargs['clip_num'] = args.clip_num
        else:
            print(f"[run] [warn] workflow '{workflow.NAME}' does not accept clip_num; --clip-num={args.clip_num} ignored")
    if args.target_duration is not None:
        if 'target_duration' in run_sig_params:
            workflow_kwargs['target_duration'] = args.target_duration
        else:
            print(f"[run] [warn] workflow '{workflow.NAME}' does not accept target_duration; --target-duration={args.target_duration} ignored")
    if args.reference_image is not None:
        if 'reference_image_path' in run_sig_params:
            workflow_kwargs['reference_image_path'] = args.reference_image
        else:
            print(f"[run] [warn] workflow '{workflow.NAME}' does not accept reference_image_path; --reference-image ignored")
    if args.reference_dir is not None:
        if 'reference_dir' in run_sig_params:
            workflow_kwargs['reference_dir'] = args.reference_dir
        else:
            print(f"[run] [warn] workflow '{workflow.NAME}' does not accept reference_dir; --reference-dir ignored")
    if args.reference_video_dir is not None:
        if 'reference_video_dir' in run_sig_params:
            workflow_kwargs['reference_video_dir'] = args.reference_video_dir
        else:
            print(f"[run] [warn] workflow '{workflow.NAME}' does not accept reference_video_dir; --reference-video-dir ignored")
    if args.relearn_director_skill:
        if 'relearn_director_skill' not in run_sig_params:
            raise SystemExit('该 workflow 不支持重新学习导演 skill')
        workflow_kwargs['relearn_director_skill'] = True
    if args.director_tags:
        if 'director_tags' in run_sig_params:
            workflow_kwargs['director_tags'] = args.director_tags
        else:
            print(f"[run] [warn] workflow '{workflow.NAME}' does not accept --director; ignored")
    if args.flow:
        if 'workflow_skills' not in run_sig_params:
            ap.error('--flow is supported only by VOL')
        flows = {}
        for value in args.flow:
            stage, _, skill = map(str.strip, value.partition('='))
            if not stage or not skill:
                ap.error('--flow requires STAGE=SKILL')
            flows[stage] = skill
        workflow_kwargs['workflow_skills'] = flows
    if args.segment_mode and args.fixed_segments:
        raise SystemExit('[run] --segment-mode 与 --fixed-segments 互斥，不能同时使用')
    if args.fixed_segments:
        if 'segment_mode' in run_sig_params:
            workflow_kwargs['segment_mode'] = False
        else:
            print(f"[run] [warn] workflow '{workflow.NAME}' does not accept segment_mode; --fixed-segments ignored")
    if args.stop_after is not None:
        if 'stop_after' in run_sig_params:
            workflow_kwargs['stop_after'] = args.stop_after
        else:
            print(f"[run] [warn] workflow '{workflow.NAME}' does not accept stop_after; --stop-after={args.stop_after} ignored")
    if args.stop_after_n_tasks is not None:
        if 'stop_after_n_tasks' in run_sig_params:
            workflow_kwargs['stop_after_n_tasks'] = args.stop_after_n_tasks
        else:
            print(f"[run] [warn] workflow '{workflow.NAME}' does not accept stop_after_n_tasks; --stop-after-n-tasks={args.stop_after_n_tasks} ignored")
    workflow.run(run_dir, **workflow_kwargs)
    try:
        summary_path = ct.write_token_summary_json(run_dir)
        if summary_path:
            print(f'[run] token summary -> {summary_path}')
    except Exception as _e:
        print(f'[run] [warn] token summary not written: {_e}')
    print(f'\n[run] all done -> {run_dir}')
if __name__ == '__main__':
    main()
