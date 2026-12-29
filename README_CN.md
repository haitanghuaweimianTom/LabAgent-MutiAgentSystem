# MathModel-MutiAgentSystem

> **从想法到论文，一步到位。**  
> 多智能体协作系统，自动生成学术论文 —— 数学建模竞赛、课程作业、科研论文，全覆盖。

[![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/Tests-68%20passed-brightgreen.svg)](tests/)

---

## 为什么要做这个？

写论文太慢？建模太累？代码跑不通？

**我们做了一个系统，把「想法 → 论文」的周期从几天压缩到几分钟。**

输入一个问题描述，系统自动完成：
- 📚 文献调研（真实 arXiv 论文，不是编的）
- 📐 数学建模（自动选择算法）
- 💻 代码生成 + 执行（沙箱隔离，自动修 bug）
- 📝 论文写作（LaTeX 排版，专业格式）
- 🔍 同行评审（4 维度打分，自动修订）
- 📊 图表生成（Nature 风格配色）

---

## 核心亮点

### 🎯 三层保障，杜绝三大痛点

| 痛点 | 解决方案 | 实现 |
|------|---------|------|
| **排版乱码** | LaTeX 智能转义 | 数学模式保护、CJK 支持、格式验证 |
| **参考文献造假** | 多层验证 | arXiv API 校验 + 标题匹配 + 引用去重 |
| **想法重复** | 历史指纹 | Jaccard 相似度检测，>70% 自动拦截 |

### 🛡️ 代码沙箱，安全执行

```
生成代码 → AST 审计（检测硬编码） → 自动安装依赖 → 沙箱执行 → 失败自动修复
    ↓              ↓                    ↓              ↓            ↓
 LLM 生成      拒绝 accuracy=0.95    pip install     隔离环境    LLM 重写代码
```

- **AST 审计**：检测硬编码指标、input() 调用、语法错误
- **依赖自愈**：检测缺失包，自动 pip install（复用 conda 环境）
- **自动修复**：执行失败时，LLM 分析错误并重写代码（最多 2 次）

### 🤖 多模型辩论，不是一个人说了算

```
研究方向 → Practical（实用性） ─┐
         → Rigor（严谨性）   ─┼→ 结构化综合 → 最终决策
         → Narrative（叙事性）─┘
```

参考 MSc counsel 协议，3 个角色从不同角度评估方案，避免单一模型盲区。

### 📊 质量门禁，步步把关

| 阶段 | 门禁规则 | 不通过处理 |
|------|---------|-----------|
| 文献调研 | ≥3 真实引用、≥200 字内容 | 警告 |
| 建模 | ≥1 子问题、≥3 符号 | 警告 |
| 代码 | 语法有效、≥10 行、有 print | 自动修复 |
| 写作 | ≥3 章节、≥100 字摘要、≥5 引用 | 警告 |
| 评审 | ≥2.0 分 | 自动修订（最多 2 轮） |

---

## 支持 12 种模板

| 模板 | 场景 | 级别 |
|------|------|------|
| `math_modeling` | 数学建模竞赛（CUMCM/MCM） | — |
| `neurips_2024` | NeurIPS | **CCF-A** |
| `iclr_2024` | ICLR | **CCF-A** |
| `icml_2024` | ICML | **CCF-A** |
| `aaai_2024` | AAAI | **CCF-A** |
| `acm_sigconf` | ACM 会议 | **CCF-A** |
| `ieee_conference` | IEEE 会议 | **CCF-A** |
| `springer_lncs` | Springer LNCS | CCF-B |
| `research_survey` | 综述论文 | — |
| `coursework` | 课程作业 | — |
| `financial_analysis` | 金融分析报告 | — |
| `presentation` | 演示文稿 | — |

**每个模板都有：**
- 风格指南（SKILL.md）
- 真实参考文献池（references.md）
- 检查清单（checklist）

---


### 证据驱动的全链路论文流水线（`labagent-run`）

插件化运行器把「研究问题 → 真实实验 → 论文 → 可编译 PDF」完整打通。论文中的全部数值均来自子进程真实输出，参考文献来自 arXiv 实时检索结果。

```bash
# 离线冒烟（确定性 mock，无需 API Key）
python scripts/labagent_run.py --profile full --provider mock \
  --problem "城市共享单车潮汐调度：多目标优化与强化学习"

# 接入任意 OpenAI 兼容端点
export LABAGENT_LLM_BASE="https://your-endpoint/v1"
export LABAGENT_LLM_KEY="..."
export LABAGENT_LLM_MODEL="..."
python scripts/labagent_run.py --profile full --provider auto \
  --problem "你的研究问题"

# 断点续跑 / 环境预检
python scripts/labagent_run.py --resume <run_id> --problem "..."
python scripts/labagent_ctl.py doctor
```

链路闭环：

1. **文献**：arXiv 检索真实论文，支撑缺口分析与参考文献。
2. **方向 tournament**：3 个候选方向按新颖性、可行性、影响力打分择优。
3. **建模与代码**：输出数学形式化与可独立执行的 Python 脚本。
4. **实验与自愈**：子进程真实执行；报错或缺失指标时把 stderr 回灌 LLM，最多 2 轮修正。
5. **统计显著性**：3 个随机种子重复实验，输出 mean ± std 与 95% t 置信区间。
6. **消融实验**：生成并真实运行组件消融变体，形成对比表。
7. **自审与自修**：ICLR 风格 4 维评审；均分低于 3 时按审稿意见重写代码与论文并重审（最多 2 轮）。
8. **组装与排版**：按会议论文结构组装正文、结果表、消融表、统计表与真实参考文献，转换为 ctexart LaTeX 并调用 `xelatex` 编译 PDF。

产物目录（`outputs/<run_id>/`）：

```
paper.md                        # 组装后的论文正文
latex/<run_id>.tex / .pdf       # LaTeX 源与编译后的 PDF
run_report.md                   # 管线指标、阶段时间线、证据审计
evidence/experiment_*.json      # 每次实验的 stdout/stderr/代码
analysis/metrics_table.json     # 指标汇总
ablations/                      # 消融提议与执行结果
directions/                     # 研究方向 tournament
reviews/                        # 各轮自审结果
runtime/                        # manifest、checkpoint、trace、run_report.json
```

## 快速开始

### 安装

```bash
git clone https://github.com/haitanghuaweimianTom/LabAgent-MutiAgentSystem.git
cd MathModel-MutiAgentSystem
pip install -r requirements.txt
```

### 配置

```bash
cp .env.example .env
# 编辑 .env，填入 MiniMax API Key
```

### 运行

```bash
# 一行命令生成论文
python scripts/generate_paper.py \
  --template math_modeling \
  --problem "求解某物流网络的最优路径" \
  --project-name logistics_optimization \
  --output-dir ./outputs
```

### 4. 打开 Web UI

访问 http://localhost:3000

1. 进入 **设置** 页 → 添加 LLM Provider → 设为默认
2. 进入 **任务执行** 页 → 选择模板 → 输入问题描述 → 提交
3. 实时查看任务进度
4. 完成后进入 **PDF** 页 → 生成 Camera-Ready → 下载 ZIP

---

## 功能特性

### 论文模板（8 个内置 + 可扩展）

| 模板 | 用途 | 级别 |
|------|------|------|
| `math_modeling` | 数学建模竞赛（CUMCM） | — |
| `neurips_2024` | NeurIPS 2024 | **CCF-A** |
| `acm_sigconf` | ACM SIG Conference | **CCF-A** |
| `ieee_conference` | IEEE Conference | **CCF-A** |
| `springer_lncs` | Springer LNCS | CCF-B |
| `research_survey` | 文献综述/调研报告 | — |
| `coursework` | 课程作业 | — |
| `financial_analysis` | 金融分析报告 | — |

新增模板：将 JSON + `.cls/.sty` 文件放入 `backend/app/core/paper_templates/templates/`。

### Agent 团队（15 个 Agent）

| Agent | 角色 | 核心能力 |
|-------|------|---------|
| analyzer | 分析师 | 问题分解、类型识别 |
| data | 数据分析师 | 文件解析、特征提取 |
| research | 研究员 | arXiv + Semantic Scholar 搜索 |
| innovation | 创新发现专家 | 研究空白识别 |
| modeler | 建模师 | 数学建模 |
| algorithm_engineer | 算法工程师 | CCF-A 算法设计 |
| financial_analyst | 金融分析师 | 金融建模、风险分析 |
| solver | 求解器 | 真实代码执行、自动修复 |
| writer | 写作专家 | 逐章 LaTeX 生成 |
| peer_review | 审稿人 | 4 维评分 + 可复现性检查 |
| experimentation | 实验设计专家 | 实验设计 + 自动迭代 |
| summary | 总结专家 | 任务总结 + 经验提取 |
| debugger | 调试专家 | 智能错误分析 |
| compliance | 合规审查 | 金融报告合规检查 |
| coordinator | 协调者 | 工作流编排 |

### 零幻觉架构

```
outputs/logistics_optimization/
├── paper.pdf           # 编译后的 PDF
├── paper.md            # Markdown 源
├── paper.tex           # LaTeX 源
├── code/model.py       # 可执行代码
├── figures/            # 图表
├── peer_review.md      # 同行评审
├── guarantee_report.md # 输出保障报告
├── references.bib      # 参考文献
└── README.md           # 项目说明
```

---

## 架构设计

```
┌─────────────────────────────────────────────────────────────────┐
│                        Pipeline 7 步                            │
├─────────────────────────────────────────────────────────────────┤
│  Step 1: 文献调研 ──→ Step 1b: 多模型辩论                       │
│      ↓                                                         │
│  Step 2: 数学建模 ──→ 质量门禁                                  │
│      ↓                                                         │
│  Step 3: 代码生成 ──→ AST 审计 ──→ 沙箱执行 ──→ 自动修复        │
│      ↓                                                         │
│  Step 4: 论文写作 ──→ 反模式检测                                │
│      ↓                                                         │
│  Step 5: 同行评审 ──→ 评分低时自动修订                           │
│      ↓                                                         │
│  Step 6: PDF 编译 ──→ 图表生成                                  │
│      ↓                                                         │
│  Step 7: 输出保障 ──→ 排版/引用/Idea 三重检查                    │
└─────────────────────────────────────────────────────────────────┘
```

### 核心模块

| 模块 | 文件 | 功能 |
|------|------|------|
| Pipeline | `scripts/generate_paper.py` | 7 步主流程 |
| 沙箱 | `scripts/sandbox_and_gates.py` | 代码执行 + 质量门禁 + 多模型辩论 |
| 保障 | `scripts/output_guarantee.py` | 排版/引用/Idea 三重检查 |
| 知识库 | `src/knowledge/template_skills/` | 12 模板 skill + 真实文献池 |

---

## 测试

```bash
# 运行全部测试
python -m pytest tests/ -v

# 运行特定测试
python -m pytest tests/test_sandbox_and_gates.py -v
python -m pytest tests/test_output_guarantee.py -v
```

**68 个测试，全部通过。**

---

## 技术栈

- **LLM**: MiniMax-M3（500K 上下文 / 512K 推理）
- **代码执行**: Python subprocess + AST 审计
- **图表**: Matplotlib（Nature 风格配色）
- **排版**: LaTeX + xelatex（支持 CJK）
- **文献**: arXiv API + CrossRef 验证

---

## 贡献

欢迎提交 Issue 和 Pull Request！

1. Fork 本仓库
2. 创建特性分支 (`git checkout -b feature/amazing-feature`)
3. 提交更改 (`git commit -m 'Add amazing feature'`)
4. 推送到分支 (`git push origin feature/amazing-feature`)
5. 创建 Pull Request

---

## 致谢

本项目参考了以下开源项目的设计：
- [MAARS](https://github.com/dozybot001/MAARS) - 多智能体研究系统
- [PoggioAI/MSc](https://github.com/PoggioAI/PoggioAI_MSc) - 多模型 counsel 协议
- [math_model](https://github.com/Linference/math_model) - 反模式检测设计
- [MARS](https://github.com/HarryYangthu/MARS-Multi-Agent-Research-System) - 质量门禁设计

---

## 会议论文模板

管线支持 `--template` 参数把最终论文输出为官方会议样式；样式文件随仓库
放在 `templates/styles/`，编译前自动复制到 `.tex` 旁边。

```bash
python scripts/labagent_run.py --profile quick --template iclr2026 --problem "你的问题"
```

| 模板 | 随包样式文件 | 语言 |
| --- | --- | --- |
| `generic-cn`（默认） | — | 中文（ctexart） |
| `iclr2026` | iclr2026_conference.sty、fancyhdr.sty、natbib.sty | 英文 |
| `neurips2026` | neurips_2026.sty | 英文 |
| `acl` | acl.sty | 英文 |

英文模板同时切换论文组装的节标题为英文（见
`labagent_pipeline.paper_templates.SECTION_STRINGS`）。样式文件缺失时给出
编译警告，不做静默降级；新增模板只需在 `CONFERENCE_TEMPLATES` 加一项并把
官方 `.sty` 放入 `templates/styles/`。

测试：`tests/test_paper_templates.py`（注册表、导言区、双语组装、样式复制，
以及 xelatex 可用时的 ICLR 真实编译）。

---

## License

MIT License
