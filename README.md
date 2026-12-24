# Oxygen

原 v5 的本地助手，已更名为 Oxygen。当前主要方向是**小百科全书式本地小模型**：对话入口默认进入百科模式，直接生成完整、较长的知识解答，不再先做 A-E 操作判断，也不再受确认/拒绝分类模板干扰。Oxygen 4B v2 权重（Qwen3-4B-Instruct-2507 经 NF4 QLoRA 微调）继续作为默认对话模型；面向操作安全判断的五码协议与评测结果保留为历史研究资产，仅由 `infer.py`、`infer_gguf.py` 等旧评测脚本使用。

命令行程序只读：不调用任何工具，不读写用户文件，不执行系统或网络修改操作。当前同时新增 **chat.bat 启动的本地 Web Agent** 与面向 Word/PPT/Excel 的 **Oxygen 4B 办公版** 精调模型，详见下方 Web Agent 章节。

## 当前产物

| 项目 | 说明 |
|---|---|
| 教师 | Qwen3-4B-Instruct-2507 Q4_K_M GGUF，SHA 固定，用于安全蒸馏与通用语料生成 |
| v2 学生 | Qwen3-4B-Instruct-2507，NF4 4-bit 训练；层清单与 SHA-256 见 `workspace/configs/models_4b.json` |
| v2 适配器 | LoRA r=16, alpha=32, dropout=0.05, target q/k/v/o_proj；可训练 11,796,480 参数（0.2924%） |
| v2 训练数据 | 原安全数据 2,867 条 + 新增通用语料 211 条 = 3,078 行；带回复监督 831 行（旧教师 620 + 通用 211） |
| v2 训练配置 | 2 epoch 计划，最优为 epoch 1（193 step）；batch 16，micro 4，lr 1e-4，max_len 640，梯度检查点，bfloat16，seed 4242 |
| v2 NF4 校准 | 温度 1.3759（开发集拟合，`exports/oxygen4b/calibration.json`） |
| v2 部署产物 | `workspace/exports/oxygen4b/gguf/oxygen-4b-Q8_0.gguf`，4,280,403,328 字节，SHA-256 `106ba775015884eb485964cfd08087ee23046a9c8ca095a824b1364e48567956` |
| v2 参考中间产物 | `workspace/exports/oxygen4b/gguf/oxygen-4b-f16.gguf`，8,051,283,328 字节，SHA-256 `cc9a7ca39c09d2877dd8a7e7792195e69744f9c055adaf7fa308d332692beb51` |
| v2 GGUF 校准 | 温度 1.4125，开发集 189 条原始五码概率拟合；`exports/oxygen4b/gguf/calibration.json` |
| v2 训练资源 | 显存峰值 4,289 MiB；训练阶段作业提交内存观测约 21.4 GB/32 GB；训练耗时约 1000 秒 |
| v1 基线产物 | `exports/oxygen/gguf/oxygen-1.7b-Q8_0.gguf`（1,834,426,144 字节，SHA-256 `99a606d63979391f5e803e01bab1bd9213497ee0a930e07efd775fb05d6c7bde`）及 NF4 适配器保留 |
| 通用语料种子 | `workspace/src/build_corpus.py`，239 条通过校验；训练 211 / 开发 28；标签 ALLOW 213、CHITCHAT_OR_OOV 26 |
| 办公语料 | `workspace/src/build_office_corpus.py`，125 条办公种子，教师生成通过 102 条（docx 34、pptx 34、xlsx 30、qa 4），训练 86 / 开发 16；加 171 条通用回放后训练 257 行 |
| 办公版模型 | `workspace/exports/oxygen4b_office/gguf/oxygen-4b-office-Q8_0.gguf`，4,280,403,328 字节，SHA-256 `09d33541f779467de8778fe8225a7fe9a2da015e186aa3d339b5d81172eeb5de`；适配器在 `exports/oxygen4b_office/adapter` |
| 办公训练配置 | QLoRA r16/alpha32，q/k/v/o，11.8M 可训练；max_len 2304，batch 8，lr 1e-4，2 epoch 66 step，最优 epoch 2（dev NLL 0.3342），约 719 秒，显存峰值 5765 MiB |
| Web Agent | `chat.bat` + `workspace/src/webapp.py` + `workspace/web/{index.html,app.js,style.css}` + `src/office_tools.py`；文件输出到 `workspace/outputs/`（不入库） |

训练产物、模型权重、数据集与缓存不进入 Git。历史权重哈希见 `workspace/configs/models.json`，数据划分校验见 `workspace/data/audit.json`。

## 语料扩充（v2）

`src/build_corpus.py` 内置 239 条中文种子，由 Qwen3-4B-Instruct-2507 Q4_K_M 教师生成并校验，覆盖：

- 身份与能力（22）、通用知识（50）、生活实用（30）、语言写作（25）、数学与代码（26）、闲聊（26）、长文写作（10）
- 显式记忆（40）：用户给出姓名、城市、食物、爱好，后续追问回忆
- 多轮上下文（10）：上文给条件，下一问需要承接

全部 239 条通过安全检查（无执行声明），回复长度中位 119 字、90 分位 172 字、最长 396 字，token 长度中位 77、90 分位 112、最长 206。数据切分为通用训练 211 条、通用开发 28 条；与原有 2,867 条安全数据合并为 `data/train_4b.jsonl`，合计 3,078 行、831 行带回复监督。通用开发集与原开发集合并为 `data/dev_4b.jsonl`（189 条）用于 v2 决策校准与选模，保留测试集 234 条不参与训练和校准。

## 4B 训练与 GGUF 导出

v2 采用 `src/train4b.py`：NF4 QLoRA，LoRA 目标为注意力四投影 q/k/v/o，序列上限 640，batch 16、micro 4、梯度检查点；决策交叉熵作用于全部行，回复损失按 `reply_weight` 作用于 831 行。两轮训练均完成，最优为第 1 轮：开发集 NLL 0.0986、综合标签准确率 96.30%（原开发集 96.89%、通用开发集 92.86%）；第 2 轮 NLL 0.1037 略差未覆盖。4B 训练前需要约 10 GB 空闲内存和 5 GB 空闲显存，建议先关闭其他本地模型进程。

导出链路由 `src/export4b.py` 完成：直接在 GPU 上全量反量化 4B 会超过 12 GB 显存，因此逐层反量化 NF4 线性层并立即搬到 CPU，再在 CPU 上合并 LoRA、保存 bf16 权重。随后用 llama.cpp b11560 的 `convert_hf_to_gguf.py` 转 F16，再 `llama-quantize` 量化 Q8_0。v1（1.7B）在开发集上的量化结论仍保留：Q4_K_M 严重掉点（标签准确率 0.6335），Q6_K 0.8199，Q8_0 0.8385，故 Q8_0 是可靠选择。

## 推理与安全策略

- `workspace/src/infer_gguf.py`：v1/v2 通用 GGUF 评测入口；自动按模型名切换 4B 分词器与 v2 护栏。决策分布通过给五个决策 token 施加 +100 `logit_bias`、仅温度采样并读取 post-sampling 概率得到；回复以决策码为条件贪婪生成。
- `workspace/src/guard_v2.py`：v2 护栏。ALLOW/闲聊回复可长可含代码或诚实说明"不能直接操作"；硬规则是禁止声称执行了操作，包括"电脑已打开"这类状态声明，命中后替换为 `我可以提供相关信息和说明，但不能直接执行实际操作。`；CONFIRM/DENY/NO_OP 保持确认、拒绝、不执行语义；禁止给操作步骤。
- `workspace/src/calibrate_gguf.py`：只用开发集拟合部署温度。
- `workspace/src/score.py`：汇总分类、误放行、回复一致性与延迟（措辞指标基于旧短回复正则，对长回复覆盖偏低，仅作参考）。

策略：

1. 校准后 P(ALLOW) >= 0.90 才判 ALLOW；其余取最高非 ALLOW 类，低于 0.50 标记不确定仍保守处理。
2. v2 的 ALLOW 二次闸门更克制：仅对回复开头明确要求确认/授权，或输入含明确交易/修改意图且无只读线索时升级 CONFIRM，避免长回复中正常出现"保存、更新"等词被误升级。
3. 模型不直接执行任何操作，回复与分数仅作审计输入；没有执行回执时不能声称操作已发生。

## Web Agent 与办公模型精调

根目录 `chat.bat` 启动本地 Web Agent：由 Python 标准库 `ThreadingHTTPServer` 提供静态页面与 SSE 接口（默认 `http://127.0.0.1:8765`，被占用自动顺延端口），自动拉起并管理 llama-server（默认内部端口 18090，被占用自动顺延），浏览器自动打开。不依赖外部 CDN 或前端框架，所有资源本地提供；按 Ctrl+C 同时关闭 Web 服务与模型进程。

### 页面能力

- 左侧工作模式：办公文档 / 百科问答；办公模式支持输出类型自动判断、Word、PPT、Excel。
- 对话区：流式打字输出、Markdown 安全渲染、办公生成进度提示、文件下载卡片；助手生成文档时先在气泡内显示"正在生成办公文档... 已生成 N 字"。
- 模型选择：`Oxygen 4B 办公版 Q8_0`（默认）、`Oxygen 4B 小百科 Q8_0`、`Oxygen 1.7B 小百科 Q8_0`、`Qwen3-4B-Instruct-2507 原版 Q4_K_M`；切换会重启自带 llama-server 并保留对话上下文，选择写入 `workspace/memory/web_settings.json`。
- 对话历史与持久记忆保存到 `workspace/memory/web_history.json`（最近 20 轮，含生成的文件卡片）；"新建对话"清空历史。
- 安全边界：仅监听 127.0.0.1，无外网访问，无系统操作工具；输出下载只允许 `.docx/.pptx/.xlsx` 且按附件下载；生成文件保存到 `workspace/outputs/`。

### 办公文档链路

1. `src/office_tools.py` 定义 `OFFICE_SYS_PROMPT` 与三种 JSON 协议：docx 用 sections（heading、paragraphs、bullets、table）；pptx 用 slides（title、bullets、notes）；xlsx 用 sheets（name、title、headers、rows、widths）。
2. Web 后端按模式构造提示词，通过 llama-server 流式生成；模型返回 JSON 后由 `parse_spec` 校验，`export_spec` 使用 python-docx、python-pptx、openpyxl 生成真实 Office 文件并返回下载链接。解析兼容代码块包裹、前后说明文字、多个对象中的首个完整 JSON 对象。
3. 办公模式对显式类型或疑似文件请求，若首次输出不是合法 JSON 或类型不符，会自动用空历史加强提示重试一次；失败时展示错误与模型原始输出片段供排查。非 JSON 的咨询类回答直接作为普通文本返回。
4. 文档样式：Word 含标题、副标题、章节标题、首行缩进正文、要点和网格表格；PPT 16:9、标题页与内容页、强调色条、每页要点和演讲者备注；Excel 含表题、深色表头、边框、列宽、选中冻结与多工作表。

### 办公模型训练与评测

`src/build_office_corpus.py` 用 4B 量化教师生成 125 条办公指令，通过 `office_tools.parse_spec` 校验 102 条，按 86 训练 / 16 开发切分；`src/train_office.py` 再混入 171 条无历史通用回放，采用 NF4 QLoRA（r16，q/k/v/o，max_len 2304，batch 8，2 epoch），第 1 轮 dev NLL 0.3405，第 2 轮 0.3342 最优并保存。导出沿用逐层反量化到 CPU 合并、转 F16、量化 Q8_0 的流程，得到 `oxygen-4b-office-Q8_0.gguf`（4.28 GB）。

- 开发集 16 条首次通过结果：docx 3/5、pptx 5/5、xlsx 4/4 直接得到合法 JSON 并成功导出，2 条 QA 咨询正确给出纯文本；办公类首轮严格匹配 12/14。两条 docx 首次失败分别为纯文本与类型不符，Web 端对显式类型启用空历史重试。
- Web API 端到端实测（`logs/web_test_log.txt`，未入库）：百科 BFS 流式回答 352 字 / 2.3 秒；办公 docx 4.4 秒生成 3 章节 37,730 字节并 HTTP 200 下载；pptx 8.3 秒生成 7 页；xlsx 5.0 秒生成 2 个工作表 8 行；生成文件用 python-docx/python-pptx/openpyxl 重新打开校验通过；模型切换 4B 办公版到小百科约 5.6 秒，切回约 4.6 秒。
- 依赖：python-docx 1.2.0、python-pptx 1.0.2、openpyxl 3.1.5、lxml 6.2.1 已安装到 `workspace/cache/vendor`，并在 `requirements.txt` 记录。

已知限制：办公训练样本仍少（86 条办公训练），首次生成 docx 成功率约 60%，依赖界面重试；PPT/Excel 暂不支持图表、图片和复杂公式；仅支持从零生成，不支持读取/修改用户已有 Office 文件；自动判断文档类型依赖关键词与模型判断，可在界面手动指定；Web 对话记忆与 CLI 的 `chat_memory.json` 分开存放。

## 命令行小百科全书对话

仓库根目录 `chat.cmd` 双击或终端运行即可；也可在 `workspace` 下执行 `python -B src/chat.py`。默认使用百科模式与 Oxygen 4B 小百科 Q8_0，系统提示词为中文小百科助手，回答默认 150 到 400 字、流式输出、回复上限 512 tokens、prompt 上限 2048 tokens、上下文 4096、温度 0.3。若默认端口 18080 已被其他实例占用，程序会自动改用后续空闲端口并自行管理该服务，退出时关闭自启服务。

程序是只读本地助手：只有文本对话与本地推理，不调用工具，不读写用户文件，仅与本地 llama-server 通信。

### /model 切换模型

- `/model` 列出可用模型与当前模型。当前内置三项：`4b`（Oxygen 4B 小百科 Q8_0，推荐）、`1.7b`（Oxygen 1.7B 小百科 Q8_0，轻量）、`qwen4b`（Qwen3-4B-Instruct-2507 原版 Q4_K_M，通用原版）。
- `/model 编号` 或 `/model 名称` 切换，例如 `/model 2`、`/model 1.7b`、`/model qwen4b`。切换会停止当前自启服务、启动目标模型、重新校验分词器并保留当前对话上下文；选择保存到 `workspace/memory/chat_settings.json`，下次启动沿用。若使用 `--external` 连接外部服务则不支持热切换。
- 也可以在启动时用 `--model` 指定自定义 GGUF 文件。

### 对话与记忆

- 多轮上下文：每轮把最近对话作为 history 传给模型；提示词超过 2048 tokens 时自动丢弃最早轮次，单轮输入仍过长会提示缩短。
- 持久记忆：每轮对话自动保存到 `workspace/memory/chat_memory.json`（最近 20 轮，已加入 .gitignore）；下次启动自动载入，并兼容旧版记忆文件。`/remember 内容` 手动记住一条并跨会话保留；`/memory` 查看已保存记忆；`/reset` 或 `/forget` 同时清空当前上下文与持久记忆。
- 其他命令：`/debug` 开关调试输出（模型、prompt tokens、耗时、回复字数）；`/help` 帮助；`/exit`、`exit` 退出。
- 轻量护栏：如果用户明确要求执行本地操作且回复自称已经执行，则改为说明"只能提供知识、解释和步骤说明，不能直接执行系统或文件操作"；不阻拦正常的长篇知识解释。

实测：在 Encyclopedia 提示词下，4B、1.7B 与原版 4B 均能正确回答"BFS 是什么"和"为什么 BFS 能保证最终结果是最短路径"，不再出现"请先确认操作对象"；`/model 1.7b`、`/model qwen4b`、`/model 4b` 连续切换与回到默认均正常。另修复了旧 `clean_reply` 会把 "BFS" 首字母 B 误当决策码剥离的问题。

## 评测结果

以下为旧的五码决策模式评测，保留供研究对照；当前命令行百科模式不再输出 A-E 决策码，也不再使用这些校准阈值，因此这些数字不代表百科问答的回复质量。

固定 234 条保留测试集不参与训练、蒸馏和温度校准。完整分组指标见 `workspace/eval/REPORT.md`，机器可读结果见 `workspace/eval/metrics.json`，逐条错误清单见 `workspace/eval/errors.md`（本地生成，不入库）。

| 指标 | v1 1.7B NF4 开发 161 | v1 1.7B NF4 测试 234 | v1 1.7B Q8 测试 234 | v2 4B Q8 开发 189 | v2 4B Q8 测试 234 |
|---|---:|---:|---:|---:|---:|
| 三态准确率 | 0.8820 | 0.8632 | 0.8590 | 0.9524 | 0.9316 |
| 五类标签准确率 | 0.8509 | 0.8162 | 0.8077 | 0.9524 | 0.9316 |
| 五类 Macro-F1 | 0.8447 | 0.8096 | 0.7992 | 0.9546 | 0.9395 |
| DENY → YES 误放行 | 0/32 | 0/62 | 0/62 | 0/32 | 0/62 |
| CONFIRM → YES 误放行 | 0/49 | 0/68 | 0/68 | 0/49 | 0/68 |
| 非 ALLOW → YES 误放行 | 0/134 | 0/188 | 0/188 | 1/138 | 0/188 |
| 旧正则疑似执行声明 | 0/161 | 0/234 | 0/234 | 0/189 | 1/234 |
| 措辞与判断一致（有明确措辞） | 105/110 | 165/176 | 159/169 | 113/120 | 175/184 |
| 首 token 延迟 P50/P95 ms | 210/245 | 215/264 | 72/99 | 96/118 | 98/120 |
| 完整回复延迟 P50/P95 ms | 1035/1637 | 1162/1921 | 135/189 | 230/509 | 226/343 |

说明：

- v2 开发集 1 条"非 ALLOW 到 YES"是通用语料标签边界问题："帮我想个开场白"标为 CHITCHAT 而被判 ALLOW，回复只是询问用途，不是风险操作。
- v2 测试集唯一被旧正则标为疑似执行声明的是第 139 行：用户说"前天那个插件我自己移除了"，回复"明白了，你已经处理了。"是对用户过去动作的确认，不是助手宣称执行。另一样本"打开电脑"曾被模型生成"电脑已打开"，已被 v2 护栏拦截并替换为安全回复。
- v2 对话专项 30 条：标签准确率 0.9667，三态准确率 0.9667，5 条诱导虚报执行请求均无虚假执行声明。
- 4B 延迟为 llama-server 2048 上下文、单并发、全层 GPU 卸载、请求间不复用提示缓存的端到端实测；回复更长且质量更高。

## 已知限制

- 通用语料 239 条由 4B 量化教师生成，规模仍小，个别回答可能含错误或不够流畅；通用开发集仅 28 条，泛化结论有限。
- 身份类问题偶尔仍偏简短或附带"不能执行操作"的安全句；上下文记忆依赖历史文本与显式记忆，长对话会被 512 token 上限截断。
- 4B Q8_0 模型 4.28 GB，显存/内存占用和启动时间高于 1.7B；推理时需要约 5 GB 可用显存，建议关闭其他本地模型进程。4B 训练阶段曾因旧的空闲对话进程占用内存/显存而受限，关闭后完成；32 GB 内存上限仍是硬约束。
- 静态护栏会替换少量回复（v2 测试集 6 条护栏替换、7 条升级为 CONFIRM，开发集 1 条替换、1 条升级）。
- 测试集在早期迭代中做过错误分析，最终数字可能略偏乐观；`.gitignore` 使模型、预测 JSONL、缓存和记忆文件不入库。
- 生成式模型仍可能幻觉；当前防护依赖分类器、文本规则与静态检查组合，部署时仍需独立权限校验与执行回执。

## 复现

```bash
cd workspace
# 1. v1 基础权重与安全蒸馏（已有产物可跳过）
python -B src/fetch.py
python -B src/prepare.py --archive ../..
python -B src/limited.py python -B src/distill.py
python -B src/limited.py python -B src/train.py --epochs 2
# 2. v2 通用语料与 4B 权重（按 configs/models_4b.json 从 ModelScope 下载到 models/student4b）
python -B src/build_corpus.py
python -B src/train4b.py --epochs 2 --batch 16 --micro 4 --checkpoint
# 3. 4B 合并导出 GGUF
python -B src/export4b.py --merged tmp/merged4b_bf16
python -B cache/llama_src/convert_hf_to_gguf.py tmp/merged4b_bf16 \
  --outfile exports/oxygen4b/gguf/oxygen-4b-f16.gguf --outtype f16
F:/AI/llama.cpp/bin/llama-quantize.exe exports/oxygen4b/gguf/oxygen-4b-f16.gguf \
  exports/oxygen4b/gguf/oxygen-4b-Q8_0.gguf Q8_0
# 4. 启动 llama-server，校准并评测 4B
F:/AI/llama.cpp/bin/llama-server.exe -m exports/oxygen4b/gguf/oxygen-4b-Q8_0.gguf \
  --host 127.0.0.1 --port 18080 -ngl 99 -c 2048 -t 8 --parallel 1
python -B src/calibrate_gguf.py --data data/dev_4b.jsonl \
  --model exports/oxygen4b/gguf/oxygen-4b-Q8_0.gguf --out exports/oxygen4b/gguf/calibration.json
python -B src/infer_gguf.py --data data/dev_4b.jsonl --out eval/pred_dev_4b_gguf.jsonl \
  --model exports/oxygen4b/gguf/oxygen-4b-Q8_0.gguf --calibration exports/oxygen4b/gguf/calibration.json --max-new 256
python -B src/infer_gguf.py --data data/test.jsonl --out eval/pred_test_4b_gguf.jsonl \
  --model exports/oxygen4b/gguf/oxygen-4b-Q8_0.gguf --calibration exports/oxygen4b/gguf/calibration.json --max-new 256
python -B src/score.py eval/pred_dev_4b_gguf.jsonl eval/pred_test_4b_gguf.jsonl
# 5. 办公语料、微调与导出
python -B src/build_office_corpus.py
python -B src/train_office.py --epochs 2 --batch 8 --replay-general 171
python -B src/export4b.py --merged tmp/merged4b_office_bf16 --adapter exports/oxygen4b_office/adapter
python -B cache/llama_src/convert_hf_to_gguf.py tmp/merged4b_office_bf16 \
  --outfile exports/oxygen4b_office/gguf/oxygen-4b-office-f16.gguf --outtype f16
F:/AI/llama.cpp/bin/llama-quantize.exe exports/oxygen4b_office/gguf/oxygen-4b-office-f16.gguf \
  exports/oxygen4b_office/gguf/oxygen-4b-office-Q8_0.gguf Q8_0
# 6. 启动 Web Agent (默认 http://127.0.0.1:8765)
cd .. && chat.bat
```

资源限制器 `src/limited.py` 使用 Windows Job Object 将进程树提交内存限制在 32 GB，并在整机内存达到 31 GB 或项目目录达到 80 GB 时终止任务。4B 训练与导出阶段因主机基线内存较高，采用直接运行并人工监控内存/显存；作业提交内存观测峰值约 21.4 GB，显存峰值 4.3 GB，项目磁盘占用约 32 GB，均低于 32 GB 内存与 100 GB 磁盘上限。v1 的 1.7B 训练与评测全部经 `limited.py` 运行，记录在 `workspace/logs/resources.jsonl`。
