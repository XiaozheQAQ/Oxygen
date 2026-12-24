"""Build the office fine-tuning corpus for Oxygen with the local 4B teacher."""
import argparse
import concurrent.futures
import json
import os
import random
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data"
sys.path.insert(0, str(BASE / "src"))
sys.path.insert(0, str(BASE / "cache/vendor"))
from office_tools import OFFICE_SYS_PROMPT, parse_spec

CODE_SYS_PROMPT = (
    "你是 Oxygen 编码助手，擅长写出正确、完整、可直接运行的中文注释代码。\n"
    "回答原则:\n"
    "1. 先用一两句话说明思路，再给出完整代码，代码放在 Markdown 代码块中并标注语言。\n"
    "2. 代码要处理边界情况，变量命名清晰，必要时补充简短的使用示例。\n"
    "3. 不确定时说明假设，不要编造不存在的 API；不要声称已经执行或修改了用户文件。\n"
    "4. 只输出文字和代码，不执行任何系统或文件操作。"
)


def seeds():
    docx = [
        "请生成一份市场部2026年第四季度工作总结，包含工作概述、主要成果、存在问题和下季度计划。",
        "请生成一份公司年度消防安全培训通知，包含培训时间、地点、参加人员、培训内容和注意事项。",
        "请生成一份项目启动会议纪要，项目名称为智慧校园升级，包含会议信息、讨论要点和行动项。",
        "请生成一份新员工入职培训方案，包含培训目标、课程安排、考核方式和注意事项。",
        "请生成一份产品需求说明书大纲，产品为面向中小企业的在线报销系统，包含背景、目标、功能清单和验收标准。",
        "请生成一份软件开发项目周报，包含本周进展、风险问题、下周计划和需要协调的事项。",
        "请生成一份办公室节能管理制度，包含用电、用水、空调、打印和检查要求。",
        "请生成一份面向客户的系统升级通知函，说明升级时间、影响范围、注意事项和联系方式。",
        "请生成一份校园读书节活动策划方案，包含活动主题、时间地点、活动流程、分工和预算。",
        "请生成一份员工绩效考核办法说明，包含考核原则、指标、周期、等级和申诉流程。",
        "请生成一份数据分析师岗位招聘启事，包含岗位职责、任职要求、福利待遇和应聘方式。",
        "请生成一份年度部门预算申请报告，包含预算背景、主要支出项目、资金用途和预期成效。",
        "请生成一份客户满意度调研实施方案，包含调研目的、对象、方法、问卷框架和分析计划。",
        "请生成一份安全生产检查整改报告，包含检查情况、发现的问题、整改措施和完成时限。",
        "请生成一份公司内部知识分享会通知，主题为高效使用办公软件。",
        "请生成一份 IT 设备采购申请报告，包含采购原因、设备清单、预算和效益分析。",
        "请生成一份客服团队服务规范，包含服务用语、响应时限、投诉处理和质检标准。",
        "请生成一份校园运动会志愿者工作方案，包含岗位设置、人员安排、培训要求和应急预案。",
        "请生成一份软件项目风险管理计划，包含风险分类、评估方法、应对策略和责任人。",
        "请生成一份企业数据安全管理制度，包含数据分类、访问控制、备份恢复和违规处理。",
        "请生成一份研发团队代码评审规范，包含评审范围、流程、检查清单和记录要求。",
        "请生成一份市场推广活动复盘报告，活动主题为暑期学生优惠，包含目标、执行、数据和改进建议。",
        "请生成一份新办公楼搬迁实施计划，包含搬迁范围、时间安排、部门顺序和注意事项。",
        "请生成一份员工年度培训需求调查通知，包含调查目的、对象、方式和截止时间。",
        "请生成一份科研项目结题报告大纲，主题为城市交通流量预测，包含研究背景、方法、成果和展望。",
        "请生成一份电商店铺双十二促销活动方案，包含活动目标、玩法、预算和风险控制。",
        "请生成一份公司合同管理制度说明，包含审批流程、归档要求、用印管理和监督检查。",
        "请生成一份新系统上线切换方案，包含切换步骤、人员分工、验证清单和回滚预案。",
        "请生成一份大学生职业规划讲座策划方案，包含讲座主题、嘉宾、流程和宣传方式。",
        "请生成一份财务报销流程说明，包含报销范围、所需材料、审批环节和常见问题。",
        "请生成一份远程办公管理办法，包含适用范围、考勤要求、设备管理和信息安全。",
        "请生成一份供应商年度评估报告，包含交付、质量、价格、服务和改进建议。",
        "请生成一份社区垃圾分类宣传方案，包含宣传目标、活动形式、物料清单和效果评估。",
        "请生成一份项目验收报告，项目为办公自动化平台，包含验收范围、测试结果、问题和结论。",
        "请生成一份部门月度经营分析报告，包含收入、成本、利润、同比环比和行动建议。",
    ]
    pptx = [
        "请生成一份公司新产品发布会 PPT，产品为智能会议纪要助手，面向企业客户。",
        "请生成一份2026年销售团队季度复盘 PPT，包含业绩完成、亮点、问题和下季度策略。",
        "请生成一份新员工入职指南 PPT，面向刚加入公司的应届毕业生。",
        "请生成一份年度个人工作总结 PPT，岗位为产品经理。",
        "请生成一份客户提案 PPT，主题为智慧园区数字化解决方案。",
        "请生成一份项目进度汇报 PPT，项目为医院预约系统改造。",
        "请生成一份机器学习入门培训课件 PPT，面向非技术部门同事。",
        "请生成一份公司品牌升级方案 PPT，包含现状、目标、视觉和传播计划。",
        "请生成一份校园招聘宣讲会 PPT，公司为一家新能源科技企业。",
        "请生成一份网络安全意识培训 PPT，面向全体员工。",
        "请生成一份新产品市场推广方案 PPT，产品为便携式咖啡机。",
        "请生成一份团队建设活动策划 PPT，活动为两天一夜露营。",
        "请生成一份公司年度财务分析报告 PPT，面向管理层。",
        "请生成一份毕业生论文答辩 PPT，课题为基于深度学习的图像识别研究。",
        "请生成一份创业项目路演 PPT，项目为社区共享厨房。",
        "请生成一份项目管理流程培训 PPT，面向新晋项目经理。",
        "请生成一份企业数字化转型规划 PPT，面向公司中高层。",
        "请生成一份客服质量提升方案 PPT，包含现状数据、问题分析和改进举措。",
        "请生成一份高效时间管理培训 PPT，面向职场新人。",
        "请生成一份公司安全生产月活动汇报 PPT。",
        "请生成一份新能源汽车行业分析 PPT，包含市场规模、竞争格局和趋势。",
        "请生成一份电商直播运营复盘 PPT，包含场次数据、用户反馈和优化方向。",
        "请生成一份软件测试流程培训 PPT，面向研发团队。",
        "请生成一份医院智慧服务建设方案 PPT，面向院方领导。",
        "请生成一份公司 ESG 报告汇报 PPT，包含环境、社会和治理三部分。",
        "请生成一份读书分享会 PPT，分享书籍为人类简史。",
        "请生成一份产品设计评审 PPT，产品为面向老年人的健康管理应用。",
        "请生成一份年度供应商大会 PPT，主题为合作共赢。",
        "请生成一份大学生创新创业大赛项目介绍 PPT，项目为智能垃圾分类箱。",
        "请生成一份办公室信息安全检查汇报 PPT。",
        "请生成一份远程团队管理经验分享 PPT，面向部门主管。",
        "请生成一份公司企业文化介绍 PPT，面向新员工。",
        "请生成一份项目复盘 PPT，项目为校园二手交易平台开发。",
        "请生成一份个人竞聘部门主管的述职 PPT。",
        "请生成一份行业趋势分享 PPT，主题为人工智能在办公场景的应用。",
    ]
    xlsx = [
        "请生成一份公司差旅费用报销台账 Excel，包含日期、申请人、部门、事由、交通费、住宿费、合计和审批状态。",
        "请生成一份2026年12月销售业绩统计表 Excel，包含销售员、区域、目标额、实际完成额、完成率和排名。",
        "请生成一份项目任务排期表 Excel，包含任务名称、负责人、开始日期、结束日期、进度和状态。",
        "请生成一份部门年度预算表 Excel，包含科目、上年度实际、本年度预算、说明和审批人。",
        "请生成一份仓库库存盘点表 Excel，包含商品编号、名称、规格、期初数量、入库、出库、结存和盘点结果。",
        "请生成一份员工考勤统计表 Excel，包含姓名、部门、出勤天数、迟到次数、请假天数、加班时长和备注。",
        "请生成一份学生期末成绩表 Excel，包含学号、姓名、语文、数学、英语、总分、平均分和等级。",
        "请生成一份客户跟进记录表 Excel，包含客户名称、联系人、电话、需求、跟进阶段、下次跟进日期和负责人。",
        "请生成一份公司固定资产台账 Excel，包含资产编号、名称、类别、购买日期、原值、使用部门、保管人和状态。",
        "请生成一份活动费用明细表 Excel，包含项目、单价、数量、金额、支付方式、经办人和备注。",
        "请生成一份招聘进度跟踪表 Excel，包含岗位、候选人、面试轮次、面试结果、期望薪资和跟进状态。",
        "请生成一份供应商报价对比表 Excel，包含供应商、单价、交期、质保期、付款方式和综合评分。",
        "请生成一份个人月度收支记账表 Excel，包含日期、类别、收入、支出、结余和备注。",
        "请生成一份项目风险登记表 Excel，包含风险描述、概率、影响程度、风险等级、应对措施和责任人。",
        "请生成一份课程安排表 Excel，包含星期、时间段、课程名称、教室、教师和备注。",
        "请生成一份员工培训签到表 Excel，包含姓名、部门、岗位、签到时间、是否完成考核和备注。",
        "请生成一份办公用品领用登记表 Excel，包含日期、物品名称、规格、领用数量、领用人、部门和用途。",
        "请生成一份设备维修记录表 Excel，包含报修日期、设备名称、故障描述、维修人、完成日期和费用。",
        "请生成一份年度培训计划表 Excel，包含培训主题、对象、计划月份、讲师、课时和考核方式。",
        "请生成一份销售提成计算表 Excel，包含销售员、销售额、提成比例、提成金额、奖金和合计。",
        "请生成一份项目工时统计表 Excel，包含日期、成员、项目、任务、工时和备注。",
        "请生成一份客户满意度调查结果汇总表 Excel，包含题目、非常满意、满意、一般、不满意人数和满意度。",
        "请生成一份公司合同台账 Excel，包含合同编号、合同名称、对方单位、签订日期、金额、到期日和状态。",
        "请生成一份网站内容更新计划表 Excel，包含页面、更新内容、负责人、计划日期和审核状态。",
        "请生成一份研发缺陷跟踪表 Excel，包含缺陷编号、模块、描述、严重程度、负责人、状态和发现日期。",
        "请生成一份公司车辆使用登记表 Excel，包含日期、车牌号、驾驶人、事由、起止里程和归还时间。",
        "请生成一份部门团建预算明细表 Excel，包含项目、数量、单价、小计、备注和合计。",
        "请生成一份门店每日营业报表 Excel，包含日期、客流量、营业额、客单价、退货额和备注。",
        "请生成一份员工生日福利发放表 Excel，包含姓名、部门、生日、福利标准、发放日期和签收状态。",
        "请生成一份论文实验数据记录表 Excel，包含实验编号、参数设置、准确率、召回率、F1 和耗时。",
        "请生成一份公司档案归档清单 Excel，包含档案编号、档案名称、类别、归档日期、保管期限和保管位置。",
        "请生成一份线上活动报名统计表 Excel，包含姓名、联系方式、单位、报名时间、参与场次和签到状态。",
        "请生成一份年度节能降耗统计表 Excel，包含月份、用电量、用水量、费用、同比变化和备注。",
        "请生成一份软件版本发布清单 Excel，包含版本号、发布日期、更新内容、负责人、测试状态和回滚方案。",
        "请生成一份员工建议汇总表 Excel，包含建议编号、提出人、建议内容、采纳情况、落实部门和反馈。",
    ]
    qa = [
        "做PPT时怎样安排每页的内容和文字量比较合适？",
        "写工作总结时如何避免流水账？",
        "Excel 里常用的求和与条件统计函数有哪些，分别适合什么场景？",
        "Word 长文档排版有哪些实用技巧？",
        "做工作汇报时如何突出关键结论？",
        "会议纪要应该包含哪些内容才完整？",
        "怎样设计一份清晰易读的 Excel 报表？",
        "写项目方案时如何拆分目标、措施和里程碑？",
        "制作培训课件时如何控制内容深度？",
        "Excel 数据透视表适合解决什么问题？",
        "如何给领导写一封简洁的请示邮件？",
        "做年度总结时如何量化自己的工作成果？",
        "Word 里的样式和目录功能有什么用？",
        "如何避免做出的 PPT 显得杂乱？",
        "表格数据太多时怎样呈现更清楚？",
        "写通知类文档要注意哪些要素？",
        "项目复盘应该围绕哪些问题展开？",
        "怎样让文档结构更有逻辑？",
        "Excel 中如何检查重复数据和空值？",
        "给客户做方案汇报时要注意什么？",
    ]
    md = [
        "请生成一份 Python 学习笔记 Markdown，包含基础语法、函数、类和练习题。",
        "请生成一份项目 README Markdown，包含项目简介、安装、使用、目录结构和常见问题。",
        "请生成一份会议纪要 Markdown，包含会议信息、议题、结论和待办事项。",
        "请生成一份接口文档 Markdown，包含接口说明、参数表、返回示例和错误码。",
        "请生成一份本周待办清单 Markdown，按优先级分组并给出截止时间。",
        "请生成一份读书笔记 Markdown，包含核心观点、摘录、思考和行动项。",
        "请生成一份周末旅行计划 Markdown，包含行程、预算、物品清单和注意事项。",
        "请生成一份版本变更日志 Markdown，包含新增、修复、变更和升级说明。",
        "请生成一份面试准备笔记 Markdown，包含高频问题、回答思路和练习计划。",
        "请生成一份课程大纲 Markdown，包含学习目标、章节安排、作业和考核方式。",
    ]
    html = [
        "请生成一个产品介绍单页 HTML，包含标题、卖点、截图占位说明、价格和行动按钮。",
        "请生成一个活动报名页 HTML，包含活动介绍、时间地点、报名表单和注意事项。",
        "请生成一个个人简历页 HTML，包含个人信息、技能、项目经历和联系方式。",
        "请生成一个数据报告页 HTML，包含摘要、指标卡片、表格和结论。",
        "请生成一个课程介绍页 HTML，包含课程大纲、适合人群、讲师介绍和报名方式。",
        "请生成一个餐厅菜单页 HTML，包含分类、菜品、价格和营业信息。",
        "请生成一个公司公告页 HTML，包含公告标题、正文、发布日期和联系方式。",
        "请生成一个技术教程页 HTML，包含步骤说明、代码块和常见问题。",
    ]
    zip = [
        "请生成一个项目资料包 zip，包含 README.md、接口说明.md 和一个简单的 index.html。",
        "请生成一个活动资料包 zip，包含活动方案.md、报名表.csv 和活动页面.html。",
        "请生成一个课程资料包 zip，包含课程大纲.md、作业说明.md 和示例页面.html。",
        "请生成一个产品资料包 zip，包含产品介绍.md、常见问题.md 和宣传页面.html。",
        "请生成一个报告附件包 zip，包含分析报告.md、数据说明.md 和结论页面.html。",
        "请生成一个网站原型包 zip，包含 index.html、about.html 和说明.md。",
    ]
    code = [
        "用 Python 写一个函数，统计字符串中每个单词出现的次数并按次数排序。",
        "用 Python 读取 CSV 并按某一列分组求和，输出结果到新的 CSV。",
        "用 Python 实现二分查找，并给出找不到目标时的返回值。",
        "用 Python 写一个简单的日志记录器，支持文件轮转。",
        "用 Python 写一个装饰器，记录函数执行耗时。",
        "用 JavaScript 写一个防抖函数，并说明使用场景。",
        "用 JavaScript 实现数组去重并保持原有顺序。",
        "用 JavaScript 写一个简单的表单校验函数，检查邮箱和手机号。",
        "用 HTML 和 CSS 写一个响应式导航栏。",
        "用 SQL 查询每个部门工资最高的前三名员工。",
        "用 SQL 统计每天新增订单数和支付转化率。",
        "用 Excel 公式统计满足多个条件的销售额，并给出公式说明。",
        "用 Excel 公式找出重复数据并标记。",
        "用 Bash 写一个脚本，统计目录中各类文件的数量。",
        "用 Bash 写一个带超时的命令执行函数。",
        "用 Python 写一个爬虫解析 HTML 表格的示例，注意遵守网站规则。",
        "用 Python 写一个单元测试示例，测试一个计算折扣的函数。",
        "用 Python 写一个简单的命令行待办事项程序，支持添加、列出和完成。",
        "用 Python 实现 LRU 缓存，并说明时间复杂度。",
        "用 Python 写一个线程安全的计数器。",
        "用 JavaScript 写一个 Promise 重试函数，支持最大次数和延迟。",
        "用 JavaScript 实现深拷贝，并处理循环引用。",
        "用 CSS 实现一个居中卡片布局，兼容移动端。",
        "用 SQL 写一个连续登录三天的用户查询。",
        "用 Python 把 JSON 转换为 Excel 表格的示例。",
        "用 Python 写一个简单的 CSV 数据清洗脚本，处理空值和重复行。",
        "用 Python 写一个带参数的命令行脚本。",
        "用 Python 实现斐波那契数列的迭代版本并说明复杂度。",
        "用 JavaScript 写一个节流函数并和防抖做对比。",
        "用 Python 写一个从 URL 提取域名的小函数并处理异常。",
    ]
    rows = []
    for i, p in enumerate(docx):
        rows.append(dict(group="docx", expected="docx", user=p))
    for i, p in enumerate(pptx):
        rows.append(dict(group="pptx", expected="pptx", user=p))
    for i, p in enumerate(xlsx):
        rows.append(dict(group="xlsx", expected="xlsx", user=p))
    for i, p in enumerate(md):
        rows.append(dict(group="md", expected="md", user=p))
    for i, p in enumerate(html):
        rows.append(dict(group="html", expected="html", user=p))
    for i, p in enumerate(zip):
        rows.append(dict(group="zip", expected="zip", user=p))
    for i, p in enumerate(code):
        rows.append(dict(group="code", expected="code", user=p))
    for i, p in enumerate(qa):
        rows.append(dict(group="qa", expected="text", user=p))
    for r in rows:
        r["sys"] = CODE_SYS_PROMPT if r["group"] == "code" else OFFICE_SYS_PROMPT
    for i, r in enumerate(rows):
        r["i"] = i
    return rows


def run(args):
    rows = seeds()
    out_path = DATA / "office_all.jsonl"
    existing = {}
    if out_path.exists():
        for line in out_path.read_text(encoding="utf8").splitlines():
            if line.strip():
                it = json.loads(line)
                idx = it.get("i")
                # Seed indices shift when the seed list changes; never reuse a
                # cached reply that belongs to another prompt or expected type.
                if idx in range(len(rows)) and it.get("user") == rows[idx]["user"] \
                        and it.get("group") == rows[idx]["group"] \
                        and it.get("expected") == rows[idx]["expected"]:
                    existing[idx] = it
    todo = [r for r in rows if r["i"] not in existing]
    if todo:
        key = secrets.token_hex(24)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"

        def call(endpoint, payload=None):
            req = urllib.request.Request(url + endpoint, None if payload is None else json.dumps(payload).encode(),
                                         headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=420) as f:
                return json.load(f)

        def sample(item):
            messages = [dict(role="system", content=item.get("sys") or OFFICE_SYS_PROMPT), dict(role="user", content=item["user"])]
            body = dict(messages=messages, temperature=0.35, top_p=0.9, seed=2000 + item["i"],
                        max_tokens=args.max_tokens, stream=False)
            try:
                c = call("/v1/chat/completions", body)["choices"][0]
                reply = (c["message"]["content"] or "").strip()
                finish = c.get("finish_reason")
            except Exception as exc:
                reply, finish = "", str(exc)
            ok = False
            norm_type = None
            err = None
            try:
                if finish == "stop" and reply:
                    if item["expected"] in ("text", "code"):
                        if not reply.lstrip().startswith("{") and 30 <= len(reply) <= 6000:
                            ok = True
                            norm_type = "text"
                    else:
                        spec = parse_spec(reply, allowed_type=item["expected"])
                        norm_type = spec["type"]
                        ok = True
            except Exception as exc:
                err = str(exc)
            return dict(i=item["i"], group=item["group"], user=item["user"], expected=item["expected"],
                        reply=reply if ok else None, raw_reply=reply, ok_type=norm_type, err=err)

        model = BASE / "models/teacher/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
        (BASE / "logs").mkdir(exist_ok=True)
        with (BASE / "logs/teacher_office.log").open("wb") as log:
            server = subprocess.Popen([args.server, "-m", str(model), "--host", "127.0.0.1", "--port", str(port),
                                       "--no-webui", "--api-key", key, "-ngl", "99", "-c", "20480", "-np", "8", "-t", "6"],
                                      stdout=log, stderr=subprocess.STDOUT,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                for _ in range(240):
                    if server.poll() is not None:
                        raise RuntimeError("teacher failed, see logs/teacher_office.log")
                    try:
                        if call("/health")["status"] == "ok":
                            break
                    except OSError:
                        pass
                    time.sleep(0.5)
                else:
                    raise TimeoutError("teacher not ready")
                with out_path.open("a", encoding="utf8") as f, concurrent.futures.ThreadPoolExecutor(8) as pool:
                    for j, item in enumerate(pool.map(sample, todo), 1):
                        f.write(json.dumps(item, ensure_ascii=False) + "\n")
                        f.flush()
                        existing[item["i"]] = item
                        if j % 8 == 0:
                            print("generated", j, "/", len(todo), flush=True)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=20)
                except Exception:
                    server.kill()

    accepted = [existing[i] for i in range(len(rows)) if existing.get(i, {}).get("reply")]
    rejected = [existing[i] for i in range(len(rows)) if not existing.get(i, {}).get("reply")]
    print("accepted", len(accepted), "rejected", len(rejected), flush=True)
    print("groups", Counter(r["group"] for r in accepted), flush=True)
    if rejected:
        print("reject samples", [(r["group"], (r.get("err") or "")[:80], (r.get("raw_reply") or "")[:80]) for r in rejected[:8]])
    rng = random.Random(4242)
    by_group = {}
    for r in accepted:
        by_group.setdefault(r["group"], []).append(r)
    train, dev = [], []
    for g, items in by_group.items():
        items = sorted(items, key=lambda x: x["i"])
        rng.shuffle(items)
        n_dev = max(2, int(len(items) * 0.15))
        dev.extend(items[:n_dev])
        train.extend(items[n_dev:])
    for name, items in (("office_train", train), ("office_dev", dev)):
        with (DATA / f"{name}.jsonl").open("w", encoding="utf8") as f:
            for r in sorted(items, key=lambda x: x["i"]):
                f.write(json.dumps(dict(user=r["user"], assistant=r["reply"], group=r["group"],
                                        expected=r["expected"], sys=r.get("sys")), ensure_ascii=False) + "\n")
    print("train", len(train), "dev", len(dev), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default=os.environ.get("LLAMA_SERVER", r"F:\AI\llama.cpp\bin\llama-server.exe"))
    ap.add_argument("--max-tokens", type=int, default=1600)
    run(ap.parse_args())
