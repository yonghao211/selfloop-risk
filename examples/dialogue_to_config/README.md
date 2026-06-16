# 现金贷风控策略配置示例

这是一个最小的“风控需求对话 -> 策略配置 -> 评估报告”测试宿主，用来验证
`selfloop` 在现金贷风控配置场景里的闭环。

## 结构

- `slo.yaml`：框架接入配置
- `skills/dialogue_to_config.SKILL.md`：把风控需求对话转成策略配置的规则说明
- `config/eval_config.json`：现金贷风控策略评估配置模板
- `run_eval_tool.py`：评估工具，读取样本并输出报告
- `data/cases.jsonl`：风控策略对话样本和错误生成配置
- `data/errors.jsonl`：badcase 说明
- `data/traces.jsonl`：可选的策略生成与复核轨迹

## 使用

在仓库根目录运行：

```bash
.venv/bin/slo doctor --strict --config examples/dialogue_to_config/slo.yaml
.venv/bin/slo auto --config examples/dialogue_to_config/slo.yaml
.venv/bin/slo diff-run --config examples/dialogue_to_config/slo.yaml <run_id>
```

这个项目默认是 `dry_run`，第一次只会生成候选和 diff，不会直接写回。
