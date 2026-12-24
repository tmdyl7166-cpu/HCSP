"""阶段7 AI 自动工作台验收探针（CPU 本机 offscreen 实测）。

覆盖（可在本机离线验证的部分）：
  B. 引擎注册表：8 个引擎的真实动作接线、可用性、模型依赖、缺失原因
  C. 规则规划：素材事实 → 可执行步骤；因果顺序；swap_all/only_largest 口径；背景步骤落位
  D. 规划校验：未知工具被丢弃；路径/命令类参数不进计划
  E. 工具白名单：非白名单工具拒绝；无来源不做质评；参数消毒
  F. 工作台闭环（假执行器）：合格交付、返工后交付、返工耗尽不交付、取消、生成式阻塞不回退换脸
  G. 本地/云端 AI 分流：本地 llama 发现/运行时状态；云端密钥/模型配置与可达性探测入口状态
  H. 真实引擎冒烟：detect_faces 在合成图上的真实调用结果（模型缺失则如实记不可用）

必须真实模型权重 / 真人素材 / 云端密钥与外网才能验证的项，在报告中标 NOT RUN。
"""
from __future__ import annotations
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np

from app.engines import registry
from app.ai import planner, toolcall, cloud_llm
from app.ai.planner import MaterialFacts

EV = ROOT / "validation" / "evidence" / "stage7_ai_workbench_2026-12-24"
EV.mkdir(parents=True, exist_ok=True)

report: dict = {"stage": "stage7_ai_workbench", "env": {}, "items": [], "not_run": []}


def rec(item: str, status: str, detail: dict | None = None, note: str = "") -> None:
    report["items"].append({"item": item, "status": status, "detail": detail or {}, "note": note})
    print(f"[{status}] {item} :: {note}")


def mark_not_run(item: str, reason: str) -> None:
    report["not_run"].append({"item": item, "reason": reason})
    print(f"[NOT RUN] {item} :: {reason}")


report["env"] = {
    "platform": sys.platform, "python": sys.version.split()[0],
    "cv2": cv2.__version__, "numpy": np.__version__,
    "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", ""),
}

# ----------------------------------------------------------------------
# B. 引擎注册表
# ----------------------------------------------------------------------
engines = []
for e in registry.all_engines():
    d = e.describe()
    ok, reason = e.available()
    engines.append({
        "id": d["id"], "name": d.get("name"), "model_key": d.get("model_key") or "",
        "available": ok, "reason": reason, "has_run": callable(getattr(e, "run", None)),
    })
rec("引擎注册表清单与真实动作接线", "PASS" if engines else "FAIL",
    {"engines": engines}, f"共 {len(engines)} 个引擎")

by_id = {e["id"]: e for e in engines}
expected_tools = {
    "detect_faces": "人脸检测", "embed_identity": "身份特征提取",
    "swap_faces": "图片/视频换脸", "restore_faces": "人脸修复",
    "blend_fusion": "融合", "replace_background": "背景处理",
    "track_faces": "视频跟踪", "evaluate_quality": "画质评估",
}
missing = [k for k in expected_tools if k not in by_id]
rec("用户清单工具在注册表均可定位", "PASS" if not missing else "FAIL",
    {"missing": missing}, "缺失：" + ",".join(missing) if missing else "8 项齐全")

# ----------------------------------------------------------------------
# C. 规则规划
# ----------------------------------------------------------------------
try:
    facts = MaterialFacts(kind="image", width=640, height=640, faces=1, people=1,
                           source_suitable=True, sharpness=80.0, min_face=120.0)
    plan = planner.make_plan("自然换脸，保留全部人脸", facts, use_ai=False)
    ids = plan.engine_ids()
    order_ok = (ids.index("detect_faces") < ids.index("swap_faces") < ids.index("evaluate_quality"))
    rec("规则计划步骤因果顺序", "PASS" if order_ok else "FAIL",
        {"steps": ids, "swap_all": plan.swap_all, "threshold": plan.threshold,
         "source": plan.source})
    swap_step = next((s for s in plan.steps if s.engine == "swap_faces"), None)
    scope_ok = plan.swap_all and swap_step and swap_step.params.get("only_largest") is False
    rec("全部人脸口径：swap_all 与 only_largest 一致", "PASS" if scope_ok else "FAIL",
        {"swap_all": plan.swap_all, "only_largest": swap_step.params.get("only_largest")})

    facts_bg = MaterialFacts(kind="image", width=640, height=640, faces=1, source_suitable=True)
    plan_bg = planner.make_plan("把背景换成蓝色纯色底", facts_bg, use_ai=False)
    bg_step = next((s for s in plan_bg.steps if s.engine == "replace_background"), None)
    bg_after_swap = (bg_step is not None and any(s.engine == "swap_faces" for s in plan_bg.steps)
                     and plan_bg.steps.index(bg_step) > next(
                         i for i, s in enumerate(plan_bg.steps) if s.engine == "swap_faces"))
    rec("背景步骤落位在换脸之后", "PASS" if bg_after_swap else "FAIL",
        {"steps": plan_bg.engine_ids()})

    # 只换最大脸
    facts_one = MaterialFacts(kind="image", width=640, height=640, faces=3, people=3)
    plan_one = planner.make_plan("只换最大人脸", facts_one, use_ai=False)
    sw = next((s for s in plan_one.steps if s.engine == "swap_faces"), None)
    rec("显式只换最大脸时收窄 only_largest", "PASS" if sw and sw.params.get("only_largest") else "FAIL",
        {"swap_all": plan_one.swap_all, "only_largest": sw.params.get("only_largest") if sw else None})
except Exception as exc:
    rec("规则规划", "FAIL", {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()})

# ----------------------------------------------------------------------
# D. 规划校验：未知工具丢弃 + 参数消毒
# ----------------------------------------------------------------------
try:
    raw = {
        "understanding": "测试", "summary": "测试", "steps": [
            {"engine": "detect_faces", "why": "检测", "params": {"max_side": 960}},
            {"engine": "rm -rf /", "why": "命令", "params": {"cmd": "x"}},
            {"engine": "swap_faces", "why": "换脸", "params": {"color": True, "path": "C:/x", "cmd": "y"}},
        ],
        "restore": False, "swap_all": True, "threshold": 0.45,
    }
    validated = planner._validate(raw, facts)
    vids = validated.engine_ids()
    unknown_dropped = "rm -rf /" not in vids
    swap_step = next((s for s in validated.steps if s.engine == "swap_faces"), None)
    no_path_cmd = swap_step and "path" not in swap_step.params and "cmd" not in swap_step.params
    rec("AI 计划里未知工具被丢弃", "PASS" if unknown_dropped else "FAIL",
        {"validated": vids})
    rec("路径/命令类参数不进入计划", "PASS" if no_path_cmd else "FAIL",
        {"params": swap_step.params if swap_step else {}})
except Exception as exc:
    rec("规划校验", "FAIL", {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()})

# ----------------------------------------------------------------------
# E. 工具白名单
# ----------------------------------------------------------------------
try:
    img = np.full((120, 120, 3), (60, 120, 180), np.uint8)
    ctx = toolcall.ToolContext(image=img, source_path="")
    rej = toolcall.execute_tool("rm -rf", {}, ctx)
    rec("非白名单工具被拒绝", "PASS" if not rej["ok"] else "FAIL", {"summary": rej["summary"]})
    no_src = toolcall.execute_tool("evaluate_quality", {}, ctx)
    rec("无来源照片时质评拒绝", "PASS" if not no_src["ok"] else "FAIL", {"summary": no_src["summary"]})
    schemas = toolcall.tool_schemas()
    names = [s["function"]["name"] for s in schemas]
    rec("Agent 工具白名单清单", "PASS" if names == list(toolcall.AGENT_TOOLS) else "FAIL",
        {"tools": names})
except Exception as exc:
    rec("工具白名单", "FAIL", {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()})

# ----------------------------------------------------------------------
# F. 工作台闭环（假执行器）
# ----------------------------------------------------------------------
try:
    from app.ai.workbench import Workbench, CAP_SWAP, CAP_GEN_IMAGE

    tmp = Path(tempfile.mkdtemp(prefix="hcsp_s7_"))

    def make_image(p: Path) -> None:
        cv2.imwrite(str(p), np.full((64, 64, 3), (60, 140, 200), np.uint8))

    def make_clip(p: Path, frames: int = 10) -> None:
        from app.core import video_write
        w = video_write.open_writer(str(p), 10.0, (64, 64))
        for i in range(frames):
            w.write(np.full((64, 64, 3), ((i * 9) % 255, 80, 140), np.uint8))
        w.release()

    ref, tgt = tmp / "ref.jpg", tmp / "tgt.mp4"
    make_image(ref); make_clip(tgt)

    def fake_ref(_p):
        return {"ok": True, "kind": "image", "faces": 1, "suitable": True, "summary": "ok"}

    def fake_tgt(_p):
        return {"ok": True, "kind": "video", "width": 64, "height": 64, "frames": 10,
                "fps": 10.0, "duration": 1.0, "persons": 1, "summary": "ok"}

    class FakeExec:
        def __init__(self, *, fail_ids=None, verdicts=None):
            self.calls: list[str] = []
            self.fail_ids = set(fail_ids or [])
            self.verdicts = dict(verdicts or {})

        def __call__(self, shot, bench, cancel=None):
            self.calls.append(shot.id)
            if shot.id in self.fail_ids:
                return {"ok": False, "message": f"模拟失败 {shot.id}"}
            out_dir = Path(bench.out_dir) / "shots"
            out_dir.mkdir(parents=True, exist_ok=True)
            verdict = self.verdicts.get(shot.id, "pass") if shot.attempts <= 1 else "pass"
            out = out_dir / f"{shot.id}_a{shot.attempts}.mp4"
            make_clip(out)
            return {"ok": True, "output": str(out),
                    "quality": {"verdict": verdict, "identity": 0.82, "reason": "假质评"},
                    "score": 0.9 if verdict == "pass" else 0.3}

    def build(executor, **kw):
        wb = Workbench(tmp / f"out{len(report['items'])}", name="闭环",
                       executor=executor, analyzer_ref=fake_ref, analyzer_target=fake_tgt, **kw)
        wb.add_reference(str(ref)); wb.add_target(str(tgt))
        wb.set_request("自然换脸"); wb.plan(); wb.confirm()
        return wb

    # F1 合格 → 交付并复验通过
    wb1 = build(FakeExec())
    wb1.execute()
    d1 = wb1.deliver()
    rec("闭环：合格成果交付并复验", "PASS" if d1["verified"] else "FAIL",
        {"verified": d1["verified"], "shots": [s.status for s in wb1.shots]})

    # F2 首轮不达标 → 自动返工后合格交付
    wb2 = build(FakeExec(verdicts={"shot_0001": "retry"}), max_reworks=1)
    wb2.execute()
    d2 = wb2.deliver()
    rework = wb2.shots[0].rework_count
    rec("闭环：首轮不达标触发自动返工并复验", "PASS" if d2["verified"] and rework >= 1 else "FAIL",
        {"rework_count": rework, "verified": d2["verified"]})

    # F3 持续失败 → 镜头失败，不允许交付合格成果
    wb3 = build(FakeExec(fail_ids={"shot_0001"}), max_reworks=0)
    wb3.execute()
    deliver_ok = True
    try:
        wb3.deliver()
    except Exception:
        deliver_ok = False
    rec("闭环：返工耗尽后失败镜头不交付", "PASS" if not deliver_ok and wb3.shots[0].status == "failed" else "FAIL",
        {"shot_status": wb3.shots[0].status, "deliver_raises": not deliver_ok})

    # F4 取消：执行前不调用引擎
    wb4 = build(FakeExec())
    wb4.request_cancel()
    st4 = wb4.execute()
    rec("闭环：执行前取消不调用引擎", "PASS" if st4["stage"] == "cancelled" and not wb4._executor.calls else "FAIL",
        {"stage": st4["stage"], "calls": wb4._executor.calls})

    # F5 生成式阻塞：绝不回退到传统换脸
    class FakeGen:
        def status(self, capability):
            return {"available": False, "reason": "未配置生成式服务", "service": "fake"}
        def generate(self, request):
            return {"ok": False, "available": False, "blocked": True, "message": "未配置"}

    wb5 = Workbench(tmp / "out_gen", name="生成式阻塞", executor=FakeExec(),
                    generative_service=FakeGen(), analyzer_ref=fake_ref, analyzer_target=fake_tgt)
    wb5.add_reference(str(ref)); wb5.add_target(str(tgt))
    wb5.set_request("生成式视频"); wb5.plan(capability=CAP_GEN_IMAGE); wb5.confirm()
    wb5.execute()
    rec("闭环：生成式服务阻塞不回退换脸", "PASS" if wb5.shots[0].status == "blocked" and not wb5._executor.calls else "FAIL",
        {"status": wb5.shots[0].status, "calls": wb5._executor.calls})
except Exception as exc:
    rec("工作台闭环", "FAIL", {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()})

# ----------------------------------------------------------------------
# G. 本地 / 云端 AI 分流
# ----------------------------------------------------------------------
try:
    from app.ai import llama_cpp_client as local_llm
    ok_local, reason_local = local_llm.available()
    rec("本地 llama.cpp 运行时发现", "PASS" if ok_local else "WARN",
        {"available": ok_local, "reason": reason_local, "default_model": local_llm.DEFAULT_MODEL})

    from app.core import paths
    models_dir = paths.MODELS_DIR / "llama"
    local_files = []
    if models_dir.exists():
        local_files = [p.name for p in models_dir.iterdir()]
    rec("本地模型目录登记", "PASS" if models_dir.exists() else "WARN",
        {"dir": str(models_dir), "files": local_files})

    cloud_ok = cloud_llm.llm_available()
    rec("云端文字规划供应商配置", "PASS" if cloud_ok else "WARN",
        {"llm_available": cloud_ok}, "有默认 LLM 供应商且可解析到密钥才算可用")

    from app.core import api_providers
    provs = []
    for item in api_providers.all_configs():
        secret, _src = api_providers.resolve_key(item.key)
        provs.append({"key": item.key, "label": item.label, "provider": item.provider,
                      "has_key": bool(secret), "llm_model": item.llm_model})
    rec("云端 API 供应商登记与密钥状态（不联网）", "PASS" if provs else "WARN",
        {"providers": provs})
except Exception as exc:
    rec("本地/云端分流", "FAIL", {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()})

# ----------------------------------------------------------------------
# H. 真实引擎冒烟：detect_faces
# ----------------------------------------------------------------------
try:
    rng = np.random.default_rng(0)
    img = rng.integers(0, 255, (360, 360, 3), dtype=np.uint8)
    res = registry.get("detect_faces").run(image=img, max_side=640)
    rec("detect_faces 真实调用（合成随机图）", "PASS" if isinstance(res, dict) and "count" in res else "FAIL",
        {"count": res.get("count"), "keys": sorted(res.keys())[:8]})
except Exception as exc:
    rec("detect_faces 真实冒烟", "FAIL", {"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()})

# ----------------------------------------------------------------------
# NOT RUN
# ----------------------------------------------------------------------
for item, reason in [
    ("AI 分析：导入人物/目标照片/视频后真实身份、人数、画面内容与质量判断", "需真实人脸素材与检测/特征模型权重，本机合成图无真实身份可验"),
    ("AI 规划推荐模型与合成参数（云端 LLM 生成）", "本机未配置可用云端 LLM，规则兜底路径已验；AI 规划路径需密钥+外网"),
    ("图片/视频换脸、修复、背景处理在真实素材上的产物", "真实 InSwapper/GFPGAN 权重与人脸素材未在本轮闭环冒烟"),
    ("云端：模型列表、真实图片生成、真实视频生成、超时/断网/错误响应/额度耗尽/密钥失效/代理异常/重试", "需可用云端 API 密钥与外网；本轮仅核对配置登记与错误分类代码路径"),
    ("本地模型接收图片/视频输入并输出结构化方案、CPU 长时运行内存不足不崩溃", "llama.cpp 运行时/权重未就绪，需下载模型后实测"),
    ("质量不合格成果在真实引擎产物上的自动返工收敛", "假执行器验证了闭环状态机；真实模型返工收敛需真实权重复测"),
]:
    mark_not_run(item, reason)

out = EV / "stage7_report.json"
out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print("\n=== report ->", out)
print(json.dumps({k: sum(1 for i in report["items"] if i["status"] == k)
                  for k in ("PASS", "WARN", "FAIL")}, ensure_ascii=False))
print("NOT RUN:", len(report["not_run"]))
