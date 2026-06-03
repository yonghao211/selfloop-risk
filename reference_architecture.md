# Self Loop Optimizer 参考架构文档

> 本文档严格对照当前代码编写。所有模块名、方法名、字段名、文件路径都来自仓库实际实现，
> 不包含尚未落地的设想。凡是"规划/未实现"的内容，都会显式标注。

---

## 0. 一句话定位

`Self Loop Optimizer` 是一个**可嵌入的自优化框架**：它接到一个已有的宿主项目上，
自动发现可修改资产，把宿主当黑盒运行，基于错误信号做归因，用真实 LLM 生成节点级修改，
在沙箱里验证后写回，并保留快照用于回滚。整个闭环由 `slo` CLI 驱动，每次运行都可审计。

它**不是**一个推理框架，也**不替代**宿主系统的业务逻辑。它只负责
`badcase -> 归因 -> 反思 -> 编辑 -> 验证 -> 发布 -> 记忆` 这一条优化链路。

---

## 1. 仓库结构与代码线

发布到仓库的是 **embedded 框架**（产品本体，也是唯一对外 API）：

```text
self_loop_optimizer/
└── embedded/            # 可嵌入的黑盒自优化闭环（本文重点）
```

> 说明：早期的 `core/` + `targets/prompt/` + `viewers/` + `tools/`（prompt/规则树
> 优化旧线）已从发布包移出，归档在仓库本地的 `old/` 目录并在 `.gitignore` 中忽略，
> 不随包发布。embedded 框架已自包含，不依赖任何旧线代码。
> 仓库根目录还有 `README.md`、`reference_architecture.md`、`.env.example`；
> `self_loop_optimizer/docs/` 是本地草稿目录，同样已忽略。

本文第 3~9 节讲 `embedded/`。

---

## 2. 技术栈（与代码完全一致）

这一节刻意写实，避免夸大依赖。

- **语言**：Python ≥ 3.9（`pyproject.toml` 声明）。
- **运行时第三方依赖**：**零**。整个 `embedded/` 层只用 Python 标准库
  （`pyproject.toml` 的 `dependencies = []`）。旧线那个依赖 `pandas` 的
  `badcase_collector.py` 已经随 `old/` 移出发布范围。
- **LLM 调用**：用标准库 `urllib.request` 直接 POST 到 OpenAI 兼容接口
  （`/v1/chat/completions` 和 `/v1/embeddings`），**没有引入 openai SDK 或 requests**。
  实现见 `embedded/provider.py`，响应有大小上限。
- **配置解析**：`embedded/config.py` 里自带一个**极小的 YAML 子集解析器**
  （`_parse_simple_yaml`），不依赖 PyYAML；同时支持 JSON。数值字段有类型校验。
- **资产节点切分**：`embedded/artifact_tree.py` 用正则把 Markdown / YAML 切成可寻址节点。
- **记忆检索**：Markdown 文件 + embedding 余弦相似度（默认模型 `bge-m3`），
  无 embedding 时退化为 `rg`/grep，再退化为纯 Python 关键词打分。
- **沙箱**：`shutil.copytree` 复制项目 + `subprocess`（带超时）运行宿主命令，
  验证后自动清理沙箱。
- **测试**：`pytest`（dev 依赖；开发环境里也装了 `hypothesis`）。

> 说明：`OptionalQwenProvider` 仍作为**向后兼容别名**保留，实际类是 `LLMProvider`。

---

## 3. embedded 层模块全景

`OptimizerAgent` 是闭环总控，它在构造时把下列组件装配起来
（见 `embedded/optimizer.py` 的 `__init__`）：

| 组件 | 文件 | 职责 |
| --- | --- | --- |
| `EmbeddedConfig` | `config.py` | 解析 `slo.yaml` / JSON 配置 |
| `EmbeddedAdapters` | `adapters.py` | 可选扩展点：scanner / runner / evaluator / writer |
| `ProjectScanner` | `scanner.py` | 自动发现可修改资产 |
| `AdaptiveDataAdapter` | `data.py` | 多格式数据接入（cases / errors / traces / outputs） |
| `BlackBoxRunner` | `runner.py` | 用命令模板运行宿主项目 |
| `ArtifactRuleTree` | `artifact_tree.py` | 把资产切成可寻址节点 |
| `EmbeddedErrorAnalyzer` | `analysis.py` | taxonomy-first 错误归因（LLM + 正则回退） |
| `EmbeddedReflector` | `reflection.py` | Critic → Editor → Verifier（LLM + 模板回退） |
| `PatchApplier` | `applier.py` | 节点级补丁插入 |
| `MarkdownGrepMemoryBackend` | `memory.py` | 记忆存取 + 语义检索 |
| `LLMProvider` | `provider.py` | LLM chat / embedding，默认开启、失败回退 |
| `HeuristicEvaluator` / `LLMJudgeEvaluator` | `evaluator.py` | 输出质量评估 |
| `SafetyController` | `safety.py` | 沙箱验证、写回、快照、回滚 |
| `RunHistoryStore` | `run_history.py` | 持久化 run 报告 |
| CLI | `cli.py` | `slo` 命令入口 |

---

## 4. 核心闭环：`OptimizerAgent.auto()`

下面严格按 `embedded/optimizer.py` 中 `auto()` 的真实顺序描述。

### 4.1 前置校验

1. 若 `safety.mode` 不在 `{auto_with_rollback, dry_run, manual_review}`，
   直接返回 `status="configuration_failed"`。
2. 若处于 **outputs-only 模式**（配了 `data.outputs` 但没有 runner）且 mode 是
   `auto_with_rollback`，返回 `configuration_failed`——这种模式无法沙箱验证，禁止自动写回。

### 4.2 运行宿主 / 读取输出

- outputs-only：直接读取 `data.outputs` 作为 `RunnerResult`。
- 否则：`BlackBoxRunner.run()` 用命令模板运行宿主，读取产出的 JSONL。
- 若 `returncode != 0`，返回 `status="validation_failed"`（宿主在优化前就跑挂了）。

### 4.3 归因

1. `AdaptiveDataAdapter` 读取 `error_signals` 和可选 `traces`。
2. `EmbeddedErrorAnalyzer.from_signals()` 把信号融合 trace 转成 `EmbeddedBadcase`。
3. `evaluation_before = evaluator.evaluate(outputs, badcases)`（优化前基线分）。
4. `EmbeddedErrorAnalyzer.analyze()` 聚合成 `ArtifactErrorPattern`（失败模式）。

### 4.4 反思生成候选

1. `ArtifactRuleTree.from_registry()` 把资产切成节点。
2. `MarkdownGrepMemoryBackend.search_context()` 检索历史经验，拼出 `memory_prompt`。
3. `EmbeddedReflector.reflect()` 跑 Critic → Editor → Verifier，得到 verified deltas。
4. `_candidates_from_deltas()` 把 delta 转成候选补丁；若为空，回退到
   `generate_candidates()`（基于关键词/LLM 诊断资产类型）。
5. 若仍无候选，返回 `status="no_candidates"`。

### 4.5 验证与发布门禁

这是写回前的多重 gate，顺序如下：

```text
candidates
  → outputs-only?          → 返回 status="validated"（仅审查，不写回）
  → SafetyController.validate(candidates)   沙箱跑宿主命令
       └ 不通过             → status="validation_failed"
  → evaluation_after = evaluator.evaluate(沙箱输出, badcases)
       └ 分数 < min_evaluation_score → status="evaluation_failed"
  → mode ∈ {dry_run, manual_review} → status="validated"（不写回）
  → mode == auto_with_rollback:
       SafetyController.apply(candidates)   快照 + 写回
       memory.write_lesson(...)             落盘经验
       → status="applied"
```

**关键区分**：`evaluation_passed` 只表示评估器是否达标；是否真的写回由
`publish_passed` / `publish_block_reason` 决定。两者在报告里是分开的字段。

### 4.6 报告字段

`OptimizationReport`（`models.py`）包含：`status`、`scanned_artifact_count`、
`candidate_count`、`candidate_previews`、`taxonomy_summary`、`gradients_generated`、
`deltas_verified`、`memory_hits`、`evaluation_score/passed/failures`、
`publish_passed/publish_block_reason`、`rollback_id`、`trace_summary`、
`touched_artifacts/touched_nodes`、`report_details` 等。

---

## 5. LLM 集成（本轮重点改造）

### 5.1 `LLMProvider`（`provider.py`）

- **默认开启**：内置非密钥默认值（chat 模型 `qwen3.6-plus`、embedding 模型 `bge-m3`）；
  **网关地址和 API key 没有内置默认值**，必须通过环境变量或 `.env` 提供。
- **`.env` 加载**：`provider.py` 自带一个 stdlib 实现的 `_load_dotenv_once()`，
  从当前目录向上查找第一个 `.env`，按 `KEY=VALUE` 读取；**已存在的真实环境变量优先**，
  不会被 `.env` 覆盖。不依赖 python-dotenv。仓库提供 `.env.example` 作为模板，
  真实 `.env` 在 `.gitignore` 中忽略。
- **配置入口**：`LABELING_PROD_BASE_URL / _API_KEY / _MODEL /
  _EMBEDDING_MODEL / _ENABLE_THINKING / _TEMPERATURE / _TIMEOUT`；
  可用 `SLO_DOTENV_PATH` 指定 `.env` 路径。
- **全局开关**：`SLO_LLM_DISABLED=1`（或 `SLO_DISABLE_LLM=1`）强制走启发式路径，
  测试套件用它保证离线、确定性。
- **方法**：
  - `complete()`：原始 chat，失败抛异常。
  - `try_complete()`：best-effort，失败返回 `None`，并把本轮 `available` 置 False，避免反复打挂掉的网关。
  - `complete_json()`：在 `try_complete` 基础上用 `extract_json()` 抽取 JSON（支持去除 ```json 代码围栏、定位首个平衡括号）。
  - `embed()`：调用 `/v1/embeddings`，失败返回 `None`。

### 5.2 错误归因接 LLM（`analysis.py`）

`EmbeddedErrorAnalyzer` 现在构造时接收 `llm_provider`：

- `classify(message)`：先调 LLM 分类到 7 类 taxonomy 之一
  （`review_gap / evidence_gap / tool_policy_gap / workflow_gap / skill_gap /
  prompt_gap / general_failure`），失败回退到原正则
  `_classify_heuristic()`。结果带 per-run 缓存。
- `target_kinds_for(message)`：先调 LLM 判断该改哪些 artifact 类型，
  失败回退到正则 `_target_kinds_heuristic()`。
- 两条路径都保证把 `prompt/skill/tool_policy` 三个安全默认类型纳入。

### 5.3 反思接 LLM（`reflection.py`）

`EmbeddedReflector` 的三阶段：

- **Critic** `_critic()`：每个失败模式调 `_critic_with_llm()` 让 LLM 输出
  `{error_summary, prompt_blame, semantic_direction, confidence}`，
  失败回退到 `_summarize_pattern / _blame / _direction` 模板。结果填进 `TextGradient`。
- **Editor** `_editor()`：对每个目标节点，把节点当前内容摘要（最多 800 字符）传给
  `_delta_content_with_llm()`，让 LLM 写一条**针对性的、单条的**修改指令；
  失败回退到 `_delta_content_template()`（按 artifact 类型的固定句子）。
- **Verifier** `_verifier()`：拒绝缺 `target_node_id`、过长（>1200）、
  含"整文件重写"标记（`whole prompt / entire file / 全部重写` 等）的 delta。

### 5.4 评估接 LLM（`evaluator.py`）

- `HeuristicEvaluator`：从 badcase 里提取最小要求词（reviewer / evidence /
  read_file / planner），检查宿主输出覆盖率，得 0~1 分。**保留为默认 fallback。**
- `LLMJudgeEvaluator`：把失败模式 + 宿主输出交给 LLM 当裁判，返回
  `{score, failure_count, rationale}`；任何异常都回退到 `HeuristicEvaluator`。
  `OptimizerAgent` 默认用它（除非 adapter 注入了自定义 evaluator）。

### 5.5 记忆接 embedding（`memory.py`）

`MarkdownGrepMemoryBackend` 检索顺序：

1. **语义检索**（`_semantic_search`）：若 provider 可用，调 `embed()` 把查询和
   每篇 lesson 向量化，按**余弦相似度**排序，丢弃相似度 ≤ 0.15 的结果。
   文档 embedding 缓存在 `.slo/memory/.embeddings.json`，写新 lesson 时失效对应缓存。
2. **grep 检索**（`_rg_search`）：调 `rg --files-with-matches`。
3. **纯 Python 关键词**（`_python_search`）：按命中词数打分。

> 实测：网关上 `bge-m3` 返回 1024 维向量；查询"how do we stop skipping the review step"
> 能正确把 `reviewer-gate.md` 排到 `tool-usage.md`、`latency.md` 之前，
> 即使查询与文件名没有字面词重叠——这是真正的语义检索，不是关键词匹配。

### 5.6 优雅降级总原则

每个 LLM 接入点都遵守同一契约：**LLM 不可用或返回异常时，自动回退到原启发式逻辑，
闭环永不中断。** 这保证了即使网关挂掉，`slo auto` 仍能跑出结果，
也保证测试可以用 `SLO_LLM_DISABLED=1` 完全离线运行。

---

## 6. 资产发现与节点寻址

### 6.1 `ProjectScanner`（`scanner.py`）

- 先处理 `slo.yaml` 里 `artifacts.marked` 显式标注的资产。
- 若 `auto_discover` 为真，递归扫描，跳过 `_SKIP_DIRS`
  （`.git/.slo/__pycache__/.venv/...`），只看文本后缀
  （`.md/.txt/.yaml/.yml/.json/.toml/.ini/.py`）。
- `_classify()` 按文件名/目录推断 `ArtifactKind`：
  `*.SKILL.md`/`skills/` → SKILL；`memory/`/`lesson` → MEMORY；
  `workflow`/`agent`/`graph` → WORKFLOW；`tool*policy` → TOOL_POLICY；
  `eval`/`judge`/`checklist` → EVAL_TEMPLATE；`rule`/`config/*.yaml` → RULE_CONFIG；
  `prompt`/`prompts/`/`.md` → PROMPT。
- `runner_command` 里出现的 `.py` 脚本会被排除，避免把 runner 自身当资产改。

### 6.2 `ArtifactRuleTree`（`artifact_tree.py`）

把每个资产切成 `ArtifactNode`：

- Markdown：按 heading 切段（跳过 frontmatter 和已存在的 SLO patch 块）。
- YAML 类：按顶层 `key:` 切。
- 兜底：整段 body 作为一个节点。

节点字段：`id / artifact_id / kind / section / content / source_path /
status / hit_count / miss_count / start_line / end_line`。
`best_node_for_pattern()` / `best_node_for_kind()` 用 token 重叠打分挑最相关节点。

### 6.3 `PatchApplier`（`applier.py`）

- 补丁已存在则不重复插入。
- 已有 `SLO AUTO-OPTIMIZATION PATCH` 块则替换。
- 代码类文件（`.py/.js/.ts/.sh`）以注释形式追加。
- 否则按节点 `end_line` 就近插入；缺节点信息才退化为文件末尾追加。

---

## 7. 安全层：`SafetyController`（`safety.py`）

写回前**必须**经过沙箱：

```text
candidates
  → _make_sandbox(): copytree 复制项目（忽略 .git/.slo/__pycache__/.venv）
  → 在沙箱里写入候选
  → 在沙箱里跑宿主命令
  → returncode == 0 即 validate 通过
apply():
  → snapshot(): 把将被改的原文件备份到 .slo/snapshots/<rollback_id>/，写 manifest.json
  → 把候选写回原项目
rollback(rollback_id):
  → 读 manifest，从快照恢复每个文件
```

`render_candidate()` 是公开方法，供 `diff-run` 等审查流程在不写盘的情况下预览最终文本。

运行时产物都在宿主项目的 `.slo/` 下：`sandboxes/`、`snapshots/`、`runs/`、`memory/`。

---

## 8. 运行历史与 CLI

### 8.1 `RunHistoryStore`（`run_history.py`）

`slo auto` 把完整报告存到 `.slo/runs/<run_id>.json`，
支持 `list_runs / load / update`。这让一次优化在终端输出消失后仍可审计，
也能把 `run_id`、`rollback_id`、`trace_summary`、`touched_artifacts` 对应起来。

### 8.2 CLI 命令（`cli.py`）

| 命令 | 作用 |
| --- | --- |
| `init` | 生成起步 `slo.yaml` |
| `doctor [--strict]` | 校验接入契约；`--strict` 有 warning 即返回非 0 |
| `scan` | 打印发现的资产 |
| `run` | 运行宿主一次 |
| `auto` | 跑完整闭环并存 run 报告 |
| `history` | 列出 run |
| `show-run <id>` | 打印某次 run 报告 |
| `diff-run <id>` | 打印该 run 的 unified diff |
| `apply-run <id>` | 重新沙箱验证并发布该 run |
| `rollback-run <id>` | 用该 run 的快照回滚 |
| `rollback <rollback_id>` | 用原始快照 id 回滚 |

典型审查发布流：`dry_run` 下 `auto` → `show-run`/`diff-run` 审查 →
`apply-run`（会重新沙箱验证再写回）→ 必要时 `rollback-run`。

---

## 9. 数据模型（`models.py`）

```text
ErrorSignal / TraceEvent      原始输入信号
   → EmbeddedBadcase          融合后的黑盒失败样本
   → ArtifactErrorPattern     聚合后的失败模式（taxonomy + fingerprint + target_kinds）
TextGradient                  Critic 输出的"方向性反馈"（embedded/models.py）
   → ArtifactDelta            Editor 输出、Verifier 校验后的可执行修改
   → Candidate                绑定到具体 artifact/节点的补丁
RunnerResult                  宿主运行结果
OptimizationReport            整轮 run 的结构化审计记录
```

`ArtifactKind` 枚举：`prompt / skill / tool_policy / workflow / rule_config /
eval_template / memory / unknown`。

---

## 10. 旧线归档（不随包发布）

早期的 prompt/规则树优化核心（`OptimizerPipeline` + `DualMemoryStore` +
`RuleTree` + ACE `Reflector/Curator` 等）现已从发布包中移出，归档在仓库本地的
`old/` 目录（已 gitignore）。它在概念上仍是这套方法论的源头，但 embedded 框架
已经把其中真正有价值的部分以泛化、自包含的形式重新实现：

- taxonomy-first 归因 → `embedded/analysis.py`
- TextGradient + Critic/Editor/Verifier → `embedded/reflection.py`
  （`TextGradient` 已迁入 `embedded/models.py`，embedded 不再依赖旧线）
- 记忆 + 语义检索 → `embedded/memory.py`（用真实 embedding 余弦，
  而旧线 `DualMemoryStore` 的"语义"只是 `difflib.SequenceMatcher`）

新接入项目只需用 `embedded/`，无需关心 `old/`。

---

## 11. 参考方法与落地映射

本项目实现的是这些方法的**工程化适配**，不是论文复现。下面标注每个思想在
**当前发布代码（embedded 层）**里的落点。

| 参考方法 | 核心思想 | 在本项目的落地 |
| --- | --- | --- |
| **ACE**（Agentic Context Engineering） | Critic→Editor→Verifier，增量 grow-and-refine，不整段重写 | `embedded/reflection.py` 三阶段 |
| **MemAPO** | 同时维护成功策略记忆 + 错误模式记忆 | `embedded/memory.py`（embedding 语义检索 + grep/关键词回退） |
| **ProTeGi / APO** | 先产出"文本梯度"再编辑 | `TextGradient`（`embedded/models.py`），Critic 阶段产出 |
| **TextGrad** | 把反馈抽象成可传播的文本梯度对象 | `TextGradient` 数据结构，"先梯度后编辑"链路 |
| **ETGPO** | taxonomy-first，先归类再优先修高频失败 | `embedded/analysis.py`，fingerprint 显式含 taxonomy |
| **OPRO / GEPA** | 多候选搜索 + 历史分数指导 / Pareto 选择 | **未实现**，列为后续方向 |

各方法只吸收了与本项目目标相关的部分；完整的 context curation、computation graph、
candidate pool、beam search、bandit ranking 等均未实现。

---

## 12. 当前能力边界

**已实现并有测试覆盖**：

- 低介入 `slo.yaml` 接入、自动资产扫描、多格式数据接入。
- 黑盒命令运行、taxonomy-first 归因、节点级 patch。
- 真实 LLM 归因 / 反思 / 评估，embedding 语义记忆，且都带启发式回退。
- 沙箱验证、评估门禁、写回、回滚快照、run history、CLI。
- 两个样板宿主项目（`examples/embedded_multi_agent`、`test/`）端到端跑通。

**尚未实现**：

- 多候选搜索 / candidate-pool 排序（OPRO/GEPA 风格）。
- 比"行 / heading / key 级插入"更细的 AST 结构化编辑。
- 长驻服务模式与线上监控 / 自动熔断。

---

## 13. 验收命令

```bash
.venv/bin/python -m pytest -q
```

测试默认离线运行（`conftest.py` 设 `SLO_LLM_DISABLED=1`），
并通过 CLI 把两个样板宿主项目完整跑一遍
（`doctor → auto → diff-run → apply-run → rollback-run`）。当前全部用例通过。

如需验证**真实 LLM 路径**，可在不设 `SLO_LLM_DISABLED` 的情况下，对样板项目运行
`slo auto`，观察报告里的 `taxonomy_summary` 和 `candidate_previews`
是否为 LLM 生成的针对性内容。
