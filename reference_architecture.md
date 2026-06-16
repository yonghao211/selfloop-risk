# selfloop 现金贷风控参考架构

`selfloop` 是一个可嵌入的现金贷风控自优化框架：它接到一个已有的风控审核或策略配置宿主
项目上，自动发现可修改资产，把宿主当黑盒运行，基于风控 badcase、错误信号和审核轨迹做
归因，用真实 LLM 生成节点级修改，在沙箱里验证后写回，并保留快照用于回滚。整个闭环由
`slo` CLI 驱动，每次运行都可审计。

它**不是**推理框架，也不替代宿主的业务逻辑——只负责
`现金贷 badcase → 归因 → 反思 → 编辑 → 验证 → 发布 → 记忆` 这一条优化链路。真实授信、
征信接入、反欺诈模型、人工审批和合规系统仍由宿主负责。

---

## 1. 设计原则

- **低介入**：宿主只需提供一份 `slo.yaml` 和一条运行命令（或一份已有输出），简单路径下零代码改动。
- **黑盒**：框架不导入宿主业务代码，只通过命令模板运行它、读取输出。
- **taxonomy-first**：先把风控错误归类成证据缺失、复核缺口、工具策略缺口、流程缺口、规则配置缺口等失败模式，再决定改哪类资产，而不是逐条样本打补丁。
- **先梯度、后编辑**：先产出"该往哪个方向改"的文本梯度，再生成可执行的节点级修改。
- **可降级**：每个 LLM 接入点都有确定性的启发式回退，网关挂掉闭环也不中断。
- **先验证、再写回**：任何修改先在沙箱里跑通宿主命令、过质量门槛，才写回真实项目，并留快照。
- **零运行时依赖**：纯 Python 标准库。

## 2. 包结构

```text
selfloop/
├── foundation/   数据模型、配置、扩展点 adapters
├── llm/          LLM provider（best-effort，可降级）
├── discovery/    资产扫描、节点寻址、数据接入
├── reasoning/    归因、反思、评估、记忆
├── execution/    黑盒运行、补丁应用、沙箱与回滚
├── pipeline/     OptimizerAgent、运行历史、插件加载
└── cli.py        slo 命令入口
```

每层都通过自己的 `__init__.py` 导出公共名。顶层 `selfloop` 再把最常用的入口汇总
（`EmbeddedConfig`、`OptimizerAgent`、`SafetyController` 等），所以
`from selfloop import OptimizerAgent` 和 `from selfloop.pipeline import OptimizerAgent`
都可用。

## 3. 模块清单

| 组件 | 文件 | 职责 |
| --- | --- | --- |
| `EmbeddedConfig` | `foundation/config.py` | 解析 `slo.yaml` / JSON 配置 |
| 数据模型 | `foundation/models.py` | Artifact / Candidate / TextGradient / ArtifactDelta / OptimizationReport 等 |
| `EmbeddedAdapters` | `foundation/adapters.py` | 可选扩展点：scanner / runner / evaluator / writer 的 Protocol |
| `LLMProvider` | `llm/provider.py` | OpenAI 兼容 chat / embedding，默认开启、失败返回 None |
| `ProjectScanner` | `discovery/scanner.py` | 自动发现可修改资产 |
| `ArtifactRuleTree` | `discovery/artifact_tree.py` | 把资产切成可寻址节点 |
| `AdaptiveDataAdapter` | `discovery/data.py` | 多格式数据接入（cases / errors / traces / outputs） |
| `EmbeddedErrorAnalyzer` | `reasoning/analysis.py` | taxonomy-first 风控错误归因（LLM + 正则回退） |
| `EmbeddedReflector` | `reasoning/reflection.py` | Critic → Editor → Verifier（LLM + 模板回退） |
| `HeuristicEvaluator` / `LLMJudgeEvaluator` | `reasoning/evaluator.py` | 风控输出质量评估 |
| `MarkdownGrepMemoryBackend` | `reasoning/memory.py` | 记忆存取 + embedding 语义检索 |
| `BlackBoxRunner` | `execution/runner.py` | 用命令模板运行宿主（带超时、清理临时文件） |
| `PatchApplier` | `execution/applier.py` | 节点级补丁插入 |
| `SafetyController` | `execution/safety.py` | 沙箱验证、写回、快照、回滚 |
| `OptimizerAgent` | `pipeline/optimizer.py` | 闭环总控 |
| `RunHistoryStore` | `pipeline/run_history.py` | 持久化 run 报告到 `.slo/runs/` |
| `load_embedded_adapters` | `pipeline/plugin_loader.py` | 加载宿主声明的 adapter 插件 |
| CLI | `cli.py` | `slo` 命令入口 |

## 4. 核心闭环：`OptimizerAgent.auto()`

`auto()` 按以下顺序执行，每个失败点都返回带 `status` 的结构化报告而非抛异常。

### 4.1 前置校验

1. `safety.mode` 不在 `{auto_with_rollback, dry_run, manual_review}` → `configuration_failed`。
2. outputs-only 模式（配了 `data.outputs` 但没有 runner）且 mode 是 `auto_with_rollback`
   → `configuration_failed`：这种模式无法沙箱验证，禁止自动写回。

### 4.2 运行宿主 / 读取输出

- outputs-only：直接读取 `data.outputs` 作为 `RunnerResult`。
- 否则：`BlackBoxRunner.run()` 用命令模板运行宿主，读取产出的 JSONL。
- 若 `returncode != 0` → `validation_failed`（宿主在优化前就跑挂了）。

### 4.3 归因

1. `AdaptiveDataAdapter` 读取风控 `error_signals` 与可选审核 `traces`。
2. `EmbeddedErrorAnalyzer.from_signals()` 把信号融合 trace 转成 `EmbeddedBadcase`。
3. `evaluation_before = evaluator.evaluate(outputs, badcases)`（优化前基线分）。
4. `EmbeddedErrorAnalyzer.analyze()` 聚合成 `ArtifactErrorPattern`（失败模式）。

### 4.4 反思生成候选

1. `ArtifactRuleTree.from_registry()` 把资产切成节点。
2. `MarkdownGrepMemoryBackend.search_context()` 检索历史经验，拼出 `memory_prompt`。
3. `EmbeddedReflector.reflect()` 跑 Critic → Editor → Verifier，得到 verified deltas。
4. `_candidates_from_deltas()` 把 delta 转成候选补丁；若为空，回退到
   `generate_candidates()`（基于关键词 / LLM 诊断资产类型）。
5. 仍无候选 → `no_candidates`。

### 4.5 验证与发布门禁

```text
candidates
  → outputs-only?            → status="validated"（仅审查，不写回）
  → SafetyController.validate(candidates)   沙箱跑宿主命令
       └ 不通过               → status="validation_failed"
  → evaluation_after = evaluator.evaluate(沙箱输出, badcases)
       └ 分数 < min_evaluation_score → status="evaluation_failed"
  → mode ∈ {dry_run, manual_review} → status="validated"（不写回）
  → mode == auto_with_rollback:
       SafetyController.apply(candidates)   快照 + 写回
       memory.write_lesson(...)             落盘经验
       → status="applied"
```

**关键区分**：`evaluation_passed` 表示评估器是否达标；是否真正写回由
`publish_passed` / `publish_block_reason` 决定。两者在报告里是分开的字段。

### 4.6 报告

`OptimizationReport`（`foundation/models.py`）包含：`status`、`scanned_artifact_count`、
`candidate_count`、`candidate_previews`、`taxonomy_summary`、`gradients_generated`、
`deltas_verified`、`memory_hits`、`evaluation_score/passed/failures`、
`publish_passed/publish_block_reason`、`rollback_id`、`trace_summary`、
`touched_artifacts/touched_nodes`、`report_details` 等。

## 5. LLM 集成

### 5.1 `LLMProvider`（`llm/provider.py`）

- **默认开启**：内置非密钥默认值（chat 模型 `qwen3.6-plus`、embedding 模型 `bge-m3`）；
  **网关地址和 API key 无内置默认值**，必须由环境变量或 `.env` 提供。
- **`.env` 加载**：自带 stdlib 实现的 `_load_dotenv_once()`，从当前目录向上找第一个 `.env`，
  按 `KEY=VALUE` 读取；已存在的真实环境变量优先，不会被覆盖。可用 `SLO_DOTENV_PATH` 指定路径。
- **配置项**：`SLO_LLM_BASE_URL / _API_KEY / _MODEL / _EMBEDDING_MODEL /
  _ENABLE_THINKING / _TEMPERATURE / _TIMEOUT`（旧前缀 `LABELING_PROD_*` 作为兼容别名）。
- **全局开关**：`SLO_LLM_DISABLED=1` 强制走启发式路径（测试套件用它保证离线、确定性）。
- **方法**：`complete()`（原始 chat，失败抛异常）；`try_complete()`（best-effort，
  失败返回 None 并标记本轮 endpoint 失效）；`complete_json()`（抽取 JSON，支持去 ```json 围栏、
  定位首个平衡括号）；`embed()`（调 `/v1/embeddings`，失败返回 None）。响应有大小上限。

### 5.2 归因（`reasoning/analysis.py`）

`EmbeddedErrorAnalyzer` 先用 LLM 把失败信息分类到 7 类 taxonomy
（`review_gap / evidence_gap / tool_policy_gap / workflow_gap / skill_gap /
prompt_gap / general_failure`），并诊断该改哪些 artifact 类型；LLM 不可用时回退到正则。
正则回退包含现金贷风控关键词，例如征信、反欺诈、黑名单、多头借贷、授信额度、逾期、
拒绝原因和合规复核。两条路径都保证把 `prompt / skill / tool_policy` 三个安全默认类型纳入。
结果带 per-run 缓存。

### 5.3 反思（`reasoning/reflection.py`）

`EmbeddedReflector` 的三阶段：

- **Critic**：每个失败模式让 LLM 输出 `{error_summary, prompt_blame, semantic_direction,
  confidence}`，失败回退到模板，结果填进 `TextGradient`。
- **Editor**：对每个目标节点，把节点当前内容摘要（≤800 字符）传给 LLM，写一条**针对性的、
  单条的**修改指令；失败回退到按 artifact 类型的模板句子。
- **Verifier**：拒绝缺 `target_node_id`、过长（>1200）、含"整文件重写"标记的 delta。

### 5.4 评估（`reasoning/evaluator.py`）

- `HeuristicEvaluator`：从 badcase 提取最小要求词（reviewer / evidence / read_file /
  planner，以及风控证据、规则命中、决策、复核、解释等），检查宿主输出覆盖率，得 0~1 分。
- `LLMJudgeEvaluator`：把失败模式 + 宿主输出交给 LLM 当裁判，返回
  `{score, failure_count, rationale}`；任何异常回退到 `HeuristicEvaluator`。
  `OptimizerAgent` 默认用它（除非 adapter 注入了自定义 evaluator）。

### 5.5 记忆（`reasoning/memory.py`）

`MarkdownGrepMemoryBackend` 检索顺序：

1. **语义检索**：provider 可用时，把查询和每篇 lesson 向量化，按余弦相似度排序，
   丢弃相似度 ≤ 0.15 的结果；文档 embedding 缓存在 `.slo/memory/.embeddings.json`。
2. **grep**：调 `rg --files-with-matches`（带超时）。
3. **纯 Python 关键词**：按命中词数打分。

## 6. 资产发现与节点寻址

- `ProjectScanner`（`discovery/scanner.py`）：先处理 `slo.yaml` 里 `artifacts.marked`
  显式标注的资产；`auto_discover` 为真时递归扫描，跳过 `.git/.slo/__pycache__/.venv` 等，
  只看文本后缀，并按文件名 / 目录推断 `ArtifactKind`。runner 命令里的 `.py` 脚本会被排除。
- `ArtifactRuleTree`（`discovery/artifact_tree.py`）：把每个资产切成 `ArtifactNode`
  ——Markdown 按 heading 切、YAML 类按顶层 key 切、兜底整段 body 一个节点。
  `best_node_for_pattern()` / `best_node_for_kind()` 用 token 重叠打分挑最相关节点。
- `PatchApplier`（`execution/applier.py`）：补丁已存在则不重复插入；已有 SLO patch 块则替换；
  代码类文件以注释形式追加；否则按节点 `end_line` 就近插入。

## 7. 安全层：`SafetyController`（`execution/safety.py`）

```text
validate(candidates):
  → 复制项目到 .slo/sandboxes/<uuid>（忽略 .git/.slo/__pycache__/.venv）
  → 在沙箱里写入候选（缺失文件则跳过，不崩）
  → 在沙箱里跑宿主命令；returncode == 0 即通过
  → 默认验证后清理沙箱
apply(candidates):
  → snapshot(): 把将被改的原文件备份到 .slo/snapshots/<rollback_id>/，写 manifest.json
  → 把候选写回原项目
rollback(rollback_id):
  → 读 manifest，校验目标路径不逃逸出项目根目录后，从快照恢复
```

快照 id 用"毫秒时间戳 + uuid 后缀"，避免同毫秒碰撞。`render_candidate()` 是公开方法，
供 `diff-run` 等审查流程在不写盘的情况下预览最终文本。运行时产物都在宿主项目的 `.slo/` 下：
`sandboxes/`、`snapshots/`、`runs/`、`memory/`。

## 8. 运行历史与 CLI

`RunHistoryStore`（`pipeline/run_history.py`）把 `slo auto` 的完整报告存到
`.slo/runs/<run_id>.json`，支持 `list_runs / load / update`（对损坏的 run 文件容错跳过）。

CLI（`cli.py`）命令见 README。典型审查发布流：`dry_run` 下 `auto` →
`show-run` / `diff-run` 审查 → `apply-run`（会重新沙箱验证再写回）→ 必要时 `rollback-run`。
配置错误、插件加载错误都返回结构化 JSON 错误 + 非 0 退出码，而不是裸 traceback。

## 9. 数据模型（`foundation/models.py`）

```text
ErrorSignal / TraceEvent      风控 badcase 与审核轨迹信号
   → EmbeddedBadcase          融合后的黑盒失败样本
   → ArtifactErrorPattern     聚合后的失败模式（taxonomy + fingerprint + target_kinds）
TextGradient                  Critic 输出的"方向性反馈"
   → ArtifactDelta            Editor 输出、Verifier 校验后的可执行修改
   → Candidate                绑定到具体 artifact / 节点的补丁
RunnerResult                  宿主运行结果
OptimizationReport            整轮 run 的结构化审计记录
```

`ArtifactKind` 枚举：`prompt / skill / tool_policy / workflow / rule_config /
eval_template / memory / unknown`。

## 10. 扩展点：`EmbeddedAdapters`（`foundation/adapters.py`）

默认接入是"`slo.yaml` + 自动扫描 + 命令运行"，零代码。复杂宿主可注入：

- `scanner`：替换默认 `ProjectScanner`，由宿主决定哪些资产可优化。
- `runner_factory`：替换默认 `BlackBoxRunner`，可接 API、队列、真实 agent runtime。
- `evaluator`：替换默认评估器，可接业务指标、人工标注分数、离线评测。
- `artifact_writer`：替换默认 `PatchApplier`，可把修改写入数据库、prompt registry、YAML AST。

可在代码里直接传 `EmbeddedAdapters(...)`，也可在 `slo.yaml` 用 `adapters.path: module:factory`
声明，由 CLI 自动加载。

## 11. 参考方法与落地映射

`selfloop` 是这些方法的工程化适配，不是论文复现。

| 参考方法 | 核心思想 | 落地 |
| --- | --- | --- |
| **ACE** | Critic→Editor→Verifier，增量 grow-and-refine | `reasoning/reflection.py` |
| **MemAPO** | 成功策略记忆 + 错误模式记忆 | `reasoning/memory.py`（embedding + grep 回退） |
| **ProTeGi / APO** | 先产出文本梯度再编辑 | `TextGradient`（`foundation/models.py`） |
| **TextGrad** | 反馈抽象成可传播的文本梯度对象 | `TextGradient`，"先梯度后编辑"链路 |
| **ETGPO** | taxonomy-first，先归类再修高频失败 | `reasoning/analysis.py`（fingerprint 含 taxonomy） |
| **OPRO / GEPA** | 多候选搜索 + Pareto 选择 | **未实现**，后续方向 |

## 12. 能力边界

**已实现并有测试覆盖**：低介入接入、自动资产扫描、多格式数据接入、黑盒运行、
面向现金贷风控 badcase 的 taxonomy-first 归因、节点级补丁、真实 LLM 归因 / 反思 / 评估、embedding 语义记忆
（均带启发式回退）、沙箱验证、评估门禁、写回、回滚快照、run history、CLI。

**尚未实现**：多候选搜索 / candidate-pool 排序（OPRO / GEPA 风格）、更细的 AST 结构化编辑、
长驻服务模式与线上监控 / 自动熔断、真实征信/反欺诈外部服务接入、生产风控模型治理和人工审批平台。

## 13. 验收

```bash
.venv/bin/python -m pytest -q
```

测试默认离线运行（`tests/conftest.py` 设 `SLO_LLM_DISABLED=1`），并通过 CLI 把两个样板
宿主项目完整跑一遍（`doctor → auto → diff-run → apply-run → rollback-run`）。
如需验证真实 LLM 路径，在不设 `SLO_LLM_DISABLED` 的情况下对样板项目运行 `slo auto`，
观察报告里的 `taxonomy_summary` 和 `candidate_previews` 是否为 LLM 生成的针对性内容。
