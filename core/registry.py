# -*- coding: utf-8 -*-
"""工具注册中心（对应 PRD FR-101）。

扫描 tools/ 目录，自动发现 BaseTool 子类；单个工具加载失败不影响整体启动。

安全约束：只加载项目根 tool_allowlist.json 登记的模块。这是攻击面 A2 的
最小防护，丢一个 .py 进 tools/ 不再自动执行其顶层代码。注意这是软约束：
能写项目目录的人也能改白名单；硬约束需代码目录只读 ACL（见 SECURITY_DESIGN.md）。
开发调试可用 NETWORK_TOOLKIT_DEV=1 绕过白名单。
"""
import importlib
import importlib.util
import inspect
import json
import logging
import os
import sys
from pathlib import Path
from typing import Dict, List, Tuple

from core.textio import load_json_adaptive
from core.tool_base import BaseTool

logger = logging.getLogger(__name__)

ALLOWLIST_FILE = "tool_allowlist.json"
DEV_MODE_ENV = "NETWORK_TOOLKIT_DEV"


def _load_allowlist(tools_dir):
    """读白名单 → (允许的模块名集合, 错误信息)。错误时返回空集合（fail-closed）。"""
    path = Path(tools_dir).parent / ALLOWLIST_FILE
    if not path.exists():
        return set(), "工具白名单缺失：%s" % path
    try:
        data = load_json_adaptive(path)  # 白名单可能被记事本 GBK 保存
        mods = data.get("modules") or []
        if not isinstance(mods, list):
            return set(), "工具白名单 modules 必须是数组"
        return set(str(m) for m in mods if str(m)), None
    except Exception as exc:
        return set(), "工具白名单解析失败：%s: %s" % (type(exc).__name__, exc)


def _iter_tool_modules(tools_dir):
    for path in sorted(Path(tools_dir).glob("*.py")):
        if path.name.startswith("_"):
            continue
        yield path


# 左侧工具树的分类显示顺序（未列出的排在后面，按名称排）
CATEGORY_ORDER = ["采集分析类", "检测类", "会话管理类", "解析类", "检查类", "工具类", "示例"]


class Registry:
    def __init__(self, tools_dir):
        self.tools_dir = Path(tools_dir)
        self.tools = []          # List[BaseTool 实例]
        self.load_errors = []    # List[Tuple[文件名, 错误信息]]

    def discover(self):
        self.tools = []
        self.load_errors = []
        if not self.tools_dir.exists():
            self.load_errors.append((str(self.tools_dir), "工具目录不存在"))
            return self

        allowed, allow_err = _load_allowlist(self.tools_dir)
        dev_mode = str(os.environ.get(DEV_MODE_ENV, "")).strip() in ("1", "true", "True")
        if allow_err and not dev_mode:
            # fail-closed：白名单缺失/损坏时不加载任何工具，
            # 而不是退回"全部放行"（那等于没有白名单）
            self.load_errors.append((ALLOWLIST_FILE, allow_err))
            logger.error("工具白名单不可用，已拒绝加载全部工具：%s", allow_err)
            return self
        if allow_err:
            logger.warning("开发模式绕过白名单错误：%s", allow_err)

        seen_ids = {}
        for path in _iter_tool_modules(self.tools_dir):
            if not dev_mode and path.stem not in allowed:
                # 未登记的 .py：不 import，其顶层代码不会执行
                msg = "未登记在 %s，拒绝加载" % ALLOWLIST_FILE
                self.load_errors.append((path.name, msg))
                logger.warning("拒绝加载未登记的工具模块 %s", path.name)
                continue
            mod_name = "tools." + path.stem
            try:
                if mod_name in sys.modules:
                    mod = importlib.reload(sys.modules[mod_name])
                else:
                    mod = importlib.import_module(mod_name)
            except Exception as exc:
                msg = "%s: %s" % (type(exc).__name__, exc)
                self.load_errors.append((path.name, msg))
                logger.warning("工具模块加载失败 %s -> %s", path.name, msg)
                continue

            for _, obj in inspect.getmembers(mod, inspect.isclass):
                if not issubclass(obj, BaseTool) or obj is BaseTool:
                    continue
                # 只注册本模块定义的类：import 进来的 BaseTool 子类
                # 会在每个模块重复注册（F14）
                if getattr(obj, "__module__", "") != mod.__name__:
                    continue
                if inspect.isabstract(obj):
                    continue
                if getattr(obj, "id", "") == "":
                    continue
                try:
                    inst = obj()
                except Exception as exc:
                    self.load_errors.append((path.name, "实例化失败 %s" % exc))
                    continue

                tid = inst.id
                if tid in seen_ids:
                    n = seen_ids[tid]
                    new_id = "%s_%d" % (tid, n)
                    while new_id in seen_ids:  # 生成的新 id 也不能再撞
                        n += 1
                        new_id = "%s_%d" % (tid, n)
                    logger.warning("工具 id 冲突：%s 已存在，重命名为 %s", tid, new_id)
                    self.load_errors.append((path.name, "id 冲突：%s -> %s" % (tid, new_id)))
                    inst.id = new_id
                    seen_ids[tid] = n + 1
                    seen_ids[new_id] = 1
                else:
                    seen_ids[tid] = 1
                self.tools.append(inst)

        # 与 Python UI 工具树一致的分类顺序（此前按分类名字符串排，
        # Rust manifest 顺序与 Python UI 不一致）
        order = {name: i for i, name in enumerate(CATEGORY_ORDER)}
        self.tools.sort(key=lambda t: (order.get(t.category, 99),
                                       t.category, t.name))
        return self

    def get(self, tool_id):
        for t in self.tools:
            if t.id == tool_id:
                return t
        return None

    def by_category(self):
        """按分类分组，并按 CATEGORY_ORDER 排序。

        左侧树默认按注册顺序排，"采集分析类"会掉到最底部，760 高的窗口
        只露得出 3 个工具，"设备配置备份"还得滚动才看得到。把常用的
        采集/分析类提到最前面。
        """
        grouped = {}
        for t in self.tools:
            grouped.setdefault(t.category, []).append(t)
        order = {name: i for i, name in enumerate(CATEGORY_ORDER)}
        return dict(sorted(grouped.items(),
                           key=lambda kv: (order.get(kv[0], 99), kv[0])))
