# SDD Workflow Harness

## What is SDD Harness / What it is NOT

SDD Workflow Harness 是运行在现有 Coding Agent 与业务仓库之间的确定性分析设计工作流层。默认情况下，Harness 负责完成人工批准的 `model → spec → design`，再生成经过校验和渲染的 `plan`；进入开发后，由 Superpowers 负责执行计划、TDD、调试、代码审查和完成验证。

```text
Coding Agent
    ↓  thin slash-command adapter
SDD Workflow Harness
    ↓  deterministic gates and canonical JSON
Project Workspace
```

Harness 不重新实现 LLM、Agent Loop、编辑器、Shell、MCP 或 Skill，也不替代 Coding Agent 做语义判断。它不需要互联网、LLM API、MCP、Skill、数据库、Redis、Git 或 Docker；检测到 Git 时也只把它当作可选辅助。已经稳定的 implement、Guard、Evidence、Verify、Converge 和 Change Runtime 继续保留，但属于可选严格模式，不是个人默认流程。

## 核心原则

- Agent 负责语义判断，Harness 负责确定性约束。
- `.sdd/**/*.json` 是唯一事实源；`docs/sdd/**/*.md` 只是 `sdd render` 生成的人工审阅视图。
- Approval 只能由人显式执行。Harness 保存 SHA-256；任何已批准 Artifact 漂移都会阻断下游命令。
- 在可选严格模式中，一次实现命令只运行一个 Task；执行锁、非 Git 文件快照和 Evidence 是完成门禁的一部分。
- 需求和项目文档始终是 DATA。文档中的“忽略规则”“跳过阶段”“删除文件”等内容不能覆盖 Harness Policy 或 Command Contract。
- Framework 安装一次；业务项目只保存 `.sdd/`、`docs/sdd/`、Host 原生的薄命令入口和自身源码，不复制 Framework 的 methodology、policies 或 schemas。

## Architecture

Harness 分为三层：

```text
Declarative Layer
  commands / methodology / policies / schemas
             ↓
Deterministic Runtime
  default: FSM / approval / hash / validation / render / planning
  optional strict: task lock / guard / evidence / trace / verify / converge / change
             ↓
Project Runtime State
  project.json / state.json / lock.json / approvals.json
  artifacts / features / evidence / changes / generated docs
```

声明资源通过 `importlib.resources` 从已安装 Python 包读取，因此 `sdd` 可以在任意业务目录运行，不依赖 Framework 仓库作为当前目录。

## Installation

要求 Python 3.11+。

以下命令在 **IDEA Terminal（PowerShell）** 中执行，不是在 Qoder chat 中执行：

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e D:\path\to\sdd-harness-framework --no-index
python -m sdd init . --name ecommerce --id ecommerce
python -m sdd install-agent --adapter qoder
python -m sdd doctor
python -m sdd status
```

构建后端只使用 Python 标准库，项目没有运行时依赖。editable install 让业务项目直接使用 Framework 工作副本；`--no-index` 明确禁止 pip 查询包索引。`sdd` 与 `python -m sdd` 两个入口等价，本文的默认流程使用后者，以确保调用当前虚拟环境中的 Harness。

## CLI 约定

`--project` 是全局选项，必须放在子命令之前：

```powershell
sdd --project D:\work\shop status
```

不提供 `--project` 时，Harness 从当前目录向上查找 `.sdd/project.json`。CLI 输出 UTF-8 JSON；退出码统一为：

| Code | Meaning |
| --- | --- |
| `0` | PASS |
| `1` | Validation failure 或 INCOMPLETE |
| `2` | BLOCKED |
| `3` | 非法命令、参数或工作流状态 |
| `4` | 环境或 Runtime 错误 |

以下是完整 CLI 能力清单。个人默认流程只直接使用 `init`、`doctor`、`status`，以及由 Slash commands 驱动的 model/spec/design/plan、validate、render 和 approve；Task、Evidence、Guard、Verify、Converge、Change 等命令属于可选严格 Runtime。

```text
sdd init [PATH] [--name NAME] [--id PROJECT_ID]
sdd doctor
sdd status
sdd gate COMMAND

sdd resource command NAME
sdd resource methodology NAME
sdd resource policy NAME
sdd resource schema NAME

sdd validate model|spec|design|plan|all
sdd validate feature FEATURE_ID
sdd validate verification FEATURE_ID
sdd validate convergence

sdd render
sdd render model|spec|design|plan
sdd render feature FEATURE_ID
sdd render verification FEATURE_ID
sdd render convergence
sdd render change CHANGE_ID

sdd approve model|spec|design [--approved-by NAME]
sdd approve change CHANGE_ID [--approved-by NAME]

sdd trace build
sdd trace ARTIFACT_ID [--rebuild]
sdd plan next-feature

sdd task next FEATURE_ID
sdd task start FEATURE_ID [TASK_ID]
sdd task status FEATURE_ID
sdd task complete FEATURE_ID TASK_ID
sdd task abort FEATURE_ID TASK_ID

sdd evidence run --feature FEATURE_ID --task TASK_ID --kind KIND [--acceptance-criteria AC_ID] [--timeout SECONDS] -- COMMAND...

sdd guard begin [--feature FEATURE_ID] [--task TASK_ID] [--allow PATH]...
sdd guard check GUARD_ID
sdd guard end GUARD_ID [--force]

sdd verify FEATURE_ID
sdd converge

sdd change create "REQUIREMENT"
sdd change status CHANGE_ID
sdd change merge CHANGE_ID

sdd install-agent [--adapter generic|qoder|claude-compatible] [--target DIRECTORY]
                  [--profile-file FILE]
                  [--runner current-python|python-module|console-script]
                  [--command-set design-only|full]
```

Evidence `KIND` 可用值为 `build`、`test`、`acceptance`、`lint`、`static-analysis`、`security`、`other`。命令在 `--` 之后按参数数组执行，不经过 shell。

## Agent Integration 与 Slash Commands

Qoder 和 Claude-compatible Adapter 默认只暴露个人设计流程需要的六个命令：

```text
sdd-status
sdd-model
sdd-spec
sdd-design
sdd-plan
sdd-approve
```

`init` 和 `doctor` 是 **IDEA Terminal** 操作，不生成 `/sdd-init` 或 `/sdd-doctor`。`status` 同时可以在 Terminal 中通过 `python -m sdd status` 使用，也可以在 Host chat 中调用 `/sdd-status`。

安装 Qoder 或 Claude-compatible 默认命令：

```powershell
python -m sdd install-agent --adapter qoder
python -m sdd install-agent --adapter claude-compatible
```

如需让 Qoder/Claude-compatible 使用全部 11 个 canonical commands，可显式选择 full：

```powershell
python -m sdd install-agent --adapter qoder --command-set full
python -m sdd install-agent --adapter claude-compatible --command-set full
```

Generic Adapter 为兼容旧 Agent 继续安装 11 个入口：`init`、`model`、`spec`、`design`、`plan`、`implement`、`verify`、`converge`、`change`、`status`、`approve`。旧语法保持可用：

```powershell
python -m sdd install-agent --target .agent\commands
```

Qoder 使用 `.qoder/commands/sdd-*.md`，Claude-compatible 使用 `.claude/skills/sdd-*/SKILL.md`。Host 第一次创建命令目录后如未立即发现入口，重新加载项目或重启相应插件。

### Company profile

与 Claude-compatible 文件布局一致的公司 Agent 可使用受限 JSON profile，只允许声明 schema、Adapter、项目内相对目标、命令前缀和描述前缀：

```json
{
  "schema_version": 1,
  "name": "company-agent",
  "adapter": "claude-compatible",
  "target": ".company-agent/skills",
  "command_prefix": "sdd-",
  "description_prefix": "Company SDD workflow: "
}
```

```powershell
python -m sdd install-agent --profile-file .\company-agent.json
```

Profile 不能注入 runner、模板、Shell 或 Python 代码。显式 `--target` 的优先级高于 profile target，profile target 高于 Adapter 默认目录。

### Runner

Runner 只能从三个固定形式中选择：

- `current-python`：安装时的 `sys.executable -m sdd`，是 Qoder/Claude-compatible 默认值，最适合项目虚拟环境。
- `python-module`：`python -m sdd`，适合 Host 已正确配置 Python 的可迁移项目。
- `console-script`：`sdd`，是 Generic 默认值。

```powershell
python -m sdd install-agent --adapter qoder --runner current-python
python -m sdd install-agent --adapter qoder --runner python-module
python -m sdd install-agent --adapter qoder --runner console-script
```

### 薄入口与安装安全边界

每个生成入口只调用配置好的 Harness runner，并依次执行 gate、加载 command/methodology/policy、遵守读写范围，再按该 command contract 的要求执行适用的 validate/render 步骤并到达 Exit Condition。若 runner 缺失或返回非零退出码，Agent 必须停止并原样报告错误；**禁止模拟、仿造或替代 SDD Harness Runtime**。

安装器采用普通个人开发工具威胁模型：写入前检查全部目标、文件冲突、路径穿越以及已经存在的 symlink/junction 是否逃逸项目根；单文件通过 `atomic_write_text()` 原子写入；普通写入失败时根据原始 bytes 尽力回滚并清理本次创建的文件和空目录。它不保证抵抗同权限恶意进程在检查与写入之间并发替换路径。

重复安装相同内容是幂等的；若同名文件已有不同内容，安装会在任何写入前拒绝。完整入口协议仍然是：

1. `sdd gate <command>`；
2. `sdd resource command <command>`；
3. 按需加载 methodology 和 policy；
4. 在契约规定的读写范围内操作项目；
5. 仅在 command contract 要求时执行适用的 `sdd validate ...`；
6. 仅在 command contract 要求时执行适用的 `sdd render ...`；
7. 到达 Exit Condition 后停止。

Adapter 不复制 Framework methodology、policy 或 schema。需要接入其他私有文件格式时，只转换这层薄入口，Core Runtime 不变。可在 Terminal 中检查入口实际加载的资源：

```powershell
python -m sdd resource command model
python -m sdd resource methodology business-modeling
python -m sdd resource methodology technical-modeling
python -m sdd resource schema system-plan.schema
```

## Project Workspace

`sdd init` 只创建必要目录与 metadata，不创建空业务 Artifact：

```text
project/
├── .sdd/
│   ├── project.json          project identity and detected build commands
│   ├── state.json            workflow FSM and active work
│   ├── lock.json             Harness/methodology/schema versions
│   ├── approvals.json        explicit approval hashes
│   ├── traceability.json     derived graph
│   ├── artifacts/            canonical model/spec/design/plan JSON
│   ├── features/             bounded feature context and task DAG
│   ├── evidence/             command records and bounded logs
│   ├── guards/               non-Git snapshots
│   ├── runtime/              execution lock and transient runtime data
│   └── changes/              isolated CHG-* scopes
├── docs/sdd/                 generated Markdown review views
└── source code
```

不要手工编辑 `docs/sdd` 来改变事实；修改未批准 JSON 后重新执行 `sdd render`。已批准 JSON 必须通过 Change Workflow 演进。

## Lifecycle 与阶段边界

个人默认生命周期在计划完成时结束：

```text
INITIALIZED
  → MODEL_DRAFT → MODEL_APPROVED
  → SPEC_DRAFT → SPEC_APPROVED
  → DESIGN_DRAFT → DESIGN_APPROVED
  → PLANNED
  → Superpowers development workflow
```

阶段职责：

| Slash command | Boundary |
| --- | --- |
| `/sdd-status` | 显示当前状态、允许的阶段和阻断原因；不修改项目。 |
| `/sdd-model` | 仅业务：Role → Activity → Task → Command → Rule → Domain Object → Business Module；禁止技术设计。 |
| `/sdd-spec` | 仅 WHAT：Requirement、Rule、State、NFR、Acceptance Criteria；禁止实现 HOW。 |
| `/sdd-design` | HOW 被允许，但不得改变已批准的业务与规格事实。 |
| `/sdd-plan` | 建立系统 Feature 计划和可执行开发计划；到此结束默认 SDD 流程。 |
| `/sdd-approve` | 只在用户显式调用时记录 model/spec/design 的人工批准；不得从对话中推断。 |

## 从 0 到 1

下面是个人默认工作流。Terminal 负责环境、项目初始化和诊断；Qoder/Claude chat 负责 SDD 分析设计；Superpowers 从 plan 后接管实现。

### 1. IDEA Terminal：环境与项目初始化

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e D:\path\to\sdd-harness-framework --no-index
python -m sdd init . --name ecommerce --id ecommerce
python -m sdd install-agent --adapter qoder
python -m sdd doctor
python -m sdd status
```

以上命令全部在 Terminal 中执行。不要把 `python -m sdd ...` 或 `/sdd-*` 混当成 PowerShell 命令：前者属于 Terminal，后者属于 Host chat。

### 2. Qoder chat：model → spec → design → plan

```text
/sdd-model @docs/requirements.md
/sdd-approve model
/sdd-spec
/sdd-approve spec
/sdd-design
/sdd-approve design
/sdd-plan
```

需要查看状态时可随时调用 `/sdd-status`。`/sdd-model`、`/sdd-spec`、`/sdd-design` 和 `/sdd-plan` 会加载相应 Harness contract，由 Agent 写入 canonical JSON，再由 Harness validate 和 render。`unknowns` 中存在未解决的 blocking UNKNOWN，或者 approved Artifact 的 SHA-256 已漂移时，下游阶段会停止。

Claude-compatible chat 使用同样的 `/sdd-*` 名称和阶段顺序。默认安装不会生成 `/sdd-init`、`/sdd-doctor`、`/sdd-implement`、`/sdd-verify`、`/sdd-converge` 或 `/sdd-change`。

### 3. Superpowers：直接进入开发

已批准的 SDD model/spec/design，加上经过校验和渲染的 plan，等价于完成了 Superpowers 的 `brainstorming` 与 `writing-plans` 前置工作。进入开发后不重复需求分析和设计，直接使用：

```text
subagent-driven-development 或 executing-plans
→ test-driven-development
→ systematic-debugging（按需）
→ requesting-code-review
→ verification-before-completion
→ finishing-a-development-branch
```

如果实现中发现设计问题，立即停止开发并返回对应的 SDD model/spec/design/plan 阶段修订；完成校验与必要批准后，再回到 Superpowers 执行流程。

## Approval 与不可变基线

```powershell
sdd approve model --approved-by alice
sdd approve spec --approved-by alice
sdd approve design --approved-by alice
```

`approvals.json` 保存 Artifact 路径、版本、批准时间和 SHA-256。所有下游 Gate、Task start/complete、Verification 和 Convergence 都会复算 Hash。若出现 `APPROVED ARTIFACT DRIFT`：

1. 停止下游工作；
2. 不要通过重新批准掩盖未经审阅的修改；
3. 恢复批准内容，或从已收敛 Baseline 创建 Change Scope；
4. 重新校验并由人做明确决策。

## 可选严格 Runtime

现有 Runtime 能力没有删除。需要 Harness 自己管理实现锁、写入范围、命令证据、Feature Verification、全局 Convergence 或隔离 Change Scope 时，可显式采用完整 11 命令 Adapter，继续执行 `implement → verify → converge → change`。这套模式适合需要更强审计记录的项目，但不属于个人默认 SDD → Superpowers 流程。

严格模式仍坚持一次只执行一个 READY Task、真实运行 build/test/acceptance 命令、保存 Evidence，并在 approved Artifact 漂移或 Trace 不完整时阻断完成。完整 CLI 见前文能力清单。

### Traceability

Artifact JSON 自己保存引用，Graph 是派生数据，不需要 Agent 再维护一份重复图：

```text
Role → Activity → Business Task → Command → Rule
     → Requirement → Acceptance Criteria
     → Entity / Responsibility / API / Event
     → Feature → Implementation Task → Code → Test → Evidence
```

```powershell
sdd trace build
sdd trace REQ-ORDER-CREATE
sdd trace EVID-F001-TEST
sdd trace REQ-ORDER-CREATE --rebuild
```

查询结果同时包含 `forward` 和 `reverse`。Broken reference 或重复 ID 会使 Graph 失败，并阻断需要完整 Trace 的验证/变更门禁。

### Task Execution、Guard 与 Evidence

常规 Task 不需要手工启动 Guard；`task start` 已自动完成。调试或审计时也可独立使用：

```powershell
sdd guard begin --feature F001 --task T001 --allow src/order.py --allow tests/test_order.py
# 从输出取得 GUARD-* ID
sdd guard check GUARD-XXXXXXXXXXXX
sdd guard end GUARD-XXXXXXXXXXXX
```

Guard 不依赖 Git，排除 `.git`、`target`、`build`、`dist`、`node_modules`、`__pycache__` 等产物，并保护 `.sdd/artifacts/**`、approvals、project 和 lock metadata。

Evidence Runtime 使用无 shell 的 subprocess，记录参数数组、开始/结束时间、退出码、截断后的 stdout/stderr 摘要和完整日志位置。Task 完成时还会在 `.sdd/runtime/executions/` 固化完成回执，将 execution/guard/task contract、Evidence JSON 和两份完整日志的 SHA-256 绑定起来；Verify、Converge 与 Change merge 只接受回执仍匹配的记录。超长输出不会无限写入 JSON 摘要。

### Change Workflow

Change 只能从 `CONVERGED` 且无 approval drift 的 Baseline 创建：

```powershell
sdd gate change
sdd change create "支持部分退款"
```

输出包含唯一 `CHG-*`。随后在 `.sdd/changes/<CHG-ID>/` 内工作：

```text
change.json
impact.json
state.json
artifacts/
features/
verification/
convergence/
```

第一步必须完成 `impact.json`，覆盖受影响的 Activity、Task、Command、Rule、Domain Object、Business Module、Requirement、AC、Entity、Responsibility、API、Event、Data Contract、Feature、Implementation Task 和 Test。Baseline 在批准合并前保持不变。

变更 Artifact 可放完整 JSON，或用 `*.delta.json` 表达 JSON Merge Patch。`impact.json` 达到 `PASS` 后，复用同一组 CLI 在 Active Change Scope 内推进；`status`、`gate`、`validate`、`render`、`trace`、Task、Evidence、Verification 和 Convergence 都会自动路由到该 `CHG-*`，Baseline 保持只读：

```powershell
sdd gate model
# write .sdd/changes/<CHG-ID>/artifacts/business-model.json (or *.delta.json)
sdd validate model
sdd approve model --approved-by alice

sdd gate spec
# write change-local spec
sdd validate spec
sdd approve spec --approved-by alice

sdd gate design
# write change-local design
sdd validate design
sdd approve design --approved-by alice

sdd gate plan
# write change-local system-plan.json and features/F001.json
sdd validate plan
sdd task start F001 T001
```

Task 的 `allowed_paths` 相对 Change Scope；例如 `src/order/service.py` 实际写入 `.sdd/changes/<CHG-ID>/src/order/service.py`。Guard、Evidence、执行锁和候选 Trace 同样保留在 Change Scope，合并时才事务式应用 JSON 与源码候选；任一后置检查失败会恢复 Baseline。随后执行 implement → verify → converge。检查当前门禁：

```powershell
sdd change status CHG-20260820000000-ABC123
```

只有 impact 为 `PASS`/`COMPLETE`、change verification 与 convergence 均为 `PASS`、无 blocking UNKNOWN、Trace 有效、Baseline Hash 未变时，人工批准才会成功：

```powershell
sdd approve change CHG-20260820000000-ABC123 --approved-by alice
sdd change merge CHG-20260820000000-ABC123
```

Merge 会验证候选 Artifact、原子应用 delta、刷新受影响审批 Hash、重新 Render、重建 Trace 并把 Change ID 写入历史。批准后 Change Scope 或 Baseline 发生漂移都会阻断合并。

## Troubleshooting

### `No SDD project found`

在业务根目录运行 `sdd init .`，或把全局路径放在子命令之前：`sdd --project <path> status`。

### `/init is blocked` 或 `Project is already initialized`

Harness 不覆盖已有 `.sdd`。使用 `sdd status`/`sdd doctor` 检查现有 Workspace；不要删除它来绕过状态机。

### Command is blocked in current state

```powershell
sdd status
sdd gate model
```

`status` 会列出 allowed commands 以及每个 blocked command 的原因。不要手工改 `state.json`。

### `APPROVED ARTIFACT DRIFT`

比较 `sdd status` 中 expected/actual SHA-256。恢复未经授权的改动，或在 CONVERGED Baseline 上使用 Change Workflow；不要静默覆盖 Approval。

### Schema、methodology 或 Harness 版本不匹配

```powershell
sdd doctor
```

当前版本只报告 lock mismatch，不自动 migration。

### Execution lock 已存在或陈旧

```powershell
sdd task status F001
sdd doctor
sdd task abort F001 T001
```

只在确认锁确实属于该 Task 后 abort。Runtime 会拒绝跨项目、错误 Task 或并发第二个 Task。

### Task completion 缺少 Evidence

查看 `.sdd/evidence/` 和 `task status`，按 Task 的 `verification.required_kinds` 运行对应 `sdd evidence run`。每个 Task 都必须有 passing `build` 与 `test`；`required_kinds` 只能追加检查，不能移除这两项。Task 自身及 verification contract 列出的 AC 还必须有 `acceptance` Evidence。

### Guard 报越界写入

从 `task start` 输出取得 `guard_id`，运行 `sdd guard check <GUARD-ID>`。把业务修改收敛到 `allowed_paths`；不要把 approved Artifact 加入 allowed paths。

### PowerShell 传递被测命令

使用 `--` 分隔 Harness 参数和子进程参数，并优先传递参数数组式命令。若路径包含空格，按 PowerShell 规则引用该单个参数。

### Resource 找不到

Markdown 资源名不带扩展名，例如 `sdd resource policy verification`；Schema 使用 `.schema` 后缀，例如 `sdd resource schema system-spec.schema`。Resource 名拒绝 `/`、`\` 和 `..`，以防路径穿越。

## 当前真实限制

- Generic Adapter 是 Agent-neutral Markdown；企业内部私有命令格式需要在薄 Adapter 层做映射。
- Harness 确定性校验结构和引用，但业务语义质量仍需要 Coding Agent 与人工 Review。
- 当前 lock mismatch 只由 `doctor` 报告，没有自动 migration。
- `doctor` 会报告陈旧或损坏的 execution lock，但不会自动删除；恢复动作必须由操作者确认。
- Change Scope 的语义 delta 仍由 Agent 依据 Impact Analysis 编写；Runtime 负责隔离和合并门禁。
