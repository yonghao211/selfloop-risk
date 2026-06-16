# selfloop

面向现金贷风控 Agent、审核流程和策略配置的自优化框架。

`selfloop` 不直接训练模型，也不替代真实风控决策系统。它做的是一件更窄但很实用的事：
把风控 badcase、错误信号和审核轨迹转成可审查的改进建议，并在沙箱里验证后再允许写回。

典型闭环是：

```text
badcase / trace / 输出结果
  -> 错误归因
  -> 定位 prompt、skill、workflow、tool policy、eval config 等可优化资产
  -> 生成节点级补丁
  -> 沙箱验证
  -> 人工审查、应用、回滚
```

## 适合什么场景

`selfloop` 适合优化“由配置、提示词、审核流程、工具策略驱动”的风控系统，尤其是现金贷场景：

- 现金贷申请准入：检查征信、逾期、多头、收入负债、设备风险等证据是否齐全。
- 反欺诈审核链路：发现黑名单、设备画像、多头借贷等工具调用缺失。
- 风控 Agent 流程：优化 `intake -> risk_analyst -> fraud_checker -> compliance_reviewer` 这类多角色审核链路。
- 风控策略配置：根据 badcase 修正 `rules`、`thresholds`、`decision_policy`、`evidence_sources`、`eval_config`。
- 拒绝原因解释：发现“拒绝/降额/人工复核原因不可解释”的输出缺陷。
- Badcase 复盘：把人工标注、模型输出、审核轨迹沉淀为可复用 lesson。

不适合直接作为：

- 自动特征工程引擎。
- 自动模型训练平台。
- 征信、支付、催收、反欺诈外部服务。
- 生产风控决策系统。
- 无人工审查的自动规则发布系统。

## 它和自动化建模的关系

`selfloop` 可以辅助自动化特征建模和模型构建，但位置应放在“流程自优化层”，不是“训练执行层”。

它可以帮你：

- 根据建模 badcase 发现特征证据缺口，例如缺少多头借贷、近 7 天申请次数、设备风险、收入负债比等检查。
- 优化特征配置、评估配置、规则阈值说明和模型报告模板。
- 根据 AUC、KS、PSI、IV、坏账率、通过率等错误信号，生成“需要补哪些校验/报告/规则”的建议。
- 把建模复盘经验写入 memory，后续遇到类似问题时召回。

它目前不能直接帮你：

- 自动生成 SQL 特征。
- 自动做特征筛选。
- 自动训练 LightGBM/XGBoost/深度模型。
- 自动调参。
- 自动做线上模型监控。

如果要接入自动化建模，建议把你的建模 pipeline 包成一个黑盒命令，由 `runner.command` 调用；再用自定义 evaluator 读取模型指标报告，让 `selfloop` 优化配置和流程，而不是直接接管训练。

## 核心能力

- **低介入接入**：一份 `slo.yaml` 加一条运行命令即可接入宿主项目。
- **黑盒运行**：不导入宿主业务代码，只通过命令运行宿主并读取输出。
- **多资产优化**：支持 prompt、skill、tool policy、workflow、rule config、eval template、memory。
- **风控归因**：把错误归为证据缺口、工具策略缺口、流程缺口、复核缺口、规则配置缺口等。
- **节点级补丁**：补丁插入到相关节点附近，而不是整文件重写。
- **沙箱验证**：候选修改先复制到沙箱项目里验证，通过后才允许写回。
- **审计与回滚**：每次运行写入 `.slo/runs/`，支持查看、diff、应用和回滚。
- **LLM 可选**：默认支持 OpenAI 兼容接口；不可用时走确定性启发式路径。
- **零运行时依赖**：核心包只依赖 Python 标准库。

## 工作原理

```text
风控宿主输出 + badcase 错误信号 + 可选审核 trace
        |
        v
  AdaptiveDataAdapter
        |
        v
  EmbeddedErrorAnalyzer
        |
        v
  ArtifactRuleTree + MarkdownGrepMemoryBackend
        |
        v
  EmbeddedReflector
        |
        v
  Candidate patch
        |
        v
  SafetyController sandbox validation
        |
        v
  Run history + diff + apply + rollback
```

## 安装

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
```

安装后会得到 `slo` 命令行入口。

## 快速上手

仓库内置两个现金贷风控样例：

- `examples/embedded_multi_agent`：多角色现金贷申请审核链路，故意缺少关键证据和合规复核。
- `examples/dialogue_to_config`：把风控需求对话转换成策略评估配置，故意遗漏部分证据和解释字段。

运行第一个样例：

```bash
.venv/bin/slo doctor --strict --config examples/embedded_multi_agent/slo.yaml
.venv/bin/slo auto --config examples/embedded_multi_agent/slo.yaml
.venv/bin/slo history --config examples/embedded_multi_agent/slo.yaml
```

查看某次运行的补丁：

```bash
.venv/bin/slo show-run --config examples/embedded_multi_agent/slo.yaml <run_id>
.venv/bin/slo diff-run --config examples/embedded_multi_agent/slo.yaml <run_id>
```

应用和回滚已审查的补丁：

```bash
.venv/bin/slo apply-run --config examples/embedded_multi_agent/slo.yaml <run_id>
.venv/bin/slo rollback-run --config examples/embedded_multi_agent/slo.yaml <run_id>
```

样例默认使用 `dry_run`，首次运行不会直接写回文件。

## 接入自己的项目

在宿主项目根目录准备 `slo.yaml`：

```yaml
project:
  root: .
  name: cash-loan-risk-project
runner:
  command: "python3 run_agent.py --input {input_file} --output {output_file}"
  timeout: 600
data:
  cases: data/cases.jsonl
  error_signals: data/errors.jsonl
  traces: data/traces.jsonl
artifacts:
  auto_discover: true
safety:
  mode: dry_run
  min_evaluation_score: 0.5
```

如果你已经有模型输出或审核结果，不希望 `selfloop` 运行宿主命令，可以用 outputs-only 模式：

```yaml
project:
  root: .
  name: cash-loan-risk-project
data:
  outputs: data/outputs.jsonl
  error_signals: data/errors.jsonl
artifacts:
  auto_discover: true
safety:
  mode: dry_run
```

outputs-only 模式可以生成候选和 diff，但不能自动写回，因为没有沙箱运行结果可验证。

## 数据文件约定

`cases` 是要复盘的样本，`error_signals` 是错误描述，`traces` 是可选的审核或工具调用轨迹。

示例 error signal：

```json
{"case_id": "case-1", "source": "judge", "message": "fraud_checker skipped blacklist and multi-loan evidence; compliance reviewer failed to block missing reject reasons"}
```

示例 trace：

```json
{"case_id": "case-1", "agent": "fraud_checker", "event_type": "tool_call", "tool": "check_blacklist", "status": "failed", "message": "blacklist evidence missing before approval"}
```

## LLM 配置

框架默认尝试使用 OpenAI 兼容的 chat-completions 和 embeddings 接口。网关地址和 API key 没有内置默认值，需要通过环境变量或 `.env` 提供。

```bash
cp .env.example .env
```

常用变量：

| 变量 | 用途 |
| --- | --- |
| `SLO_LLM_BASE_URL` | chat / embeddings base URL |
| `SLO_LLM_API_KEY` | Bearer token |
| `SLO_LLM_MODEL` | chat 模型，默认 `qwen3.6-plus` |
| `SLO_LLM_EMBEDDING_MODEL` | embedding 模型，默认 `bge-m3` |
| `SLO_LLM_DISABLED` | 设为 `1` 时强制走离线启发式路径 |

`.env` 已被 `.gitignore` 忽略，不应提交到仓库。

## 安全模式

| 模式 | 行为 |
| --- | --- |
| `dry_run` | 生成候选、沙箱验证、保存报告，不写回 |
| `manual_review` | 同 `dry_run`，用于人工或外部发布流程 |
| `auto_with_rollback` | 沙箱验证且评分达标后写回，并生成回滚快照 |

生产或准生产风控场景建议先长期使用 `dry_run` 或 `manual_review`。

## CLI

| 命令 | 说明 |
| --- | --- |
| `slo init` | 生成起步 `slo.yaml` |
| `slo doctor [--strict]` | 校验接入契约 |
| `slo scan` | 打印发现的可优化资产 |
| `slo run` | 运行宿主一次并打印结果 |
| `slo auto` | 执行完整自优化闭环 |
| `slo history` | 列出历史 run |
| `slo show-run <id>` | 查看 run 报告 |
| `slo diff-run <id>` | 查看候选补丁 diff |
| `slo apply-run <id>` | 应用已审查的 run |
| `slo rollback-run <id>` | 回滚某次 run |
| `slo rollback <rollback_id>` | 用快照 id 回滚 |

## Python API

```python
from selfloop import EmbeddedConfig, OptimizerAgent

config = EmbeddedConfig.load("slo.yaml")
report = OptimizerAgent(config).auto()
print(report.status)
```

复杂宿主可以通过 `EmbeddedAdapters` 注入自定义 scanner、runner、evaluator 或 artifact writer。

## 项目结构

```text
.
├── pyproject.toml
├── README.md
├── reference_architecture.md
├── .env.example
├── selfloop/
│   ├── foundation/
│   ├── llm/
│   ├── discovery/
│   ├── reasoning/
│   ├── execution/
│   ├── pipeline/
│   └── cli.py
├── examples/
│   ├── embedded_multi_agent/
│   └── dialogue_to_config/
└── tests/
```

更完整的架构说明见 `reference_architecture.md`。

## 上传 Git 前检查

建议上传前确认：

- 不包含真实客户、真实进件、真实征信、真实规则阈值。
- 不包含 `.env`、API key、内部网关地址。
- 不包含内部 Git 地址或私有仓库链接。
- 示例数据保持合成数据。
- README 明确说明这是辅助优化框架，不是生产风控决策系统。
- CI 至少运行 `python3 -m pytest -q`。

## 测试

```bash
.venv/bin/python -m pytest -q
```

测试默认离线运行，并覆盖两个样板宿主的 `doctor -> auto -> diff-run -> apply-run -> rollback-run` 流程。

## 当前边界

已实现：

- `slo.yaml` 低介入接入。
- 多格式数据接入。
- 风控 badcase 归因。
- 节点级补丁生成。
- 沙箱验证、run history、diff、写回、回滚。
- LLM 路径和离线启发式回退。

未实现：

- 自动 SQL 特征生成。
- 自动特征筛选。
- 自动模型训练和调参。
- 线上模型监控和熔断。
- 真实征信、反欺诈、支付、催收、审批系统接入。
- 完整生产级模型治理和合规审批流程。

## License

MIT。
