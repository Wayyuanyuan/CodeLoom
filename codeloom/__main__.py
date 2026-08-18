from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from codeloom.config import ConfigError, load_config
from codeloom.hooks import HookConfigError, HookEngine, load_hooks
from codeloom.permissions import PermissionMode


def main() -> None:
    # 先确保 .codeloom/ 目录存在，否则下面写 debug.log 会因目录不存在而崩溃
    Path(".codeloom").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(message)s",
        filename=".codeloom/debug.log",
        filemode="w",
    )

    parser = argparse.ArgumentParser(prog="codeloom", description="CodeLoom AI coding assistant")


    #DEFAULT = "default"  ACCEPT_EDITS = "acceptEdits"  PLAN = "plan"  BYPASS = "bypassPermissions"  CUSTOM = "custom" DONT_ASK = "dontAsk"
    parser.add_argument(
        "--mode",
        choices=[m.value for m in PermissionMode],
        default=None,
        help="Permission mode (overrides config.yaml)",
    )
    parser.add_argument(
        "-p",
        metavar="PROMPT",
        default=None,
        help="Run non-interactively: execute the prompt and print the result to stdout",
    )
    args = parser.parse_args()

    try:
        config = load_config()
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    mode_str = args.mode if args.mode else config.permission_mode
    permission_mode = PermissionMode(mode_str)

    try:
        hooks = load_hooks(config.raw_hooks)
    except HookConfigError as e:
        print(f"Hook config error: {e}", file=sys.stderr)
        sys.exit(1)

    hook_engine = HookEngine(hooks) if hooks else None

    if args.p is not None:
        asyncio.run(_run_prompt(config, permission_mode, hook_engine, args.p))
        return

    from codeloom.app import CodeLoomApp
    from codeloom.driver import NoAltScreenDriver

    app = CodeLoomApp(
        providers=config.providers,
        permission_mode=permission_mode,
        mcp_servers=config.mcp_servers,
        hook_engine=hook_engine,
        enable_fork=config.enable_fork,
        enable_verification_agent=config.enable_verification_agent,
        worktree_config=config.worktree,
        teammate_mode=config.teammate_mode,
        enable_coordinator_mode=config.enable_coordinator_mode,
        driver_class=NoAltScreenDriver,
    )
    app.run()


async def _run_prompt(config, permission_mode, hook_engine, prompt: str) -> None:
    from codeloom.agent import Agent
    from codeloom.client import create_client, resolve_context_window
    from codeloom.conversation import ConversationManager
    from codeloom.memory.instructions import load_instructions
    from codeloom.permissions import (
        DangerousCommandDetector,
        PathSandbox,
        PermissionChecker,
        RuleEngine,
    )
    from codeloom.tools import create_default_registry
    from codeloom.agents.loader import AgentLoader
    from codeloom.agents.task_manager import TaskManager
    from codeloom.agents.trace import TraceManager
    from codeloom.tools.agent_tool import AgentTool
    from codeloom.tools.impl.tool_search import ToolSearchTool
    from codeloom.teams.manager import TeamManager
    from codeloom.teams.models import BackendType
    from codeloom.tools.team_create import TeamCreateTool
    from codeloom.tools.team_delete import TeamDeleteTool
    from codeloom.worktree import WorktreeManager
    from codeloom.config import WorktreeConfig

    provider = config.providers[0]
    client = create_client(provider)
    # 第 2 层：尽力从 provider 自动拉取模型的 context window（缓存在 provider 上）。
    # 不会抛异常或阻塞启动；失败则退化到映射表。
    await resolve_context_window(provider)
    work_dir = os.getcwd()
    home = Path.home()

    #五层规则过滤
    checker = PermissionChecker(
        detector=DangerousCommandDetector(),  #危险命令检测
        sandbox=PathSandbox(work_dir),  #沙箱检测
        rule_engine=RuleEngine(   #加载各种规则
            user_rules_path=home / ".codeloom" / "permissions.yaml",
            project_rules_path=Path(work_dir) / ".codeloom" / "permissions.yaml",
            local_rules_path=Path(work_dir) / ".codeloom" / "permissions.local.yaml",
        ),
        mode=permission_mode,
    )
    #读多个等级的系统指令，相当于claude.md
    instructions = load_instructions(work_dir)
    #注册默认的六个工具，包括
    registry = create_default_registry()
    #ToolSearchTool 是一个特殊的工具，可以解锁其他工具
    #这里要传 protocol=provider.protocol    是因为 ToolSearch 返回的工具 schema 是直接作为文本喂给 LLM 看的，不同 LLM 的 schema 格式不同：
    registry.register(ToolSearchTool(registry, protocol=provider.protocol))

    agent = Agent(
        client=client,
        registry=registry,
        protocol=provider.protocol,
        work_dir=work_dir,
        permission_checker=checker,
        context_window=provider.get_context_window(),  #得到上下文窗口大小
        instructions_content=instructions,#系统指令
        hook_engine=hook_engine,
    )
    #看到这里
    #获得worktree的的配置
    wt_cfg = config.worktree or WorktreeConfig()

    wt_manager = WorktreeManager(
        repo_root=work_dir,
        symlink_directories=wt_cfg.symlink_directories,
    )

    trace_manager = TraceManager()
    task_manager = TaskManager()
    agent_loader = AgentLoader(work_dir, enable_verification=config.enable_verification_agent)
    agent_loader.load_all()
    team_manager = TeamManager(worktree_manager=wt_manager, trace_manager=trace_manager)

    agent_tool = AgentTool(
        agent_loader=agent_loader,
        task_manager=task_manager,
        trace_manager=trace_manager,
        parent_agent=agent,
        enable_fork=config.enable_fork,
        provider_config=provider,
        worktree_manager=wt_manager,
        team_manager=team_manager,
    )
    registry.register(agent_tool)
    registry.register(TeamCreateTool(
        team_manager=team_manager,
        parent_agent=agent,
        teammate_mode="in-process",
        is_interactive=False,
        enable_coordinator_mode=config.enable_coordinator_mode,
    ))
    registry.register(TeamDeleteTool(team_manager=team_manager, parent_agent=agent))

    def drain_notifications() -> list[str]:
        notes: list[str] = []
        for t in task_manager.poll_completed():
            notes.append(
                f"<task-notification>\n<task_id>{t.id}</task_id>\n"
                f"<status>{t.status}</status>\n<result>{t.result}</result>\n"
                f"</task-notification>"
            )
        notes.extend(team_manager.drain_lead_mailbox())
        return notes

    agent.notification_fn = drain_notifications

    conv = ConversationManager()
    last_result = await agent.run_to_completion(prompt, conv)
    print(last_result, flush=True)

    # 后台任务轮询：子 agent / team 成员可能还在异步执行，
    # 轮询等待完成通知，注入对话后重入 run_to_completion 消化结果。
    # 这相当于 TUI 模式 finally 块中的 _process_task_notifications 重入逻辑。
    import sys
    for i in range(90):
        running = any(t.status == "running" for t in task_manager._tasks.values())
        notes = drain_notifications()
        if not notes:
            if not running:
                if i == 0:
                    pass  # 没有任何后台任务，静默退出
                else:
                    print(f"[poll {i}] no running tasks, breaking", file=sys.stderr, flush=True)
                break
            if i % 15 == 0:
                running_ids = [t.id for t in task_manager._tasks.values() if t.status == "running"]
                print(f"[poll {i}] waiting for {len(running_ids)} running tasks: {running_ids}", file=sys.stderr, flush=True)
            await asyncio.sleep(2)
            continue
        for note in notes:
            conv.add_system_reminder(note)
        print(f"[poll {i}] injecting {len(notes)} notification(s), re-entering agent loop", file=sys.stderr, flush=True)
        last_result = await agent.run_to_completion(
            "Background task notifications received. Process them and continue.", conv
        )
        print(last_result, flush=True)


if __name__ == "__main__":
    main()

