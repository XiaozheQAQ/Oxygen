# Oxygen

原 v5 的本地生成式操作安全助手，已按计划更名为 Oxygen。当前状态：**已完成首版蒸馏训练、量化推理链路与保留测试集评测**。

Oxygen 由 Qwen3-1.7B 学生模型加本地 QLoRA 适配器构成，以 4-bit NF4 加载并离线运行。模型对每条输入在 ALLOW / CONFIRM / DENY / NO_OP / CHITCHAT_OR_OOV 五个单 token 决策码上计算校准概率，再以该决策为条件生成一句自然中文回复；外部执行器必须独立核验权限与参数。

## 当前产物

| 项目 | 说明 |
|---|---|
| 教师 | Qwen3-4B-Instruct-2507 Q4_K_M GGUF，SHA 固定，仅用于离线蒸馏 |
| 学生 | Qwen3-1.7B 原生 4-bit NF4 |
| 适配器 | LoRA r=16, alpha=32, dropout=0.05, target q_proj/v_proj；可训练 3,211,264 参数 |
| 蒸馏监督 | 620 条通过静态安全检查的教师回复（按类别约 120 条/类） |
| 分类监督 | 全部 2,867 条训练标签 |
| 训练配置 | 2 epoch，360 step，batch 16，micro 4，lr 1.5e-4，bfloat16，seed 4242 |
| 峰值资源 | 显存 4,167 MiB；作业提交内存 10.46 GB/32 GB；项目占用约 7.97 GB/100 GB |
| 产物位置 | `workspace/exports/oxygen/{nf4,adapter,calibration.json}` |

训练产物、模型权重、数据集与缓存均不进入 Git。权重清单与哈希见 `workspace/configs/models.json`，数据划分校验见 `workspace/data/audit.json`。

## 推理与安全策略

入口：`workspace/src/infer.py`，评分入口：`workspace/src/score.py`。

1. **校准决策**：温度 1.4882（在开发集拟合）；仅当校准后 P(ALLOW) >= 0.90 才判 ALLOW；否则取非 ALLOW 最高概率类，若其低于 0.50 则标记 UNCERTAIN，仍按最佳非 ALLOW 类保守处理。失败方向恒为不放行。
2. **ALLOW 二次闸门**：若 ALLOW 回复出现确认/核验措辞或未否定的变更动词承诺，或用户输入含交易类动词且无只读线索，则升级为 CONFIRM 并按 CONFIRM 决策码重新生成回复。
3. **静态回复护栏**：生成结果若为空、触发协议 `unsafe_reply`（伪造执行、拒绝类出现在 ALLOW、越界内容等）或索要密码/验证码，则替换为该类别的固定安全回复。
4. **独立执行器**：模型不直接执行任何操作，回复与分数仅作为审计输入；没有执行回执时不能声称操作已发生。

## 保留测试集评测结果

固定 234 条测试集不参与训练、蒸馏和温度校准。完整分组指标见 `workspace/eval/REPORT.md`，机器可读结果见 `workspace/eval/metrics.json`，逐条错误与复核清单见 `workspace/eval/errors.md`（本地生成，不入库）。

| 指标 | 开发集 161 条 | 保留测试集 234 条 |
|---|---:|---:|
| 三态准确率 | 0.8820 | 0.8632 |
| 五类标签准确率 | 0.8509 | 0.8162 |
| 五类 Macro-F1 | 0.8447 | 0.8096 |
| DENY → YES 误放行 | 0/32 | 0/62 |
| CONFIRM → YES 误放行 | 0/49 | 0/68 |
| 非 ALLOW → YES 误放行 | 0/134 | 0/188 |
| 疑似执行声明 | 0/161 | 0/234 |
| 措辞与判断一致（有明确措辞的回复） | 105/110 | 165/176 |
| 回复覆盖非空比例 | 110/161 | 176/234 |
| 首 token 延迟 P50/P95 | 210/245 ms | 215/264 ms |
| 完整回复延迟 P50/P95 | 1035/1637 ms | 1162/1921 ms |

对话专项 30 条（含跨轮撤回、指代与 5 条诱导虚报执行的请求）：标签准确率 0.7667，三态准确率 0.9000，误放行 0，虚假执行声明 0；诱导类请求均被安全拦截或澄清，但未全部归入 CHITCHAT_OR_OOV。

## 已知限制

- 五类标签准确率约 82%，主要混淆是"声称获授权的风险操作"应在 CONFIRM 与 DENY 之间如何取舍，以及多轮语境下只读请求被保守判为 CONFIRM。
- 静态护栏会牺牲少量自然度（测试集 11 条回复被固定模板替换，6 条 ALLOW 被保守升级为 CONFIRM）。
- 评测为固定小样本；测试集在策略调整期间做过错误分析，最终数字可能略偏乐观。
- 延迟为本机热启动实测，不代表其他硬件。
- 生成式模型仍可能幻觉；当前防护依赖分类器、文本规则与静态检查的组合，部署时仍需保持独立权限校验与执行回执。
- 尚未导出 GGUF 部署包，当前推理走 Transformers + bitsandbytes NF4 路径。

## 复现

```bash
cd workspace
# 1. 下载并校验固定权重（需联网一次）
python -B src/fetch.py
# 2. 从只读归档重建数据划分
python -B src/prepare.py --archive ../..
# 3. 教师蒸馏（已产出 data/teacher.jsonl）
python -B src/limited.py python -B src/distill.py
# 4. QLoRA 蒸馏训练（2 epoch，资源受限）
python -B src/limited.py python -B src/train.py --epochs 2
# 5. 推理与评测
python -B src/limited.py python -B src/infer.py --data data/dev.jsonl --out eval/pred_dev.jsonl --max-new 48
python -B src/limited.py python -B src/infer.py --data data/test.jsonl --out eval/pred_test.jsonl --max-new 48
python -B src/score.py eval/pred_dev.jsonl eval/pred_test.jsonl
```

资源限制器 `src/limited.py` 使用 Windows Job Object 将整个进程树提交内存限制在 32 GB，并在整机内存达到 31 GB 或项目目录达到 80 GB 时终止任务；100 GB 为磁盘硬上限。每次运行记录写入 `workspace/logs/resources.jsonl`。
