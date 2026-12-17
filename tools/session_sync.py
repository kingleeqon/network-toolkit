# -*- coding: utf-8 -*-
"""会话配置项同步（收敛 AutoSessionPassword.py 与 ChangeINFO.py 两个重复脚本）。

从基准 .ini 复制指定配置项（密码、登录脚本、仿真等）到一批 .ini 会话文件。
写操作前自动备份；备份失败绝不覆盖原文件；写回保留原编码与行尾；
基准或目标缺失的字段逐项报出，不再静默跳过后报成功。
"""
import csv
from pathlib import Path

from core.textio import escape_spreadsheet_row
from core.errors import ConfigError
from core.tool_base import BaseTool, ParamSpec
from infra.ini_utils import (
    backup_ini, extract_field, iter_ini_files, read_ini, read_ini_with_encoding,
    replace_fields_detailed, write_ini_atomic,
)

# 需要同步的配置项（合并原两个脚本的 target_configs）
_SYNC_FIELDS = ["password", "login_script", "session_password_saved",
                "pre_connect", "emulation", "initial_cr"]


class SessionSyncTool(BaseTool):
    id = "session_sync"
    name = "会话配置同步"
    version = "1.0.0"
    category = "会话管理类"
    wip = True  # 功能还在开发中
    description = "从基准 .ini 复制密码/登录脚本等配置项到批量会话文件（改前自动备份）"

    params = [
        ParamSpec(key="base_file", label="基准配置文件", type="file", required=True,
                  ext=".ini", help="包含正确配置的基准 .ini"),
        ParamSpec(key="folder", label="目标会话目录", type="dir", required=True,
                  help="需要修改的会话 .ini 所在目录"),
    ]

    # 离线批处理：0 行说明没跑成（基准读不了/目录无文件），必须判失败
    empty_result_ok = False

    result_columns = ["文件名", "修改项数", "未同步字段", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        base = Path(params.get("base_file") or "")
        folder = Path(params.get("folder") or "")
        if not str(base) or not base.is_file():
            raise ConfigError("基准配置文件不存在：%s" % (base or "(空)"))
        if not folder.is_dir():
            raise ConfigError("目标会话目录不存在：%s" % (folder or "(空)"))

        base_content = read_ini(base)
        if base_content is None:
            raise ConfigError("基准文件无法读取：%s" % base)

        # 从基准文件提取各配置项的值；缺失的逐项 WARN，不假装全同步了
        base_values = {}
        missing_in_base = []
        for field in _SYNC_FIELDS:
            val = extract_field(base_content, field)
            if val is not None:
                base_values[field] = val
            else:
                missing_in_base.append(field)
        if missing_in_base:
            ctx.log("基准文件缺少以下配置项，将不会同步：%s"
                    % "、".join(missing_in_base), level="WARN")
        if not base_values:
            raise ConfigError("基准文件中未找到任何可同步的配置项：%s" % base)

        base_resolved = base.resolve()
        files = [p for p in iter_ini_files(folder, recursive=True)
                 if p.resolve() != base_resolved]
        if not files:
            raise ConfigError("目标目录下未找到 .ini 会话文件（基准文件本身不算）：%s" % folder)

        ctx.log("将同步 %d 个配置项到 %d 个会话文件" % (len(base_values), len(files)))

        results = []

        def record(row, status):
            results.append(row)
            emit("result", {"row": row, "status": status})

        for path in files:
            if ctx.cancel_event.is_set():
                ctx.log("已取消，剩余 %d 个文件未处理"
                        % (len(files) - len(results)), level="WARN")
                break
            content, encoding = read_ini_with_encoding(path)
            if content is None:
                record([path.name, 0, "", "失败", "无法读取/解码"], "FAIL_PARSE")
                continue
            try:
                new_content, changed, missing = replace_fields_detailed(
                    content, base_values)
            except ValueError as e:
                record([path.name, 0, "", "失败", str(e)], "FAIL_PARSE")
                continue
            if not changed:
                record([path.name, 0, "、".join(missing), "失败",
                        "目标文件缺少全部待同步字段，未修改"], "FAIL_PARSE")
                continue
            # 备份失败绝不覆盖原文件
            if backup_ini(path) is None:
                record([path.name, 0, "、".join(missing), "失败",
                        "备份失败，已跳过（原文件未修改）"], "FAIL_OUTPUT")
                continue
            try:
                write_ini_atomic(path, new_content, encoding)
            except Exception as e:
                record([path.name, 0, "、".join(missing), "失败",
                        "写入失败（原文件未修改）：%s" % e], "FAIL_OUTPUT")
                continue
            if missing:
                record([path.name, len(changed), "、".join(missing), "部分成功",
                        "目标文件缺少这些字段，未同步"], "PARTIAL_OK")
            else:
                record([path.name, len(changed), "", "成功", ""], "OK")

        out = ctx.output_dir / "result.csv"
        try:
            with open(str(out), "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(escape_spreadsheet_row(self.result_columns))
                w.writerows([escape_spreadsheet_row(r) for r in results])
        except Exception as e:
            ctx.log("result.csv 写入失败：%s" % e, level="ERROR")

        ok = sum(1 for r in results if r[3] == "成功")
        partial = sum(1 for r in results if r[3] == "部分成功")
        ctx.log("同步完成：处理 %d 个文件（成功 %d / 部分成功 %d / 失败 %d）-> %s"
                "（原文件已备份至 _backup）"
                % (len(results), ok, partial, len(results) - ok - partial, out))
        emit("done", {"summary": {"total": len(results)}})
