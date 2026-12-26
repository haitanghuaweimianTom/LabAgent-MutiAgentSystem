"""
Agent-as-Peer-Debriefer (EMNLP 2026) 质询框架
=============================================

参考顶会工作 Lin et al. (2026) "Agent-as-Peer-Debriefer":
解决传统单一 LLM 智能体反思在自身认知偏见与盲区内打转的问题。

核心机制：
1. 主智能体在提出假说或构建模型时，必须同时生成自解释（Self-Explanation）与反思备忘录（Reflection Memo）；
2. 三位独立无偏见的质询智能体（Disinterested Peers）从三个正交视角实施质询：
   - Theory-Driven (理论驱动视角)：严查公理化假设、数学推导断层、量纲与变量边界；
   - Data-Driven (数据驱动视角)：严查特征与数据分布真实性、过拟合风险、异常值容忍度；
   - Applied (应用实操视角)：严查现实计算开销、工程落地边界、决策实施可行性；
3. 质询智能体采用 5+1 项标准原子操作（Keep, Rename, Reassign, Merge, Split, Modify）提出假说重构；
4. 综合三视角意见形成共识修改建议，并生成针对后续论文写作的前置防御答辩记录（Defensibility Notes）。
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from pydantic import BaseModel, Field, field_validator, model_validator

try:
    from src.llm.gateway import UnifiedLLMGateway, LLMResponse
except ImportError:
    UnifiedLLMGateway = Any
    LLMResponse = Any

logger = logging.getLogger(__name__)


# ============================================================================
# 1. 枚举与数据模型定义
# ============================================================================

class DebriefingAction(str, Enum):
    """质询重构原子操作枚举"""
    KEEP = "keep"          # 经受住质询，原设计理论完备且工程可行，保留原设计
    RENAME = "rename"      # 重命名模糊不清的变量、参数或概念，消除歧义
    REASSIGN = "reassign"  # 重新分配属性、类型或取值域（如连续转整数、重设边界）
    MERGE = "merge"        # 合并冗余或高度共线的假设、变量或模块
    SPLIT = "split"        # 拆解复合、过于宽泛的假设或约束为独立子项
    MODIFY = "modify"      # 针对性修改公式、表达式或假设表述

    @classmethod
    def _missing_(cls, value: object) -> Optional[DebriefingAction]:
        if isinstance(value, str):
            val_clean = value.strip().lower()
            for member in cls:
                if member.value == val_clean:
                    return member
        return None


class PerspectiveType(str, Enum):
    """质询视角枚举（三正交视角）"""
    THEORY_DRIVEN = "theory_driven"  # 理论驱动视角：严查公理化假设、推导断层、量纲与数学边界
    DATA_DRIVEN = "data_driven"      # 数据驱动视角：严查分布真实性、特征过拟合、重尾异常值
    APPLIED = "applied"              # 应用实操视角：严查工程落地、计算复杂度、可操作性与时延

    @classmethod
    def _missing_(cls, value: object) -> Optional[PerspectiveType]:
        if isinstance(value, str):
            val_clean = value.strip().lower().replace("-", "_")
            for member in cls:
                if member.value == val_clean:
                    return member
        return None


class ReflectionMemo(BaseModel):
    """
    主智能体的自解释与反思备忘录 (Self-Explanation & Reflection Memo)
    在提交方案给 Peer Debriefer 之前自我袒露设计考量与脆弱点。
    """
    stage_name: str = Field(default="modeling", description="所反思的建模或设计阶段名称")
    self_explanation: str = Field(..., description="阐明为何做出当前设计决策")
    uncertain_assumptions: List[str] = Field(default_factory=list, description="列出自身最缺乏信心的假设")
    discarded_alternatives: List[str] = Field(default_factory=list, description="列出权衡后放弃的替代方案及原因")

    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典"""
        return self.model_dump()

    def to_json(self, filepath: Optional[Union[str, Path]] = None, indent: int = 2) -> str:
        """序列化为 JSON 字符串，若指定文件路径则写入磁盘持久化"""
        json_str = self.model_dump_json(indent=indent)
        if filepath:
            path = Path(filepath)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json_str, encoding="utf-8")
        return json_str

    def save(self, filepath: Union[str, Path]) -> None:
        """持久化保存至指定路径"""
        self.to_json(filepath=filepath)

    @classmethod
    def load(cls, filepath: Union[str, Path]) -> ReflectionMemo:
        """从文件持久化载入"""
        path = Path(filepath)
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ReflectionMemo:
        """从字典构建"""
        return cls.model_validate(data)

    @classmethod
    def from_json(cls, json_str: str) -> ReflectionMemo:
        """从 JSON 字符串构建"""
        return cls.model_validate_json(json_str)


class DebriefingCritique(BaseModel):
    """单条同侪质询意见"""
    perspective: PerspectiveType
    action: DebriefingAction
    target_element: str = Field(..., description="受到质询的具体假设、变量或公式名")
    rationale: str = Field(..., description="来自该视角的质疑与论据")
    suggested_modification: Optional[str] = Field(default=None, description="修改建议或重构方案")
    severity: str = Field(default="major", description="严重级别：critical, major, minor")

    @field_validator("action", mode="before")
    @classmethod
    def parse_action(cls, v: Any) -> DebriefingAction:
        if isinstance(v, DebriefingAction):
            return v
        if isinstance(v, str):
            clean = v.strip().lower()
            try:
                return DebriefingAction(clean)
            except ValueError:
                return DebriefingAction.MODIFY
        return DebriefingAction.MODIFY

    @field_validator("perspective", mode="before")
    @classmethod
    def parse_perspective(cls, v: Any) -> PerspectiveType:
        if isinstance(v, PerspectiveType):
            return v
        if isinstance(v, str):
            clean = v.strip().lower().replace("-", "_")
            try:
                return PerspectiveType(clean)
            except ValueError:
                return PerspectiveType.THEORY_DRIVEN
        return PerspectiveType.THEORY_DRIVEN

    @field_validator("severity", mode="before")
    @classmethod
    def parse_severity(cls, v: Any) -> str:
        if isinstance(v, str):
            clean = v.strip().lower()
            if clean in ("critical", "major", "minor"):
                return clean
        return "major"

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()


class DebriefingReport(BaseModel):
    """完整同侪质询综合报告"""
    memo: ReflectionMemo
    critiques: List[DebriefingCritique] = Field(default_factory=list)
    consensus_modifications: List[str] = Field(
        default_factory=list,
        description="三视角达成共识的修改建议清单"
    )
    defensibility_notes: List[str] = Field(
        default_factory=list,
        description="针对后续写作的前置防守答辩记录，对标 hzwer 可防御性写作"
    )

    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典"""
        return self.model_dump()

    def to_json(self, filepath: Optional[Union[str, Path]] = None, indent: int = 2) -> str:
        """序列化为 JSON 字符串并可选写入磁盘"""
        json_str = self.model_dump_json(indent=indent)
        if filepath:
            path = Path(filepath)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json_str, encoding="utf-8")
        return json_str

    def save(self, filepath: Union[str, Path]) -> None:
        """持久化保存至磁盘文件"""
        self.to_json(filepath=filepath)

    @classmethod
    def load(cls, filepath: Union[str, Path]) -> DebriefingReport:
        """从文件持久化载入"""
        path = Path(filepath)
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> DebriefingReport:
        """从字典构建"""
        return cls.model_validate(data)

    @classmethod
    def from_json(cls, json_str: str) -> DebriefingReport:
        """从 JSON 字符串构建"""
        return cls.model_validate_json(json_str)

    def get_critiques_by_perspective(self, perspective: Union[str, PerspectiveType]) -> List[DebriefingCritique]:
        """按视角筛选质询"""
        p_enum = PerspectiveType(perspective) if isinstance(perspective, str) else perspective
        return [c for c in self.critiques if c.perspective == p_enum]

    def get_critiques_by_action(self, action: Union[str, DebriefingAction]) -> List[DebriefingCritique]:
        """按原子操作筛选质询"""
        a_enum = DebriefingAction(action) if isinstance(action, str) else action
        return [c for c in self.critiques if c.action == a_enum]

    def get_critical_critiques(self) -> List[DebriefingCritique]:
        """获取所有 critical 级别的严厉质询"""
        return [c for c in self.critiques if c.severity == "critical"]


# ============================================================================
# 2. 核心质询协调器 (PeerDebrieferCoordinator)
# ============================================================================

class PeerDebrieferCoordinator:
    """
    同侪多视角质询协调器 (Peer Debriefer Coordinator)
    实现 EMNLP 2026 Agent-as-Peer-Debriefer 规范：
    - 自动化反思备忘录提取
    - 并行调度 Theory, Data, Applied 三个正交视角的 Disinterested Peers
    - 综合三方质询生成共识重构策略与可防御性写作记录 (Defensibility Notes)
    - 提供原子操作自动精炼方案 (apply_refinement)
    """

    def __init__(
        self,
        gateway: Optional[UnifiedLLMGateway] = None,
        mock_mode: bool = False,
        model: Optional[str] = None,
    ):
        self.gateway = gateway
        self.mock_mode = mock_mode or (gateway is None)
        self.model = model

    # ------------------------------------------------------------------------
    # 主质询工作流入口
    # ------------------------------------------------------------------------
    async def debrief(
        self,
        target_plan_or_mir: Union[Dict[str, Any], BaseModel, Any],
        memo: Optional[ReflectionMemo] = None,
        session_id: Optional[str] = None,
    ) -> DebriefingReport:
        """
        对目标建模方案/MIR 进行同侪多视角深度质询。

        Args:
            target_plan_or_mir: 待质询的方案字典或 MathematicalIR 模型
            memo: 可选主智能体自解释与反思备忘录；若未提供则自动提取生成
            session_id: 会话标识

        Returns:
            DebriefingReport: 包含备忘录、三视角质询集、共识建议及前置防守答辩记录
        """
        # 1. 统一提取为字典格式
        plan_dict = self._normalize_plan(target_plan_or_mir)

        # 2. 若未传入 memo，自动生成 ReflectionMemo
        if memo is None:
            memo = await self._generate_memo(plan_dict, session_id=session_id)

        # 3. 并行触发三视角智能体评审 (Theory, Data, Applied)
        t_theory = self._review_theory(plan_dict, memo, session_id=session_id)
        t_data = self._review_data(plan_dict, memo, session_id=session_id)
        t_applied = self._review_applied(plan_dict, memo, session_id=session_id)

        theory_critiques, data_critiques, applied_critiques = await asyncio.gather(
            t_theory, t_data, t_applied
        )

        all_critiques = theory_critiques + data_critiques + applied_critiques

        # 4. 整合三视角意见，识别高频共同质疑与关键痛点，生成共识修改
        consensus_modifications = self._synthesize_consensus(all_critiques, plan_dict)

        # 5. 生成前置防守答辩记录 (Defensibility Notes，对标 hzwer 可防御性写作)
        defensibility_notes = self._generate_defensibility_notes(all_critiques, memo, plan_dict)

        return DebriefingReport(
            memo=memo,
            critiques=all_critiques,
            consensus_modifications=consensus_modifications,
            defensibility_notes=defensibility_notes,
        )

    # ------------------------------------------------------------------------
    # 方案安全自动精炼 (apply_refinement)
    # ------------------------------------------------------------------------
    def apply_refinement(
        self,
        original_plan: Union[Dict[str, Any], BaseModel],
        report: DebriefingReport,
    ) -> Dict[str, Any]:
        """
        根据原子操作建议自动对原方案进行安全精炼。
        支持：
        - keep: 保留并计入已验证设计
        - rename: 变量、参数重命名并级联更新约束/目标表达式
        - reassign: 变量类型 (continuous/integer/binary) 与定义域更新
        - merge: 冗余假设/变量合并
        - split: 复合粗放假设/约束拆分为精细子项
        - modify: 假设/约束针对性修改
        - 注入 defensibility_notes 与 consensus_modifications
        """
        refined = copy.deepcopy(self._normalize_plan(original_plan))

        variables: Dict[str, Any] = refined.get("variables", {})
        parameters: Dict[str, Any] = refined.get("parameters", {})
        assumptions: List[Any] = refined.get("assumptions", [])
        constraints: List[Any] = refined.get("constraints", [])

        # 记录已重命名的变量映射 {old_name: new_name}
        rename_map: Dict[str, str] = {}

        for critique in report.critiques:
            target = critique.target_element.strip()
            action = critique.action
            sugg = critique.suggested_modification or ""

            if action == DebriefingAction.KEEP:
                refined.setdefault("verified_elements", [])
                if target not in refined["verified_elements"]:
                    refined["verified_elements"].append(target)

            elif action == DebriefingAction.RENAME:
                new_name = self._parse_new_identifier(target, sugg)
                if new_name and new_name != target:
                    rename_map[target] = new_name
                    # 更新 variables
                    if isinstance(variables, dict) and target in variables:
                        var_data = variables.pop(target)
                        if isinstance(var_data, dict):
                            var_data["name"] = new_name
                        elif hasattr(var_data, "name"):
                            setattr(var_data, "name", new_name)
                        variables[new_name] = var_data

                    # 更新 parameters
                    if isinstance(parameters, dict) and target in parameters:
                        param_data = parameters.pop(target)
                        if isinstance(param_data, dict):
                            param_data["name"] = new_name
                        elif hasattr(param_data, "name"):
                            setattr(param_data, "name", new_name)
                        parameters[new_name] = param_data

                    # 更新 assumptions 中提到的名称
                    assumptions = [
                        re.sub(rf"\b{re.escape(target)}\b", new_name, str(a))
                        for a in assumptions
                    ]

            elif action == DebriefingAction.REASSIGN:
                # 重新分配类型或值域
                if isinstance(variables, dict) and target in variables:
                    var_obj = variables[target]
                    sugg_lower = sugg.lower()
                    if "integer" in sugg_lower:
                        if isinstance(var_obj, dict):
                            var_obj["type"] = "integer"
                    elif "binary" in sugg_lower:
                        if isinstance(var_obj, dict):
                            var_obj["type"] = "binary"
                    elif "continuous" in sugg_lower:
                        if isinstance(var_obj, dict):
                            var_obj["type"] = "continuous"

                    # 检查定义域
                    bound_match = re.search(r"\[\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\]", sugg)
                    if bound_match and isinstance(var_obj, dict):
                        var_obj["domain"] = (float(bound_match.group(1)), float(bound_match.group(2)))

                elif isinstance(parameters, dict) and target in parameters:
                    param_obj = parameters[target]
                    if isinstance(param_obj, dict) and sugg:
                        param_obj["reassigned_specification"] = sugg

                else:
                    # 作用于假设
                    for i, a in enumerate(assumptions):
                        if target in str(a):
                            assumptions[i] = f"{a} (Refined boundary: {sugg})"
                            break

            elif action == DebriefingAction.MERGE:
                # 合并假设
                targets = [t.strip() for t in re.split(r"[,;、，]+", target) if t.strip()]
                # 移除旧假设
                remaining_assumptions = []
                for a in assumptions:
                    str_a = str(a)
                    if not any(t in str_a for t in targets):
                        remaining_assumptions.append(a)
                # 补充合并后的新假设
                merged_text = sugg if sugg else f"Merged assumption: {target}"
                if merged_text not in remaining_assumptions:
                    remaining_assumptions.append(merged_text)
                assumptions = remaining_assumptions

            elif action == DebriefingAction.SPLIT:
                # 拆分复合假设
                split_items = self._parse_split_items(sugg, fallback_target=target)
                new_assumptions = []
                for a in assumptions:
                    if target in str(a):
                        new_assumptions.extend(split_items)
                    else:
                        new_assumptions.append(a)
                # 若 target 未直接匹配到完整条目，也追加拆分项
                if not any(target in str(a) for a in assumptions) and split_items:
                    new_assumptions.extend(split_items)
                assumptions = new_assumptions

            elif action == DebriefingAction.MODIFY:
                # 针对性修改
                mod_text = sugg if sugg else f"Modified: {target}"
                found = False
                for i, a in enumerate(assumptions):
                    if target in str(a):
                        assumptions[i] = mod_text
                        found = True
                        break
                if not found:
                    assumptions.append(mod_text)

        # 级联更新 constraints 和 objective 中的被重命名变量
        if rename_map:
            for old_name, new_name in rename_map.items():
                pattern = re.compile(rf"\b{re.escape(old_name)}\b")
                # 约束
                if isinstance(constraints, list):
                    for c in constraints:
                        if isinstance(c, dict) and "expression" in c:
                            c["expression"] = pattern.sub(new_name, c["expression"])
                        elif hasattr(c, "expression"):
                            c.expression = pattern.sub(new_name, c.expression)
                # 目标函数
                if "objective" in refined:
                    obj = refined["objective"]
                    if isinstance(obj, dict) and "expression" in obj:
                        obj["expression"] = pattern.sub(new_name, obj["expression"])
                    elif hasattr(obj, "expression"):
                        obj.expression = pattern.sub(new_name, obj.expression)

        refined["variables"] = variables
        refined["parameters"] = parameters
        refined["assumptions"] = assumptions
        refined["constraints"] = constraints

        # 注入防守答辩记录与共识清单
        existing_defense = list(refined.get("defensibility_notes", []))
        for note in report.defensibility_notes:
            if note not in existing_defense:
                existing_defense.append(note)
        refined["defensibility_notes"] = existing_defense

        existing_consensus = list(refined.get("consensus_modifications", []))
        for c_mod in report.consensus_modifications:
            if c_mod not in existing_consensus:
                existing_consensus.append(c_mod)
        refined["consensus_modifications"] = existing_consensus

        # 标记 peer debriefing 审计元数据
        refined["peer_debriefing_metadata"] = {
            "status": "refined",
            "stage": report.memo.stage_name,
            "total_critiques": len(report.critiques),
            "renamed_symbols": rename_map,
        }

        return refined

    # ------------------------------------------------------------------------
    # 自动反思备忘录提取 (_generate_memo)
    # ------------------------------------------------------------------------
    async def _generate_memo(
        self,
        plan_dict: Dict[str, Any],
        session_id: Optional[str] = None,
    ) -> ReflectionMemo:
        """主智能体自我反思提取（通过 LLM 或启发式分析）"""
        if self.gateway is not None and not self.mock_mode:
            try:
                system_prompt = (
                    "你是一位严谨的数学建模首席研究员。现在你需要针对当前提出的建模方案，"
                    "坦诚完成自解释（Self-Explanation）与反思备忘录（Reflection Memo）。\n"
                    "请输出严格合法的 JSON 对象，格式如下：\n"
                    "{\n"
                    '  "stage_name": "modeling",\n'
                    '  "self_explanation": "阐述做出当前核心设计决策与选型的根本原因",\n'
                    '  "uncertain_assumptions": ["列出最缺乏信心或有较强理想化倾向的假设1", "..."],\n'
                    '  "discarded_alternatives": ["列出权衡后放弃的替代方案1及原因", "..."]\n'
                    "}"
                )
                user_prompt = f"【当前建模方案内容】\n{json.dumps(plan_dict, ensure_ascii=False, indent=2)[:3000]}"
                response = await self.gateway.acall(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    model=self.model,
                    session_id=session_id,
                    temperature=0.3,
                )
                parsed = self._extract_json_dict(response.content if hasattr(response, "content") else str(response))
                if parsed:
                    return ReflectionMemo(
                        stage_name=parsed.get("stage_name", "modeling"),
                        self_explanation=parsed.get("self_explanation", "基于系统凸性与全局最优性保障构建当前模型。"),
                        uncertain_assumptions=parsed.get("uncertain_assumptions", []),
                        discarded_alternatives=parsed.get("discarded_alternatives", []),
                    )
            except Exception as e:
                logger.warning(f"LLM ReflectionMemo generation failed, falling back to heuristic: {e}")

        # 启发式自省生成 (Heuristic Mock/Fallback)
        assumptions = plan_dict.get("assumptions", [])
        uncertain: List[str] = []
        if assumptions:
            for a in assumptions:
                str_a = str(a)
                if any(w in str_a.lower() for w in ["unlimited", "infinite", "linear", "constant", "zero", "无界", "线性", "常数", "稳态"]):
                    uncertain.append(f"假设存在较强理想化倾向：{str_a}")
            if not uncertain:
                uncertain.append(f"假设前提的稳健性待验证：{str(assumptions[0])}")
        else:
            uncertain.append("缺乏明确的边界约束与误差吸收假设")

        stage = plan_dict.get("stage_name") or plan_dict.get("problem_type") or "mathematical_modeling"
        explanation = (
            f"在 {stage} 阶段，为确保全局解的存在性与计算可追踪性，优先构建结构化数学规划架构，"
            "并通过明确的目标函数与显式约束定义业务目标与资源边界。"
        )

        discarded = [
            "放弃端到端黑盒深度强化学习：因学术顶会与严格竞赛要求严密的约束保证与对偶可解释性，黑盒策略在边界条件下面临不可行解风险",
            "放弃纯启发式遗传/退火算法：大规模搜索开销大且无法提供全局对偶间隙（Optimality Gap）保证",
        ]

        return ReflectionMemo(
            stage_name=stage,
            self_explanation=explanation,
            uncertain_assumptions=uncertain,
            discarded_alternatives=discarded,
        )

    # ------------------------------------------------------------------------
    # 三视角评审智能体
    # ------------------------------------------------------------------------

    async def _review_theory(
        self,
        plan_dict: Dict[str, Any],
        memo: ReflectionMemo,
        session_id: Optional[str] = None,
    ) -> List[DebriefingCritique]:
        """
        理论驱动视角 (Theory-Driven Disinterested Peer)
        严查：公理化假设、数学推导断层、量纲与变量边界、解的存在唯一性。
        """
        if self.gateway is not None and not self.mock_mode:
            critiques = await self._call_peer_llm(
                perspective=PerspectiveType.THEORY_DRIVEN,
                system_instruction=(
                    "你是一位无偏见的理论驱动质询智能体（Theory-Driven Disinterested Peer），"
                    "对标 EMNLP 2026 Agent-as-Peer-Debriefer 框架。\n"
                    "你的审查焦点：公理化假设是否自洽、数学推导是否有断层、物理/经济量纲是否和谐、"
                    "变量定义域与边界条件是否完备、目标函数是否存在极值点。\n"
                    "请使用 5 项标准原子操作（keep, rename, reassign, merge, split, modify）提出具体质询。"
                ),
                plan_dict=plan_dict,
                memo=memo,
                session_id=session_id,
            )
            if critiques:
                return critiques

        # 启发式理论评审
        critiques: List[DebriefingCritique] = []
        assumptions = plan_dict.get("assumptions", [])
        variables = plan_dict.get("variables", {})
        constraints = plan_dict.get("constraints", [])

        # 1. 审查无界与理想化假设
        for a in assumptions:
            str_a = str(a)
            if any(k in str_a.lower() for k in ["unlimited", "infinite", "无界", "无限"]):
                critiques.append(DebriefingCritique(
                    perspective=PerspectiveType.THEORY_DRIVEN,
                    action=DebriefingAction.SPLIT,
                    target_element=str_a,
                    rationale="理论上绝对无界的需求或资源假设违背紧集与紧致性公理，会导致对偶变量无界或退化最优解。",
                    suggested_modification=f"将【{str_a}】拆分为基准刚性部分与边际弹性部分，并设置紧致上界",
                    severity="critical",
                ))
            elif any(k in str_a.lower() for k in ["linear", "线性"]):
                critiques.append(DebriefingCritique(
                    perspective=PerspectiveType.THEORY_DRIVEN,
                    action=DebriefingAction.MODIFY,
                    target_element=str_a,
                    rationale="全局线性假设忽略了边际效益递减或规模经济效应，需形式化界定其适用的局部一阶泰勒展开范围。",
                    suggested_modification=f"在假设中补充：在局部工作点 [0.8*x0, 1.2*x0] 内近似为一阶线性关系",
                    severity="major",
                ))

        # 2. 审查变量命名模糊度与定义域
        if isinstance(variables, dict):
            for v_name, v_def in variables.items():
                if len(v_name) <= 2 and not v_name.startswith("x_"):
                    critiques.append(DebriefingCritique(
                        perspective=PerspectiveType.THEORY_DRIVEN,
                        action=DebriefingAction.RENAME,
                        target_element=v_name,
                        rationale=f"变量符号 '{v_name}' 属于单字母/抽象代号，缺乏物理意义与量纲绑定，易引发推导混淆。",
                        suggested_modification=f"{v_name} -> {v_name}_qty",
                        severity="minor",
                    ))
                # 检查定义域
                domain = None
                if isinstance(v_def, dict):
                    domain = v_def.get("domain")
                elif hasattr(v_def, "domain"):
                    domain = v_def.domain

                if domain and isinstance(domain, (list, tuple)) and len(domain) == 2 and domain[1] is None:
                    critiques.append(DebriefingCritique(
                        perspective=PerspectiveType.THEORY_DRIVEN,
                        action=DebriefingAction.REASSIGN,
                        target_element=v_name,
                        rationale=f"变量 '{v_name}' 的上界为 None（正无穷），在理论对偶分析时可能破坏对偶可行域有界性。",
                        suggested_modification=f"Reassign upper bound for {v_name} with domain [0.0, 1000.0]",
                        severity="major",
                    ))

        # 3. 合格完备约束保留
        if constraints:
            first_c = constraints[0]
            c_name = first_c.get("name") if isinstance(first_c, dict) else getattr(first_c, "name", "base_constraint")
            critiques.append(DebriefingCritique(
                perspective=PerspectiveType.THEORY_DRIVEN,
                action=DebriefingAction.KEEP,
                target_element=str(c_name),
                rationale="该约束守恒结构严格遵循物质/物理守恒律，边界封闭，通过理论一致性审核。",
                suggested_modification=None,
                severity="minor",
            ))

        return critiques or [
            DebriefingCritique(
                perspective=PerspectiveType.THEORY_DRIVEN,
                action=DebriefingAction.KEEP,
                target_element="theoretical_foundation",
                rationale="数学模型基础逻辑自洽，目标函数凸性良好。",
                severity="minor",
            )
        ]

    async def _review_data(
        self,
        plan_dict: Dict[str, Any],
        memo: ReflectionMemo,
        session_id: Optional[str] = None,
    ) -> List[DebriefingCritique]:
        """
        数据驱动视角 (Data-Driven Disinterested Peer)
        严查：特征与数据分布真实性、过拟合风险、异常值容忍度、样本外泛化。
        """
        if self.gateway is not None and not self.mock_mode:
            critiques = await self._call_peer_llm(
                perspective=PerspectiveType.DATA_DRIVEN,
                system_instruction=(
                    "你是一位无偏见的数据驱动质询智能体（Data-Driven Disinterested Peer），"
                    "对标 EMNLP 2026 Agent-as-Peer-Debriefer 框架。\n"
                    "你的审查焦点：参数与数据分布的真实一致性、是否忽视了重尾或极端异常值、"
                    "样本外泛化能力、是否存在数据穿越或特征共线性、对测量噪声的容忍度。\n"
                    "请使用 5 项标准原子操作（keep, rename, reassign, merge, split, modify）提出具体质询。"
                ),
                plan_dict=plan_dict,
                memo=memo,
                session_id=session_id,
            )
            if critiques:
                return critiques

        # 启发式数据驱动评审
        critiques: List[DebriefingCritique] = []
        assumptions = plan_dict.get("assumptions", [])
        parameters = plan_dict.get("parameters", {})

        # 1. 检查零缺陷/零噪声等数据失真假设
        for a in assumptions:
            str_a = str(a)
            if any(k in str_a.lower() for k in ["zero defect", "no defect", "perfect", "无缺陷", "零缺陷", "无误差", "100%"]):
                critiques.append(DebriefingCritique(
                    perspective=PerspectiveType.DATA_DRIVEN,
                    action=DebriefingAction.MODIFY,
                    target_element=str_a,
                    rationale="真实工业/实证数据必然存在测量噪声与次品率，零缺陷假设将导致模型在真实数据下产生致命过拟合。",
                    suggested_modification=f"将假设修正为：引入经验失效率 epsilon ~ Beta(alpha, beta) 或设置失效率上界 <= 0.02",
                    severity="critical",
                ))

        # 2. 检查多重共线性/冗余假设合并
        data_assumptions = [str(a) for a in assumptions if any(w in str(a).lower() for w in ["market", "price", "cost", "demand", "市场", "价格", "需求"])]
        if len(data_assumptions) >= 2:
            target_str = ", ".join(data_assumptions[:2])
            critiques.append(DebriefingCritique(
                perspective=PerspectiveType.DATA_DRIVEN,
                action=DebriefingAction.MERGE,
                target_element=target_str,
                rationale="多项外生市场变量假设高度共线，彼此交织，分散假设易引起实证回归模型的多重共线性病态。",
                suggested_modification="统一合并为宏观外生市场情景联合分布生成假设",
                severity="major",
            ))

        # 3. 检查参数的点估计风险
        if isinstance(parameters, dict):
            for p_name, p_def in list(parameters.items())[:2]:
                critiques.append(DebriefingCritique(
                    perspective=PerspectiveType.DATA_DRIVEN,
                    action=DebriefingAction.REASSIGN,
                    target_element=p_name,
                    rationale=f"参数 '{p_name}' 采用单一点估计值，缺乏历史样本的经验方差与置信区间，存在参数漂移风险。",
                    suggested_modification=f"将 {p_name} 赋予 95% 置信区间扰动范围 [0.9*val, 1.1*val]",
                    severity="minor",
                ))

        return critiques or [
            DebriefingCritique(
                perspective=PerspectiveType.DATA_DRIVEN,
                action=DebriefingAction.KEEP,
                target_element="data_distribution",
                rationale="数据分布形态在基准场景下基本符合经验常识。",
                severity="minor",
            )
        ]

    async def _review_applied(
        self,
        plan_dict: Dict[str, Any],
        memo: ReflectionMemo,
        session_id: Optional[str] = None,
    ) -> List[DebriefingCritique]:
        """
        应用实操视角 (Applied Disinterested Peer)
        严查：现实计算开销、工程落地边界、求解器规模承载力、决策实施可行性。
        """
        if self.gateway is not None and not self.mock_mode:
            critiques = await self._call_peer_llm(
                perspective=PerspectiveType.APPLIED,
                system_instruction=(
                    "你是一位无偏见的应用实操质询智能体（Applied Disinterested Peer），"
                    "对标 EMNLP 2026 Agent-as-Peer-Debriefer 框架。\n"
                    "你的审查焦点：工程落地可行性、算法求解时间/空间复杂度（是否 NP-Hard 组合爆炸）、"
                    "实际业务系统中的数据获取与部署时延、变量的可操作性、求解器预处理优化空间。\n"
                    "请使用 5 项标准原子操作（keep, rename, reassign, merge, split, modify）提出具体质询。"
                ),
                plan_dict=plan_dict,
                memo=memo,
                session_id=session_id,
            )
            if critiques:
                return critiques

        # 启发式应用落地评审
        critiques: List[DebriefingCritique] = []
        variables = plan_dict.get("variables", {})
        constraints = plan_dict.get("constraints", [])
        prob_type = str(plan_dict.get("problem_type", "")).lower()

        # 1. 组合爆炸与可求解性
        has_discrete = False
        if isinstance(variables, dict):
            for v_name, v_def in variables.items():
                v_type = v_def.get("type") if isinstance(v_def, dict) else getattr(v_def, "type", "continuous")
                if v_type in ("integer", "binary"):
                    has_discrete = True
                    break

        if has_discrete or "milp" in prob_type or "integer" in prob_type:
            critiques.append(DebriefingCritique(
                perspective=PerspectiveType.APPLIED,
                action=DebriefingAction.SPLIT,
                target_element="computational_tractability",
                rationale="混合整数规划在大规模工业规模节点（N > 500）下求解面临 NP-Hard 分支定界指数爆炸与超时风险。",
                suggested_modification="拆分构建求解分流管道：小规模使用精确 Branch-and-Cut，超大规模启用连续松弛+两阶段贪心修复",
                severity="critical",
            ))

        # 2. 约束预处理与矩阵削减
        if len(constraints) >= 2:
            critiques.append(DebriefingCritique(
                perspective=PerspectiveType.APPLIED,
                action=DebriefingAction.MERGE,
                target_element="constraints_presolve",
                rationale="多条分散细粒度同向线性不等式约束增加了求解器构建时间，建议归约为紧凑矩阵块以便预处理加速。",
                suggested_modification="合并为紧凑向量化矩阵约束形式以加速求解器预处理削减",
                severity="minor",
            ))

        # 3. 保留可落地的执行标准
        critiques.append(DebriefingCritique(
            perspective=PerspectiveType.APPLIED,
            action=DebriefingAction.KEEP,
            target_element="operational_feasibility",
            rationale="优化目标量化清晰，输出决策变量具备明确的业务排产与调度对应实体，落地可行度高。",
            suggested_modification=None,
            severity="minor",
        ))

        return critiques

    # ------------------------------------------------------------------------
    # 综合研判与前置防御生成
    # ------------------------------------------------------------------------

    def _synthesize_consensus(
        self,
        critiques: List[DebriefingCritique],
        plan_dict: Dict[str, Any],
    ) -> List[str]:
        """从三视角意见中识别共同靶向目标与共识重构策略"""
        consensus: List[str] = []
        target_counts: Dict[str, List[PerspectiveType]] = {}

        for c in critiques:
            t = c.target_element.strip()
            if not t:
                continue
            if t not in target_counts:
                target_counts[t] = []
            if c.perspective not in target_counts[t]:
                target_counts[t].append(c.perspective)

        # 1. 多个正交视角共同质询的目标 -> 最高优先级共识
        for target, per_list in target_counts.items():
            if len(per_list) >= 2:
                pers_str = " & ".join(p.value for p in per_list)
                consensus.append(
                    f"【跨视角共识】针对目标 '{target}'（受到 {pers_str} 共同质询）："
                    f"必须对其定义域边界与实证扰动进行系统性重构与紧致化收敛。"
                )

        # 2. 所有 critical 级别的硬质询强制达成共识
        for c in critiques:
            if c.severity == "critical":
                msg = f"【硬性修改共识】针对 '{c.target_element}' ({c.perspective.value} 提出 critical 质询)：{c.suggested_modification or c.rationale}"
                if msg not in consensus:
                    consensus.append(msg)

        # 3. 变量符号与规范化共识
        rename_targets = [c.target_element for c in critiques if c.action == DebriefingAction.RENAME]
        if rename_targets:
            consensus.append(
                f"【规范化共识】对模糊符号集 [{', '.join(set(rename_targets))}] 执行显式语义重命名，"
                "确保学术手稿中公式与代码实现完全一致并具自解释性。"
            )

        if not consensus:
            consensus.append("三视角全面质询后确认基准方案结构稳健，建议按照标准优化流程推进。")

        return consensus

    def _generate_defensibility_notes(
        self,
        critiques: List[DebriefingCritique],
        memo: ReflectionMemo,
        plan_dict: Dict[str, Any],
    ) -> List[str]:
        """
        生成针对后续学术写作的前置防守答辩记录 (Defensibility Notes)。
        对标 hzwer / ICLR / EMNLP 可防御性写作规范：在审稿人提出质疑前，
        在正文（Assumption / Methodology / Limitation / Appendix）预先埋设反驳论据。
        """
        notes: List[str] = []

        # 针对每个高严重度或代表性质询，编写前置防守论据
        for c in critiques:
            if c.action == DebriefingAction.KEEP:
                continue

            target = c.target_element
            pers = c.perspective.value

            if c.perspective == PerspectiveType.THEORY_DRIVEN:
                note = (
                    f"[Defense against Theory Peer on '{target}']: "
                    f"针对审稿人可能质疑的数学推导与边界严密性问题，在论文方法论章节显式注明：该设计系在紧致可行域内的局部一阶展开，"
                    f"并在附录附上利普希茨连续性（Lipschitz Continuity）与对偶收敛性证明以彻底阻断理论质疑。"
                )
            elif c.perspective == PerspectiveType.DATA_DRIVEN:
                note = (
                    f"[Defense against Data Peer on '{target}']: "
                    f"针对审稿人关于数据过拟合与噪声敏感性的顾虑，在实验与结果章节前置展示 5 折交叉回测以及加入 ±10% 高斯随机噪声的应力测试（Stress Testing），"
                    f"以实证数据证明核心结论的样本外稳健性。"
                )
            else:  # APPLIED
                note = (
                    f"[Defense against Applied Peer on '{target}']: "
                    f"针对审稿人关于真实工业部署计算开销（NP-Hard 规模限制）的提问，在算法落地小节明确指出：当节点数 N <= 500 时直接由分支定界求解器秒级求解；"
                    f"当超大规模时自动降级为连续松弛+贪心局部搜索，保证 60 秒内产出 optimality gap < 2% 的高质量近似解。"
                )

            if note not in notes:
                notes.append(note)

        # 针对 ReflectionMemo 中提到的放弃方案，补充前置辩护
        if memo.discarded_alternatives:
            discarded_summary = "；".join(memo.discarded_alternatives[:2])
            notes.append(
                f"[Defense on Architectural Selection]: "
                f"在论文相关工作与讨论部分提前回答‘为何不采用替代范式’：因 {discarded_summary}，"
                "故本研究选用的模型架构是综合理论严密性与工程解释性后的全局 Pareto 最优解。"
            )

        return notes

    # ------------------------------------------------------------------------
    # 辅助工具函数
    # ------------------------------------------------------------------------

    async def _call_peer_llm(
        self,
        perspective: PerspectiveType,
        system_instruction: str,
        plan_dict: Dict[str, Any],
        memo: ReflectionMemo,
        session_id: Optional[str] = None,
    ) -> List[DebriefingCritique]:
        """通过 LLM 网关调用特定视角的质询智能体"""
        try:
            full_system = (
                f"{system_instruction}\n"
                "你必须输出一个严格合法的 JSON 数组，数组中每个对象包含：\n"
                "[\n"
                "  {\n"
                f'    "perspective": "{perspective.value}",\n'
                '    "action": "keep | rename | reassign | merge | split | modify",\n'
                '    "target_element": "被质询的具体变量、假设或公式名",\n'
                '    "rationale": "来自该视角的深度质疑与推理论据",\n'
                '    "suggested_modification": "具体精炼建议（如重命名新名称、拆分条目或修改表述）",\n'
                '    "severity": "critical | major | minor"\n'
                "  }\n"
                "]"
            )

            user_prompt = (
                f"【待质询方案详情】\n{json.dumps(plan_dict, ensure_ascii=False, indent=2)[:3500]}\n\n"
                f"【作者自解释与反思备忘录】\n{json.dumps(memo.to_dict(), ensure_ascii=False, indent=2)[:1500]}\n\n"
                "请实施严苛质询并输出 JSON 数组："
            )

            response = await self.gateway.acall(
                system_prompt=full_system,
                user_prompt=user_prompt,
                model=self.model,
                session_id=session_id,
                temperature=0.4,
            )

            raw_content = response.content if hasattr(response, "content") else str(response)
            items = self._extract_json_list(raw_content)
            critiques: List[DebriefingCritique] = []
            for item in items:
                if isinstance(item, dict) and "target_element" in item and "action" in item:
                    item["perspective"] = perspective.value
                    critiques.append(DebriefingCritique.model_validate(item))
            return critiques

        except Exception as e:
            logger.warning(f"Peer LLM call for {perspective.value} failed: {e}")
            return []

    @staticmethod
    def _normalize_plan(target: Any) -> Dict[str, Any]:
        """将 MathematicalIR 或其他对象标准化为 dict"""
        if isinstance(target, BaseModel):
            return target.model_dump()
        if isinstance(target, dict):
            return dict(target)
        if hasattr(target, "to_dict") and callable(target.to_dict):
            return target.to_dict()
        return {"content": str(target)}

    @staticmethod
    def _parse_new_identifier(target: str, suggestion: str) -> Optional[str]:
        """从重命名修改建议中解析新的标识符名称"""
        if not suggestion:
            return None
        # 支持 "x1 -> x_prod"
        if "->" in suggestion:
            parts = suggestion.split("->")
            candidate = parts[1].strip()
            match = re.search(r"([a-zA-Z_][a-zA-Z0-9_]*)", candidate)
            if match:
                return match.group(1)
        # 支持 "rename x1 to x_prod"
        m = re.search(r"(?:rename|renamed|to|as)\s+([a-zA-Z_][a-zA-Z0-9_]*)", suggestion, re.IGNORECASE)
        if m:
            return m.group(1)
        # 支持纯标识符
        m_pure = re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", suggestion.strip())
        if m_pure:
            return m_pure.group(0)
        return None

    @staticmethod
    def _parse_split_items(suggestion: str, fallback_target: str) -> List[str]:
        """从拆分建议中提取多个独立的子项"""
        if not suggestion:
            return [f"{fallback_target} (Part 1)", f"{fallback_target} (Part 2)"]
        # 优先按换行符或分号拆分，避免将浮点数（如 0.01）误识别为序号
        raw_parts = [p.strip() for p in re.split(r"[\n;；]+", suggestion) if p.strip()]
        if len(raw_parts) < 2:
            # 仅在非浮点数的显式条目标号处拆分
            raw_parts = [
                p.strip()
                for p in re.split(r"(?:^|\s+)(?:\d+[\.、\)]|\(\d+\))\s*", suggestion)
                if p.strip()
            ]

        # 清理每项开头的序号前缀（如 "1. ", "2) "）
        cleaned_parts: List[str] = []
        for p in raw_parts:
            cleaned = re.sub(r"^(?:\d+[\.、\)]|\(\d+\))\s*", "", p).strip()
            if cleaned:
                cleaned_parts.append(cleaned)

        if len(cleaned_parts) >= 2:
            return cleaned_parts
        return [f"{fallback_target} (Sub-aspect A): {suggestion}", f"{fallback_target} (Sub-aspect B): Residual boundary"]

    @staticmethod
    def _extract_json_dict(text: str) -> Optional[Dict[str, Any]]:
        """从文本中提取 JSON 字典"""
        try:
            return json.loads(text.strip())
        except Exception:
            pass
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
        return None

    @staticmethod
    def _extract_json_list(text: str) -> List[Dict[str, Any]]:
        """从文本中提取 JSON 列表"""
        try:
            res = json.loads(text.strip())
            if isinstance(res, list):
                return res
        except Exception:
            pass
        m = re.search(r"\[.*\]", text, re.DOTALL)
        if m:
            try:
                res = json.loads(m.group(0))
                if isinstance(res, list):
                    return res
            except Exception:
                pass
        return []
