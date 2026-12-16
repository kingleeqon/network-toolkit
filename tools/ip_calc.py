# -*- coding: utf-8 -*-
"""IP / 掩码 / CIDR 转换计算工具（收敛 IP&Mask_TO_IP&CIDR_v1.12.py）。

纯计算，无 GUI：输入文件每行「IP 掩码」或「IP/CIDR」，
输出 CIDR 格式与网络地址，并支持导出。空文件/读不了判失败，不报假成功。
"""
from pathlib import Path

from core.errors import ConfigError
from core.tool_base import BaseTool, ParamSpec
from infra.ip_utils import normalize_to_cidr, network_str, detect_ip_version


class IpCalcTool(BaseTool):
    id = "ip_calc"
    name = "IP/CIDR转换计算"
    version = "1.0.0"
    category = "工具类"
    wip = True  # 功能还在开发中
    description = "批量把「IP 掩码」或「IP/CIDR」转换为 CIDR 格式并计算网络地址"

    params = [
        ParamSpec(key="input_file", label="输入文件", type="file", required=True,
                  ext=".txt", help="每行一个：'IP 掩码' 或 'IP/CIDR'（空格/制表符分隔）"),
    ]

    empty_result_ok = False

    result_columns = ["行号", "原始输入", "IP版本", "CIDR格式", "网络地址", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        path = Path(params.get("input_file") or "")
        if not path.is_file():
            raise ConfigError("输入文件不存在：%s" % (path or "(空)"))
        raw = path.read_bytes()
        text = None
        for enc in ("utf-8-sig", "gbk"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ConfigError("输入文件编码无法识别（试过 UTF-8/GBK）：%s" % path)
        # 保留原始行号：空行跳过但不打乱后续行号定位
        numbered = [(i, line.strip())
                    for i, line in enumerate(text.splitlines(), 1) if line.strip()]
        if not numbered:
            raise ConfigError("输入文件为空（无有效行）：%s" % path)

        rows = []
        for i, line in numbered:
            if ctx.cancel_event.is_set():
                ctx.log("已取消，剩余行未转换", level="WARN")
                break
            try:
                cidr = self._to_cidr(line)
                net = network_str(cidr)
                row = [i, line, detect_ip_version(line.split("/")[0].split()[0]),
                       cidr, net, "成功", ""]
                status = "OK"
            except Exception as e:
                row = [i, line, "", "", "", "失败", str(e)]
                status = "FAIL_PARSE"
            rows.append(row)
            emit("result", {"row": row, "status": status})

        out = ctx.output_dir / "result.txt"
        try:
            with open(str(out), "w", encoding="utf-8") as f:
                for r in rows:
                    # 全部列落盘（含状态/失败原因），失败行原因不再丢
                    f.write("\t".join(str(c) for c in r) + "\n")
        except Exception as e:
            ctx.log("result.txt 写入失败：%s" % e, level="ERROR")

        ok = sum(1 for r in rows if r[5] == "成功")
        ctx.log("转换完成：%d 行（%d 成功）-> %s" % (len(rows), ok, out))
        emit("done", {"summary": {"total": len(rows)}})

    @staticmethod
    def _to_cidr(line):
        """把一行输入归一化为 'ip/prefix'，并校验 IP 与前缀合法性。"""
        if "/" in line:
            cidr = line.strip()
            # network_str 会用 ipaddress 严格校验，非法 CIDR 在此提前给出中文原因
            try:
                network_str(cidr)
            except Exception:
                raise ValueError("非法 CIDR：%s" % cidr)
            return cidr
        parts = line.split()
        if len(parts) < 2:
            raise ValueError("缺少掩码/前缀")
        return normalize_to_cidr(parts[0], parts[1])
