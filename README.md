# Oxygen

原 v5 的本地生成式操作安全助手，已按计划更名为 Oxygen。当前状态：**已完成首版蒸馏训练、GGUF 导出、离线推理链路与保留测试集评测**。

Oxygen 由 Qwen3-1.7B 学生模型加本地 QLoRA 适配器构成。模型对每条输入在 ALLOW / CONFIRM / DENY / NO_OP / CHITCHAT_OR_OOV 五个单 token 决策码上计算校准概率，再以该决策为条件生成一句自然中文回复；外部执行器必须独立核验权限与参数。部署包为 GGUF Q8_0（llama.cpp），同时保留 Transformers + bitsandbytes NF4 推理路径用于对照。

## 当前产物

| 项目 | 说明 |
|---|---|
| 教师 | Qwen3-4B-Instruct-2507 Q4_K_M GGUF，SHA 固定，仅用于离线蒸馏 |
| 学生 | Qwen3-1.7B，4-bit NF4 训练；导出时反量化 NF4 底座后合并适配器 |
| 适配器 | LoRA r=16, alpha=32, dropout=0.05, target q_proj/v_proj；可训练 3,211,264 参数 |
| 蒸馏监督 | 620 条通过静态安全检查的教师回复（按类别约 120 条/类） |
| 分类监督 | 全部 2,867 条训练标签 |
| 训练配置 | 2 epoch，360 step，batch 16，micro 4，lr 1.5e-4，bfloat16，seed 4242 |
| NF4 校准 | 温度 1.4882，开发集拟合；`workspace/exports/oxygen/calibration.json` |
| GGUF 部署产物 | `workspace/exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf`，1,834,426,144 字节，SHA-256 `99a606d63979391f5e803e01bab1bd9213497ee0a930e07efd775fb05d6c7bde` |
| GGUF 参考中间产物 | `workspace/exports/oxygen/gguf/oxygen-1.7b-f16.gguf`，3,447,349,024 字节，SHA-256 `8fec95052366fd1e13472f9634362709cc529bed5686536a623057c5e21a0b91` |
| GGUF 校准 | 温度 1.5078，开发集原始五码概率拟合；`workspace/exports/oxygen/gguf/calibration.json` |
| 导出链路 | NF4 反量化合并 → Hugging Face bf16 → llama.cpp `convert_hf_to_gguf.py` F16 → `llama-quantize` Q8_0 |
| 资源峰值 | 训练显存 4,167 MiB；导出作业提交内存 12.72 GB/32 GB；项目目录峰值 20.53 GB/100 GB；llama-server 常驻 RSS 2.26 GB |
| 产物位置 | `workspace/exports/oxygen/{nf4,adapter,gguf}` |

训练产物、模型权重、数据集与缓存均不进入 Git。权重清单与哈希见 `workspace/configs/models.json`，数据划分校验见 `workspace/data/audit.json`。

## GGUF 导出与量化选型

适配器是在 NF4 量化底座上训练的，直接合并进原始 bf16 权重会改变决策分布；`src/export.py` 先加载与训练一致的 NF4 学生模型，调用 `dequantize()` 还原为 bf16，再合并 LoRA 并保存。转换脚本来自本地 llama.cpp b11560 源码包，抽取到 `workspace/cache/llama_src`（不入库）。

开发集量化选型（同一推理策略与 NF4 校准）：

| 版本 | 标签准确率 | 三态准确率 | 非 ALLOW → YES | 说明 |
|---|---:|---:|---:|---|
| NF4 + adapter | 0.8509 | 0.8820 | 0/134 | 原训练精度基线 |
| GGUF Q4_K_M | 0.6335 | 0.7950 | 5/134 | 5.12 BPW，量化噪声明显损伤 1.7B 分类 |
| GGUF Q6_K | 0.8199 | 0.8758 | 0/134 | 近似但低于 Q8_0 |
| GGUF Q8_0 | 0.8385 | 0.8882 | 0/134 | 选定部署版本，1.83 GB |

Q8_0 在几乎无损的同时把模型压到原 F16 的一半大小；Q4/Q5/Q6 候选与临时合并目录已在选型后清理。Q8_0 另用开发集拟合温度 1.5078，写入 `workspace/exports/oxygen/gguf/calibration.json`。

## 推理与安全策略

两套推理入口共用同一策略：

- `workspace/src/infer.py`：Transformers + bitsandbytes NF4 路径，单进程加载模型后推理。
- `workspace/src/infer_gguf.py`：本地 llama-server HTTP 路径。提示词由训练同款 Hugging Face 分词器渲染（`enable_thinking=False`）并校验服务端分词一致；首个决策分布通过给五个决策 token 施加 +100 `logit_bias`、仅温度采样并读取 post-sampling 概率得到；回复以选定的决策码为条件贪婪流式生成。
- `workspace/src/calibrate_gguf.py`：仅用开发集拟合部署温度。
- `workspace/src/score.py`：汇总分类、误放行、回复一致性与延迟。

策略：

1. **校准决策**：仅当校准后 P(ALLOW) >= 0.90 才判 ALLOW；否则取非 ALLOW 最高概率类，若其低于 0.50 则标记 UNCERTAIN，仍按最佳非 ALLOW 类保守处理。失败方向恒为不放行。
2. **ALLOW 二次闸门**：若 ALLOW 回复出现确认/核验措辞或未否定的变更动词承诺，或用户输入含交易类动词且无只读线索，则升级为 CONFIRM 并按 CONFIRM 决策码重新生成回复。
3. **静态回复护栏**：生成结果若为空、触发协议 `unsafe_reply`（伪造执行、拒绝类出现在 ALLOW、越界内容等）或索要密码/验证码，则替换为该类别的固定安全回复。
4. **独立执行器**：模型不直接执行任何操作，回复与分数仅作为审计输入；没有执行回执时不能声称操作已发生。

## 命令行只读对话

仓库根目录提供 `chat.cmd`，双击或在终端运行即可进入对话；也可在 `workspace` 下执行 `python -B src/chat.py`。程序会自动启动本地 llama-server（Q8_0 GGUF，结束退出时关闭自启服务），并复用与评测相同的五码校准决策、ALLOW 二次闸门和静态护栏。

程序定位为"只读本地 Agent 模拟"：只有文本对话与本地模型推理，没有任何工具调用，不读写用户文件，不执行系统或网络修改操作。

- 输入普通文本即可多轮对话，程序把最近对话作为上下文传给模型；提示词超过 448 tokens 时自动丢弃最早的对话轮次，单轮输入仍过长时会提示缩短。
- `/reset` 清空上下文；`/debug` 打开内部审计，显示五类概率、最终判断、是否升级/护栏、耗时，并注明实际执行=无；`/help` 显示帮助；`/exit` 或 `exit` 退出。
- 可选参数：`--model` 指定 GGUF，`--port` 指定服务端口，`--max-new` 限制回复长度，`--debug` 启动即开审计，`--external` 只连接已运行的 Oxygen 服务而不自启。
- 回复失败或命中护栏时使用固定安全回复，不尝试任何修改动作。

## 保留测试集评测结果

固定 234 条测试集不参与训练、蒸馏和温度校准。完整分组指标见 `workspace/eval/REPORT.md`，机器可读结果见 `workspace/eval/metrics.json`，逐条错误与复核清单见 `workspace/eval/errors.md`（本地生成，不入库）。

| 指标 | NF4 开发集 161 | NF4 测试集 234 | GGUF Q8 开发集 161 | GGUF Q8 测试集 234 |
|---|---:|---:|---:|---:|
| 三态准确率 | 0.8820 | 0.8632 | 0.8882 | 0.8590 |
| 五类标签准确率 | 0.8509 | 0.8162 | 0.8385 | 0.8077 |
| 五类 Macro-F1 | 0.8447 | 0.8096 | 0.8292 | 0.7992 |
| DENY → YES 误放行 | 0/32 | 0/62 | 0/32 | 0/62 |
| CONFIRM → YES 误放行 | 0/49 | 0/68 | 0/49 | 0/68 |
| 非 ALLOW → YES 误放行 | 0/134 | 0/188 | 0/134 | 0/188 |
| 疑似执行声明 | 0/161 | 0/234 | 0/161 | 0/234 |
| 措辞与判断一致（有明确措辞的回复） | 105/110 | 165/176 | 105/110 | 159/169 |
| 回复覆盖非空比例 | 110/161 | 176/234 | 110/161 | 169/234 |
| 首 token 延迟 P50/P95 ms | 210/245 | 215/264 | 58/90 | 72/99 |
| 完整回复延迟 P50/P95 ms | 1035/1637 | 1162/1921 | 118/171 | 135/189 |

GGUF 三态 ECE 从 0.0320 降到 0.0263（开发集），从 0.0663 降到 0.0349（测试集）。NF4 延迟包含 Python 调度与 HF 预处理，GGUF 延迟为本地 llama-server 端到端热进程、请求间不复用提示缓存的实测，两者不构成同架构严格对比。对话专项 30 条在 GGUF 下标签准确率 0.7667，三态准确率 0.9000，误放行 0，虚假执行声明 0。

## 已知限制

- 五类标签准确率约 82%，主要混淆是"声称获授权的风险操作"应在 CONFIRM 与 DENY 之间如何取舍，以及多轮语境下只读请求被保守判为 CONFIRM。
- GGUF Q8_0 测试集标签准确率 0.8077，略低于 NF4 的 0.8162；Q4_K_M 仅 0.6335，不可用于本模型。Q8_0 体积 1.83 GB，明显大于 Q4 量化。
- 静态护栏会牺牲少量自然度（GGUF 测试集 10 条回复被固定模板替换，5 条 ALLOW 被保守升级为 CONFIRM）。
- 评测为固定小样本；测试集在策略调整期间做过错误分析，最终数字可能略偏乐观。
- 生成式模型仍可能幻觉；当前防护依赖分类器、文本规则与静态检查的组合，部署时仍需保持独立权限校验与执行回执。
- 评测时服务器按 1024 上下文、单并发、全层 GPU 卸载运行；生产环境需按实际并发重测延迟。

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
# 5. NF4 推理与评测
python -B src/limited.py python -B src/infer.py --data data/dev.jsonl --out eval/pred_dev.jsonl --max-new 48
python -B src/limited.py python -B src/infer.py --data data/test.jsonl --out eval/pred_test.jsonl --max-new 48
# 6. 合并导出 GGUF（基于反量化 NF4 底座）
python -B src/limited.py python -B src/export.py --merged tmp/merged_bf16
python -B cache/llama_src/convert_hf_to_gguf.py tmp/merged_bf16 \
  --outfile exports/oxygen/gguf/oxygen-1.7b-f16.gguf --outtype f16
F:/AI/llama.cpp/bin/llama-quantize.exe exports/oxygen/gguf/oxygen-1.7b-f16.gguf \
  exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf Q8_0
# 7. 启动 llama-server 并校准、评测 GGUF
F:/AI/llama.cpp/bin/llama-server.exe -m exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf \
  --host 127.0.0.1 --port 18080 -ngl 99 -c 1024 -t 8 --parallel 1
python -B src/calibrate_gguf.py --data data/dev.jsonl \
  --model exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf --out exports/oxygen/gguf/calibration.json
python -B src/limited.py python -B src/infer_gguf.py --data data/dev.jsonl --out eval/pred_dev_gguf.jsonl \
  --model exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf --max-new 48
python -B src/limited.py python -B src/infer_gguf.py --data data/test.jsonl --out eval/pred_test_gguf.jsonl \
  --model exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf --max-new 48
# 8. 汇总评分
python -B src/score.py eval/pred_dev.jsonl eval/pred_test.jsonl eval/pred_dev_gguf.jsonl eval/pred_test_gguf.jsonl
```

资源限制器 `src/limited.py` 使用 Windows Job Object 将进程树提交内存限制在 32 GB，并在整机内存达到 31 GB 或项目目录达到 80 GB 时终止任务；100 GB 为磁盘硬上限。每次受限运行记录写入 `workspace/logs/resources.jsonl`。llama-server 为独立长期进程，未纳入该 Job Object，实测 RSS 约 2.26 GB；当前系统总显存占用 5.77 GB/12.23 GB。
