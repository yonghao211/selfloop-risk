# 本地测试项目

这是一个最小的“对话 -> 配置 -> 评估报告”测试宿主，用来验证
`self_loop_optimizer` 在真实使用场景里的闭环。

## 结构

- `slo.yaml`：框架接入配置
- `skills/dialogue_to_config.SKILL.md`：把对话转成配置的规则说明
- `config/eval_config.json`：评估配置模板
- `run_eval_tool.py`：评估工具，读取样本并输出报告
- `data/cases.jsonl`：对话样本和错误生成配置
- `data/errors.jsonl`：badcase 说明
- `data/traces.jsonl`：可选的多轮对话轨迹

## 使用

在仓库根目录运行：

```bash
.venv/bin/slo doctor --strict --config test/slo.yaml
.venv/bin/slo auto --config test/slo.yaml
.venv/bin/slo diff-run --config test/slo.yaml <run_id>
```

这个项目默认是 `dry_run`，第一次只会生成候选和 diff，不会直接写回。
