# -*- coding: utf-8 -*-
"""工具单测用的假 TaskContext：只收集 log/emit，不连设备、不用真实凭证。"""
import threading
from pathlib import Path


class FakeCtx(object):
    def __init__(self, output_dir):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.raw_dir = self.output_dir / "raw"
        self.cancel_event = threading.Event()
        self.logs = []
        self.messages = []

    def cancelled(self):
        return self.cancel_event.is_set()

    def log(self, msg, level="INFO", ip=None):
        self.logs.append((level, msg))

    def emit(self, type_, payload):
        self.messages.append((type_, payload))

    # 工具 run(params, ctx, emit) 的 emit 与 ctx.emit 共用同一收集器
    def result_rows(self):
        return [p["row"] for t, p in self.messages if t == "result"]

    def result_statuses(self):
        return [p.get("status") for t, p in self.messages if t == "result"]
