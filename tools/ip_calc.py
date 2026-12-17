# -*- coding: utf-8 -*-
"""IP / 掩码 / CIDR 转换计算工具（收敛 IP&Mask_TO_IP&CIDR_v1.12.py）。

纯计算，无 GUI。输入可来自文件或多行文本框，每行支持：
- 「IP 掩码」/「IP 前缀」/「IP/前缀」/「IP/掩码」
- 单个 IP（按主机地址 /32 或 /128）
- 起止范围「IP - IP」（输出最小覆盖网段与地址数）
- 一行多个条目用逗号/分号分隔；# 与 // 开头为注释行，行尾注释忽略
输出 CIDR 格式与网络地址，导出 txt + Excel/CSV。空输入判失败。
"""
import ipaddress
import re
from pathlib import Path

from core.errors import ConfigError
from core.result_writer import export_rows
from core.tool_base import BaseTool, ParamSpec
from infra.ip_utils import normalize_to_cidr, network_str, detect_ip_version, is_valid_ip


def _strip_comment(line):
    """去掉行尾注释（# 或 // 之后），但不误伤 IPv6 地址里的冒号。"""
    for mark in ("#", "//"):
        idx = line.find(mark)
        if idx >= 0:
            line = line[:idx]
    return line.strip()


def _split_entries(line):
    """一行拆成多个条目：逗号/分号（中英文）分隔。"""
    return [x.strip() for x in re.split(r"[,;，；]", line) if x.strip()]


class IpCalcTool(BaseTool):
    id = "ip_calc"
    name = "IP/CIDR转换计算"
    version = "1.1.0"
    category = "工具类"
    description = "批量把「IP 掩码」「IP/CIDR」、单IP、起止范围转换为 CIDR 并计算网络地址"

    params = [
        ParamSpec(key="input_text", label="直接输入", type="text", multiline=True,
                  span=2, placeholder="每行一个，如 192.0.2.1 255.255.255.0",
                  help="与输入文件二选一；支持单IP、CIDR、IP 掩码、起止范围，"
                       "逗号/分号分隔，# 为注释"),
        ParamSpec(key="input_file", label="输入文件", type="file",
                  ext=".txt", help="每行一个条目，格式同直接输入"),
    ]

    empty_result_ok = False

    result_columns = ["行号", "原始输入", "IP版本", "CIDR格式", "网络地址", "状态", "失败原因"]

    def validate_params(self, params):
        if not str(params.get("input_text") or "").strip() \
                and not str(params.get("input_file") or "").strip():
            return "直接输入与输入文件至少填一个"
        return ""

    def run(self, params, ctx, emit):
        err = self.validate_params(params)
        if err:
            raise ConfigError(err)
        text = str(params.get("input_text") or "")
        source = "直接输入"
        if not text.strip():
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
            source = str(path)

        # 保留原始行号；注释/空行跳过但不打乱定位；一行多条目逐条成行
        numbered = []
        for i, raw_line in enumerate(text.splitlines(), 1):
            cleaned = _strip_comment(raw_line.strip())
            for entry in _split_entries(cleaned):
                numbered.append((i, entry))
        if not numbered:
            raise ConfigError("输入为空（无有效条目）：%s" % source)

        rows = []
        for i, line in numbered:
            if ctx.cancel_event.is_set():
                ctx.log("已取消，剩余条目未转换", level="WARN")
                break
            try:
                cidr, net, version = self._convert(line)
                row = [i, line, version, cidr, net, "成功", ""]
                status = "OK"
            except Exception as e:
                row = [i, line, "", "", "", "失败", str(e)]
                status = "FAIL_PARSE"
            rows.append(row)
            emit("result", {"row": row, "status": status})

        out = ctx.output_dir / "result.txt"
        try:
            with open(str(out), "w", encoding="utf-8-sig", newline="\r\n") as f:  # BOM+CRLF：记事本/Excel 打开中文不乱码
                for r in rows:
                    f.write("\t".join(str(c) for c in r) + "\n")
        except Exception as e:
            ctx.log("result.txt 写入失败：%s" % e, level="ERROR")
        try:
            export_rows(rows, self.result_columns,
                        str(ctx.output_dir / "result.xlsx"))
        except Exception as e:
            ctx.log("结果导出失败（result.txt 与结果表仍可用）：%s" % e,
                    level="ERROR")

        ok = sum(1 for r in rows if r[5] == "成功")
        ctx.log("转换完成：%d 条（%d 成功）-> %s" % (len(rows), ok, out))
        emit("done", {"summary": {"total": len(rows)}})

    @classmethod
    def _convert(cls, line):
        """一条输入 -> (CIDR格式, 网络地址/范围说明, IP版本)。"""
        text = line.strip()
        # 起止范围：IP - IP（两侧都须是合法同版本 IP）
        m = re.match(r"^(\S+)\s*-\s*(\S+)$", text)
        if m and is_valid_ip(m.group(1)) and is_valid_ip(m.group(2)):
            return cls._convert_range(m.group(1), m.group(2))
        cidr = cls._to_cidr(text)
        return cidr, network_str(cidr), detect_ip_version(
            cidr.split("/")[0])

    @staticmethod
    def _convert_range(start, end):
        a = ipaddress.ip_address(start)
        b = ipaddress.ip_address(end)
        if a.version != b.version:
            raise ValueError("起止 IP 版本不一致：%s - %s" % (start, end))
        if int(b) < int(a):
            raise ValueError("起止范围逆序：%s - %s" % (start, end))
        # 最小覆盖网段：summarize 取首段并注明是否精确覆盖
        nets = list(ipaddress.summarize_address_range(a, b))
        count = int(b) - int(a) + 1
        if len(nets) == 1:
            note = "%s（共 %d 个地址）" % (nets[0], count)
            return str(nets[0]), note, "IPv%d" % a.version
        note = "%s ~ %s（共 %d 个地址，覆盖需 %d 个网段）" % (
            start, end, count, len(nets))
        return str(nets[0]), note, "IPv%d" % a.version

    @staticmethod
    def _to_cidr(line):
        """把一条输入归一化为 'ip/prefix'，校验 IP 与前缀合法性。"""
        text = line.strip()
        if "/" in text:
            ip_part, _, mask_part = text.partition("/")
            ip_part, mask_part = ip_part.strip(), mask_part.strip()
            if not is_valid_ip(ip_part):
                raise ValueError("非法 IP 地址：%s" % ip_part)
            if not mask_part:
                raise ValueError("缺少前缀/掩码：%s" % text)
            # IP/掩码 与 IP/前缀 都走 normalize 统一校验
            return normalize_to_cidr(ip_part, mask_part)
        parts = text.split()
        if len(parts) == 1:
            # 单个 IP：主机地址
            if not is_valid_ip(parts[0]):
                raise ValueError("无法识别的 IP 地址：%s" % parts[0])
            return "%s/%d" % (parts[0], 128 if ":" in parts[0] else 32)
        if len(parts) == 2:
            return normalize_to_cidr(parts[0], parts[1])
        raise ValueError("格式无法识别（应为 IP、IP/CIDR、IP 掩码或 IP - IP）：%s"
                         % text)
