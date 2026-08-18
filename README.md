# CodeLoom

终端 AI 编程助手（Textual TUI），支持 Anthropic / OpenAI / OpenAI 兼容协议，具备多 Provider、MCP 集成、子 Agent 协作与权限控制。

## 环境要求

- Python >= 3.11

## 安装

三种方式任选其一：

```bash
# 方式一：uv（推荐，仓库已带 uv.lock）
uv sync
uv run codeloom

# 方式二：pip
pip install -e ".[dev]"

# 方式三：conda
bash setup_conda.sh     # Linux/macOS（Windows 用 setup_conda.bat）
conda activate codeloom
```

## 配置

配置文件为 YAML，按以下顺序加载，后加载的覆盖先加载的（providers 整体替换，mcp_servers 按 name 合并）：

1. `~/.codeloom/config.yaml`（全局）
2. `.codeloom/config.yaml`（项目级）
3. `.codeloom/config.local.yaml`（本地覆盖）

`providers` 为必填项。API Key 可写在配置里，也可留空走环境变量（`ANTHROPIC_API_KEY` / `OPENAI_API_KEY`）。

最小示例：

```yaml
providers:
  - name: claude
    protocol: anthropic
    base_url: https://api.anthropic.com
    model: claude-sonnet-5
    # api_key: sk-...        # 或设置环境变量 ANTHROPIC_API_KEY
    # thinking: true         # 开启思考模式（默认 false）
```

完整示例：

```yaml
providers:
  - name: claude
    protocol: anthropic
    base_url: https://api.anthropic.com
    model: claude-sonnet-5
    thinking: false
    context_window: 200000        # 可选，显式指定窗口大小
    max_output_tokens: 8192       # 可选
  - name: deepseek               # OpenAI 兼容协议示例
    protocol: openai-compat
    base_url: https://api.deepseek.com/v1
    model: deepseek-chat

permission_mode: default          # default | acceptEdits | plan | bypassPermissions | custom | dontAsk

mcp_servers:                      # 可选，stdio 或 url 二选一
  - name: filesystem
    command: npx
    args: ["-y", "@modelcontextprotocol/server-filesystem", "/path"]
    # env:
    #   KEY: ${SOME_ENV_VAR}      # 支持 ${VAR} 引用环境变量
  - name: remote-server
    url: http://localhost:3000/mcp
    headers:
      Authorization: "Bearer xxx"

hooks: []                         # 可选，hook 定义列表

enable_fork: false                # 可选，子 Agent fork 模式
enable_verification_agent: false  # 可选，验证 Agent
teammate_mode: ""                 # 可选，"" | "in-process"
enable_coordinator_mode: false    # 可选，协调者模式

worktree:                         # 可选，以下均为默认值
  symlink_directories: ["node_modules", ".venv", "vendor"]
  stale_cleanup_interval: 3600
  stale_cutoff_hours: 24
```

## 运行

```bash
codeloom                    # 启动交互式 TUI
codeloom -p "帮我修复这个 bug"   # 非交互模式：执行后输出到 stdout
codeloom --mode plan        # 临时覆盖配置中的 permission_mode
```

## 测试

```bash
pytest
```
