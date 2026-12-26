"""质量评估与自动优化的闭环控制（v6.3.0 §5.5）。

固定流程：

    分析（evaluate）→ 问题分类（defect）→ 选择修复策略（strategies）
    → 重新处理（apply）→ 质量复评（evaluate）→ 采纳或回退 → 输出报告

与 v6.2 的 ``ai.agent.optimize_image`` 内联循环相比，本模块把“闭环”抽出来，
统一提供以下**硬约束**，彻底杜绝“越修越差”和无限循环：

- ``max_rounds``      最大返工轮次；
- ``max_seconds``     最大耗时预算（按墙钟时间判断）；
- ``min_improvement`` 质量改善阈值（低于该值视为没有提升）；
- ``max_no_improve``  连续“无改善”次数上限，达到即终止；
- ``max_failures``    连续执行失败次数上限；
- 同一个缺陷（策略键）只尝试一次（``tried`` 集合），即使调用方不断给出
  新策略，迭代次数也被 ``max_rounds + 1`` 兜底封死。

设计边界：
- 不直接依赖模型：``evaluate`` / ``apply`` 由调用方注入（Agent 传入
  ``ai.toolcall``，测试传入假函数）；
- 只有“复评分数明确变好”才采纳新图，否则回退到上一版；
- 任何异常都记进 ``failures`` 与 ``steps``，不吞掉原因。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

import numpy as np


@dataclass(frozen=True)
class RepairStrategy:
    """一条修复策略：调用哪个工具、带什么参数、为什么。"""

    name: str
    params: dict = field(default_factory=dict)
    reason: str = ""
    defect: str = ""

    @property
    def key(self) -> str:
        return f"{self.defect or 'unknown'}:{self.name}"


@dataclass
class QualityBudget:
    """闭环预算；任何一项触发即停止，保证不会无限优化。"""

    max_rounds: int = 3
    max_seconds: float = 300.0
    min_improvement: float = 0.005
    max_no_improve: int = 1
    max_failures: int = 2


@dataclass
class QualityStep:
    """一次返工尝试的完整记录。"""

    round: int
    defect: str
    strategy: str
    params: dict
    ok: bool
    accepted: bool
    score_before: float
    score_after: float
    note: str = ""
    seconds: float = 0.0

    def as_dict(self) -> dict:
        return {"round": self.round, "defect": self.defect, "strategy": self.strategy,
                "params": dict(self.params), "ok": bool(self.ok),
                "accepted": bool(self.accepted),
                "score_before": round(self.score_before, 4),
                "score_after": round(self.score_after, 4),
                "note": self.note, "seconds": round(self.seconds, 3)}


@dataclass
class QualityLoopResult:
    image: np.ndarray
    score: float = 0.0
    quality: dict = field(default_factory=dict)
    steps: list[QualityStep] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    stopped_reason: str = ""
    rounds: int = 0
    elapsed: float = 0.0

    @property
    def accepted(self) -> int:
        return sum(1 for s in self.steps if s.accepted)

    def report(self) -> dict:
        return {
            "score": round(self.score, 4),
            "rounds": self.rounds,
            "accepted": self.accepted,
            "stopped_reason": self.stopped_reason,
            "elapsed": round(self.elapsed, 3),
            "actions": list(self.actions),
            "failures": list(self.failures),
            "notes": list(self.notes),
            "steps": [s.as_dict() for s in self.steps],
            "quality": dict(self.quality),
        }


def default_score(quality: dict) -> float:
    """把质量报告压成单一分数：优先 overall / quality_overall，其次 verdict。"""
    if not quality:
        return 0.0
    for key in ("overall", "quality_overall", "score"):
        value = quality.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    verdict = {"pass": 1.0, "retry": 0.4, "fail": 0.0}.get(
        str(quality.get("verdict") or ""), 0.2)
    ident = float(quality.get("identity_best") or 0.0)
    return round(verdict + 0.7 * ident, 4)


def run_quality_loop(
    image: np.ndarray,
    *,
    evaluate: Callable[[np.ndarray], dict],
    strategies: Callable[[dict, set[str]], Iterable[RepairStrategy]],
    apply: Callable[[RepairStrategy, np.ndarray], tuple[np.ndarray | None, bool, str]],
    score: Callable[[dict], float] | None = None,
    budget: QualityBudget | None = None,
    progress: Callable[[str], None] | None = None,
) -> QualityLoopResult:
    """执行质量闭环，返回最好的一版画面与完整过程记录。"""
    if image is None or getattr(image, "size", 0) == 0:
        raise RuntimeError("没有可优化的画面")
    cfg = budget or QualityBudget()
    score_fn = score or default_score
    t0 = time.time()
    best = image
    quality: dict = {}
    try:
        quality = dict(evaluate(image) or {})
    except Exception as exc:
        quality = {}
        note_eval = f"初始质量评估失败：{exc}"
    else:
        note_eval = ""
    best_quality = dict(quality)
    best_score = score_fn(quality) if quality else 0.0
    result = QualityLoopResult(image=best, score=best_score, quality=best_quality)
    if note_eval:
        result.notes.append(note_eval)
    if not quality:
        result.stopped_reason = "缺少质量指标，无法验证优化效果"
        result.elapsed = time.time() - t0
        return result

    tried: set[str] = set()
    no_improve = 0
    failures = 0
    for round_no in range(1, max(1, int(cfg.max_rounds)) + 1):
        if (time.time() - t0) > cfg.max_seconds:
            result.stopped_reason = f"达到时间预算（{cfg.max_seconds:.0f}s）"
            break
        try:
            cands = [s for s in (strategies(best_quality, tried) or [])
                     if s is not None and s.key not in tried]
        except Exception as exc:
            result.failures.append(f"策略选择失败：{exc}")
            result.stopped_reason = "策略选择异常"
            break
        if not cands:
            result.stopped_reason = "没有匹配当前缺陷的修复策略"
            break

        # --- 多策略候选评估：按安全性与成本排序，优先测试低成本/低风险策略 ---
        # cost 字段："low" < "medium" < "high"；低成本策略优先尝试
        _cost_order = {"low": 0, "medium": 1, "high": 2}
        cands_sorted = sorted(
            cands,
            key=lambda s: (_cost_order.get((s.params or {}).get("_cost", "medium"), 1),
                           s.name))

        best_candidate_result = None  # (score, image, quality, strategy, step)
        round_defect = str(best_quality.get("defect") or "")

        for cand in cands_sorted:
            tried.add(cand.key)
            defect = cand.defect or round_defect
            score_before = best_score
            if progress:
                progress(f"质量闭环第 {round_no} 轮：{cand.reason or cand.name}")

            started = time.time()
            try:
                new_image, ok, summary = apply(cand, best)
            except Exception as exc:
                new_image, ok, summary = None, False, str(exc)
            seconds = time.time() - started

            if not ok or new_image is None or getattr(new_image, "size", 0) == 0:
                failures += 1
                message = str(summary or "优化步骤失败")
                result.failures.append(f"{cand.name}@{defect}: {message}")
                result.steps.append(QualityStep(
                    round=round_no, defect=defect, strategy=cand.name,
                    params=dict(cand.params or {}), ok=False, accepted=False,
                    score_before=score_before, score_after=score_before,
                    note=message, seconds=seconds))
                if failures >= max(1, cfg.max_failures):
                    result.stopped_reason = f"连续执行失败达到上限（{cfg.max_failures}）"
                    break
                continue

            failures = 0
            try:
                new_quality = dict(evaluate(new_image) or {})
            except Exception as exc:
                new_quality = {}
                result.notes.append(f"质量复评失败：{exc}")
            new_score = score_fn(new_quality) if new_quality else score_before
            improved = bool(new_quality) and new_score > score_before + cfg.min_improvement

            step = QualityStep(
                round=round_no, defect=defect, strategy=cand.name,
                params=dict(cand.params or {}), ok=True,
                accepted=improved,
                score_before=score_before, score_after=new_score,
                note=str(summary or (cand.reason or cand.name)), seconds=seconds)

            if improved:
                # 接纳更好的版本，立即更新 best，继续尝试下一策略
                best, best_quality, best_score = new_image, new_quality, new_score
                no_improve = 0
                result.actions.append(cand.reason or cand.name)
                step.accepted = True
                result.steps.append(step)
                best_candidate_result = None  # 已有更好版本，重新评估候选
                if progress:
                    progress(f"策略 {cand.name} 提升质量：{score_before:.3f} -> {new_score:.3f}")
                break  # 重新评估当前最佳，重新生成候选策略
            else:
                step.accepted = False
                result.steps.append(step)
                result.notes.append(
                    f"{cand.reason or cand.name}：没有带来提升，已回退")
                # 记录最佳（但未提升）的候选，用于兜底
                if best_candidate_result is None or new_score > best_candidate_result[0]:
                    best_candidate_result = (new_score, new_image, new_quality, cand, step)
                no_improve += 1
                if no_improve >= max(1, cfg.max_no_improve):
                    result.stopped_reason = f"连续 {no_improve} 次没有改善，终止优化"
                    break

        if best_candidate_result is not None and best_candidate_result[1] is not None:
            # 所有策略均未提升，保留当前最佳（即 best 未变），记录最接近的候选
            pass

        if no_improve >= max(1, cfg.max_no_improve):
            break
        if failures >= max(1, cfg.max_failures):
            break

    result.image = best
    result.quality = best_quality
    result.score = best_score
    result.rounds = len(result.steps)
    result.elapsed = time.time() - t0
    if not result.stopped_reason:
        result.stopped_reason = "优化完成"
    return result

    result.image = best
    result.quality = best_quality
    result.score = best_score
    result.rounds = len(result.steps)
    result.elapsed = time.time() - t0
    if not result.stopped_reason:
        result.stopped_reason = "优化完成"
    return result
