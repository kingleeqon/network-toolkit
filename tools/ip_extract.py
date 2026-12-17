# -*- coding: utf-8 -*-
"""接口 IP / 管理口 / 环回口 提取工具（收敛 getIp.py 与 extract_ips.py 两者）。

离线解析配置文件（.txt/.cfg/.conf/.log 等），输出 Excel（无 openpyxl 降级 CSV）：
- 模式「接口地址」：提取每个接口的 IP/CIDR + VRRP 网关（原 extract_ips.py 超集）
- 模式「管理/环回」：提取管理口与环回口地址（原 getIp.py）

不依赖 pandas（README 约定依赖可选）；结果行先 emit 再落盘，
导出失败也不会把已解析数据弄丢。
"""
from pathlib import Path

from core.errors import ConfigError
from core.result_writer import export_rows
from core.tool_base import BaseTool, ParamSpec
from infra.vendor_parser import (
    detect_vendor, extract_interface_ips, extract_mgmt_loopback,
)

CONFIG_EXTS = {".txt", ".cfg", ".conf", ".log", ".config"}
_MODES = ("接口地址", "管理/环回口")


def _read_config(path):
    """配置文本编码自适应：UTF-8(BOM) -> GBK -> latin-1 兜底，不吞中文。"""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


class IpExtractTool(BaseTool):
    id = "ip_extract"
    name = "接口IP/管理口提取"
    version = "1.1.0"
    category = "解析类"
    description = "离线解析设备配置文件，提取接口IP/CIDR、VRRP网关或管理口/环回口地址，导出 Excel"

    params = [
        ParamSpec(key="folder", label="配置文件目录", type="dir", required=True,
                  help="包含设备配置文件的目录（.txt/.cfg/.conf/.log 等）"),
        ParamSpec(key="mode", label="提取模式", type="choice", default="接口地址",
                  options=[
                      {"label": "接口地址", "value": "接口地址"},
                      {"label": "管理/环回口", "value": "管理/环回口"},
                  ],
                  help="接口地址：接口IP/CIDR+VRRP网关；管理/环回口：管理口与环回口地址"),
    ]

    # 离线解析：0 行说明没解析出任何东西，必须判失败而不是报成功
    empty_result_ok = False

    # 相对路径列：递归目录下同名配置文件靠它区分，不再只用 stem 撞名
    result_columns = ["设备名", "相对路径", "厂商", "接口", "地址段", "网关",
                      "IP版本", "网关类型", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        folder = Path(params.get("folder") or "")
        mode = params.get("mode", "接口地址")
        if mode not in _MODES:
            raise ConfigError("提取模式非法：%r（可选：%s）" % (mode, "、".join(_MODES)))
        if not folder.is_dir():
            raise ConfigError("配置文件目录不存在：%s" % (folder or "(空)"))

        # 排除 _backup（本工具备份）与 output（历史结果）子目录，
        # 否则备份/旧产物会被当配置重复解析
        files = sorted(
            (p for p in folder.rglob("*")
             if p.is_file() and p.suffix.lower() in CONFIG_EXTS
             and "_backup" not in p.relative_to(folder).parts[:-1]
             and "output" not in p.relative_to(folder).parts[:-1]),
            key=lambda p: str(p).lower())
        if not files:
            raise ConfigError("目录下未找到配置文件（%s）：%s"
                               % ("/".join(sorted(CONFIG_EXTS)), folder))

        ctx.log("开始解析 %d 个配置文件，模式=%s" % (len(files), mode))

        def worker(path):
            """返回 [(row, status), ...]，单文件多行。"""
            content = _read_config(path)
            device_name = path.stem
            try:
                rel = str(path.relative_to(folder))
            except ValueError:
                rel = path.name
            vendor = detect_vendor(content)

            if mode == "接口地址":
                rows = []
                for cfg in extract_interface_ips(content, vendor):
                    rows.append(([
                        device_name, rel, vendor.upper(), cfg["interface"], cfg["cidr"],
                        cfg["gateway"], "IPv%d" % cfg["version"],
                        "VRRP虚拟IP" if cfg["has_vrrp"] else "接口IP", "成功", "",
                    ], "OK"))
                if not rows:
                    rows.append(([device_name, rel, vendor.upper(), "", "", "", "", "",
                                  "部分成功", "未提取到接口地址"], "PARTIAL_OK"))
                return rows
            result = extract_mgmt_loopback(content)
            # 管理口与环回口各占一行，列义与接口地址模式一致：
            # 接口=类别，地址段=地址，网关类型标明地址类别。
            # 以前两类地址塞进「接口/地址段/网关」三列复用，列义混乱。
            rows = []
            for label, addrs in (("管理口", result["管理地址"]),
                                 ("环回口", result["环回口地址"])):
                if addrs:
                    for addr in addrs:
                        rows.append(([device_name, rel, result["vendor"].upper(),
                                      label, addr, "", "", label + "地址",
                                      "成功", ""], "OK"))
                else:
                    rows.append(([device_name, rel, result["vendor"].upper(),
                                  label, "未找到", "", "", label + "地址",
                                  "部分成功", "未找到%s地址" % label],
                                 "PARTIAL_OK"))
            return rows

        all_rows = []
        for i, path in enumerate(files, 1):
            if ctx.cancel_event.is_set():
                ctx.log("已取消，剩余 %d 个文件未解析" % (len(files) - i + 1),
                        level="WARN")
                break
            emit("progress", {"current": i, "total": len(files)})
            try:
                out = worker(path)
            except Exception as e:
                ctx.log("%s 解析失败: %s" % (path.name, e), level="WARN")
                try:
                    rel = str(path.relative_to(folder))
                except ValueError:
                    rel = path.name
                out = [([path.stem, rel, "", "", "", "", "", "", "失败", str(e)],
                        "FAIL_PARSE")]
            # 先 emit 再落盘：导出环节出任何问题，已解析行都不会丢
            for row, status in out:
                all_rows.append(row)
                emit("result", {"row": row, "status": status})

        out_path = None
        try:
            out_path = export_rows(all_rows, self.result_columns,
                                   str(ctx.output_dir / "result.xlsx"))
        except Exception as e:
            ctx.log("结果导出失败（结果行已在结果表与 result.json 中）：%s" % e,
                    level="ERROR")
        ctx.log("解析完成：%d 个文件，%d 条记录 -> %s"
                % (len(files), len(all_rows), out_path or "(导出失败)"))
        emit("done", {"summary": {"total": len(all_rows), "files": len(files),
                                  "records": len(all_rows)}})
