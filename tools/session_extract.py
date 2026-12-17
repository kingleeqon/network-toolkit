# -*- coding: utf-8 -*-
"""SecureCRT 会话信息提取（收敛 IniToNameandIP.py、getIpHostname.py、filesToexcel.py）。

从 .ini 会话文件提取 Username/Hostname/协议/端口，导出 Excel
（无 openpyxl 降级 CSV）。不依赖 pandas；结果行先 emit 再落盘。

第二批完善：结果带相对路径（同名会话可区分、可回溯到具体文件），
字段补齐协议与端口；_backup 目录排除与扩展名大小写不敏感
由 ini_utils.iter_ini_files 保证。
"""
from pathlib import Path

from core.errors import ConfigError
from core.result_writer import export_rows
from core.tool_base import BaseTool, ParamSpec
from infra.ini_utils import read_ini, extract_field, extract_port, iter_ini_files

_MODES = ("主机信息", "仅文件名")


class SessionExtractTool(BaseTool):
    id = "session_extract"
    name = "会话信息提取"
    version = "1.1.0"
    category = "解析类"
    description = "从 SecureCRT .ini 会话文件提取 Username/Hostname/协议/端口，导出 Excel"

    params = [
        ParamSpec(key="folder", label="会话目录", type="dir", required=True,
                  help="包含 .ini 会话文件的目录（可递归）"),
        ParamSpec(key="mode", label="提取内容", type="choice", default="主机信息",
                  options=[
                      {"label": "主机信息", "value": "主机信息"},
                      {"label": "仅文件名", "value": "仅文件名"},
                  ],
                  help="主机信息：文件名+相对路径+Username+Hostname+协议+端口；"
                       "仅文件名：只列文件名与相对路径"),
    ]

    empty_result_ok = False

    result_columns = ["文件名", "相对路径", "Username", "Hostname",
                      "协议", "端口", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        folder = Path(params.get("folder") or "")
        mode = params.get("mode", "主机信息")
        if mode not in _MODES:
            raise ConfigError("提取内容非法：%r（可选：%s）" % (mode, "、".join(_MODES)))
        if not folder.is_dir():
            raise ConfigError("会话目录不存在：%s" % (folder or "(空)"))

        files = iter_ini_files(folder, recursive=True)
        if not files:
            raise ConfigError("目录下未找到 .ini 文件：%s" % folder)

        rows = []
        for path in files:
            if ctx.cancel_event.is_set():
                ctx.log("已取消，剩余文件未提取", level="WARN")
                break
            name = path.stem
            try:
                rel = str(path.relative_to(folder))
            except ValueError:
                rel = path.name
            if mode == "仅文件名":
                row, status = [name, rel, "", "", "", "", "成功", ""], "OK"
            else:
                content = read_ini(path)
                if content is None:
                    # 数据列留空，原因进失败原因列，不污染数据列
                    row, status = [name, rel, "", "", "", "",
                                   "失败", "无法读取/解码"], "FAIL_PARSE"
                else:
                    username = extract_field(content, "username")
                    hostname = extract_field(content, "hostname")
                    protocol = extract_field(content, "protocol")
                    port = extract_port(content)
                    missing = [label for label, val in
                               (("Username", username), ("Hostname", hostname))
                               if not val]
                    if missing:
                        row = [name, rel, username or "未找到",
                               hostname or "未找到", protocol or "",
                               port or "", "部分成功",
                               "未找到：%s" % "、".join(missing)]
                        status = "PARTIAL_OK"
                    else:
                        row, status = [name, rel, username, hostname,
                                       protocol or "", port or "",
                                       "成功", ""], "OK"
            rows.append(row)
            emit("result", {"row": row, "status": status})

        out_path = None
        try:
            out_path = export_rows(rows, self.result_columns,
                                   str(ctx.output_dir / "result.xlsx"))
        except Exception as e:
            ctx.log("结果导出失败（结果行已在结果表与 result.json 中）：%s" % e,
                    level="ERROR")
        ctx.log("提取完成：%d 个文件 -> %s" % (len(rows), out_path or "(导出失败)"))
        emit("done", {"summary": {"total": len(rows)}})
