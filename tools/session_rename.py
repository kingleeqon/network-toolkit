# -*- coding: utf-8 -*-
"""会话 Hostname 批量修改（收敛 MatchFilesnameChangeIP.py）。

按清单（Excel/CSV，三列：文件名、旧值、新值）批量修改 .ini 会话的 Hostname。
写操作前自动备份到 _backup 目录；备份失败绝不覆盖原文件。

止血批校验：旧值必须与 ini 现值一致才改（清单错位/过期不会批量改错）；
新值拒绝空/nan/非法主机名；文件名拒绝路径分隔符与 ..，写不出目标目录。
"""
import csv
import ipaddress
import re
from pathlib import Path

from core.textio import escape_spreadsheet_row
from core.errors import ConfigError
from core.tool_base import BaseTool, ParamSpec
from infra.ini_utils import (
    backup_ini, extract_field, read_ini_with_encoding,
    replace_fields_detailed, write_ini_atomic,
)

# Windows 保留设备名，作文件名会写到设备上而不是文件
_RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {
    "%s%d" % (prefix, i) for prefix in ("com", "lpt") for i in range(1, 10)}

_HOSTNAME_RE = re.compile(
    r"^[A-Za-z0-9_]([A-Za-z0-9_-]*[A-Za-z0-9_])?"
    r"(\.[A-Za-z0-9_]([A-Za-z0-9_-]*[A-Za-z0-9_])?)*$")


def _clean_cell(value):
    """清单单元格归一化：None/NaN/空 -> ""，数字型 22.0 -> "22"，其余 strip。"""
    if value is None:
        return ""
    if isinstance(value, float):
        if value != value:  # NaN
            return ""
        if value == int(value):
            return str(int(value))
        return str(value)
    text = str(value).strip()
    if text.lower() in ("nan", "none", "nat"):
        return ""
    return text


def _valid_hostname(value):
    """新值必须是合法 IP 或主机名：拒绝空格、等号、控制字符等会写坏 ini 的内容。"""
    if not value or len(value) > 253:
        return False
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        pass
    return bool(_HOSTNAME_RE.match(value))


def _safe_ini_path(folder, file_name):
    """清单文件名 -> 目标目录内的 .ini 路径；不安全返回 (None, 原因)。

    只接受裸文件名（可带 .ini 后缀）：含路径分隔符、盘符、.. 一律拒绝，
    解析后的真实路径还必须落在目标目录内（防符号链接穿出）。
    """
    name = (file_name or "").strip()
    if not name:
        return None, "文件名为空"
    if name.lower().endswith(".ini"):
        name = name[:-4]
    if (not name or "/" in name or "\\" in name or ":" in name
            or name in (".", "..") or name.startswith(".")
            or any(ord(c) < 32 for c in name)):
        return None, "文件名不合法（只允许裸文件名，不允许路径）：%s" % file_name
    if name.lower() in _RESERVED_NAMES:
        return None, "文件名是 Windows 保留名：%s" % file_name
    folder_resolved = Path(folder).resolve()
    target = (folder_resolved / ("%s.ini" % name)).resolve()
    if folder_resolved not in target.parents:
        return None, "目标路径超出会话目录，已拒绝：%s" % file_name
    return target, ""


class SessionRenameTool(BaseTool):
    id = "session_rename"
    name = "会话Hostname修改"
    version = "1.0.0"
    category = "会话管理类"
    wip = True  # 功能还在开发中
    description = "按清单批量修改 SecureCRT 会话文件的 Hostname（改前自动备份）"

    params = [
        ParamSpec(key="folder", label="会话目录", type="dir", required=True,
                  help="包含 .ini 会话文件的目录"),
        ParamSpec(key="manifest", label="修改清单", type="file", required=True,
                  ext=".xlsx;.csv",
                  help="三列：文件名(不含扩展名)、旧值、新值（首行为表头）"),
    ]

    # 离线批处理：0 行说明清单没读成/为空，必须判失败
    empty_result_ok = False

    result_columns = ["文件名", "旧值", "新值", "状态", "失败原因"]

    def run(self, params, ctx, emit):
        folder = Path(params.get("folder") or "")
        if not folder.is_dir():
            raise ConfigError("会话目录不存在：%s" % (folder or "(空)"))
        rows = self._load_manifest(params.get("manifest"), ctx)
        if not rows:
            raise ConfigError("修改清单为空（除表头外无数据行）：%s"
                               % params.get("manifest"))

        results = []

        def record(row, status):
            results.append(row)
            emit("result", {"row": row, "status": status})

        for file_name, old_val, new_val in rows:
            if ctx.cancel_event.is_set():
                ctx.log("已取消，剩余 %d 条未处理"
                        % (len(rows) - len(results)), level="WARN")
                break
            ini_path, err = _safe_ini_path(folder, file_name)
            if err:
                record([file_name, old_val, new_val, "失败", err], "FAIL_PARSE")
                continue
            if not old_val:
                record([file_name, old_val, new_val, "失败",
                        "旧值为空，无法校验现值，已跳过"], "FAIL_PARSE")
                continue
            if not _valid_hostname(new_val):
                record([file_name, old_val, new_val, "失败",
                        "新值不是合法 IP/主机名（空、nan 或含非法字符），已跳过"],
                       "FAIL_PARSE")
                continue
            if not ini_path.is_file():
                record([file_name, old_val, new_val, "失败", "文件不存在"],
                       "FAIL_PARSE")
                continue
            content, encoding = read_ini_with_encoding(ini_path)
            if content is None:
                record([file_name, old_val, new_val, "失败", "无法读取/解码"],
                       "FAIL_PARSE")
                continue
            current = extract_field(content, "hostname")
            if current is None:
                record([file_name, old_val, new_val, "失败",
                        "ini 中无 Hostname 字段，未修改"], "FAIL_PARSE")
                continue
            if current.strip().lower() != old_val.strip().lower():
                record([file_name, old_val, new_val, "失败",
                        "旧值与现值不一致（现值：%s），疑似清单过期，已跳过" % current],
                       "FAIL_PARSE")
                continue
            new_content, changed, _missing = replace_fields_detailed(
                content, {"hostname": new_val})
            if not changed:
                record([file_name, old_val, new_val, "失败",
                        "Hostname 字段替换未生效，未修改"], "FAIL_PARSE")
                continue
            # 备份失败绝不覆盖原文件
            if backup_ini(ini_path) is None:
                record([file_name, old_val, new_val, "失败",
                        "备份失败，已跳过（原文件未修改）"], "FAIL_OUTPUT")
                continue
            try:
                write_ini_atomic(ini_path, new_content, encoding)
            except Exception as e:
                record([file_name, old_val, new_val, "失败",
                        "写入失败（原文件未修改）：%s" % e], "FAIL_OUTPUT")
                continue
            record([file_name, old_val, new_val, "成功", ""], "OK")

        out = ctx.output_dir / "result.csv"
        try:
            with open(str(out), "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(escape_spreadsheet_row(self.result_columns))
                w.writerows([escape_spreadsheet_row(r) for r in results])
        except Exception as e:
            ctx.log("result.csv 写入失败：%s" % e, level="ERROR")

        ok = sum(1 for r in results if r[3] == "成功")
        ctx.log("修改完成：处理 %d 个会话（成功 %d / 失败 %d）-> %s"
                "（原文件已备份至 _backup）"
                % (len(results), ok, len(results) - ok, out))
        emit("done", {"summary": {"total": len(results)}})

    @staticmethod
    def _load_manifest(path, ctx):
        """读清单（首行表头）-> [(文件名, 旧值, 新值)]。读不了抛错，不返回空表装成功。

        CSV 用标准库（无 pandas 也能读）；xlsx 用 openpyxl；老 .xls 才需要 pandas。
        """
        if not path or not Path(path).is_file():
            raise ConfigError("修改清单不存在：%s" % (path or "(空)"))
        suffix = Path(path).suffix.lower()
        raw_rows = []
        if suffix == ".csv":
            text = None
            for enc in ("utf-8-sig", "gbk"):
                try:
                    text = Path(path).read_text(encoding=enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None:
                raise ConfigError("清单 CSV 编码无法识别（试过 UTF-8/GBK）：%s" % path)
            raw_rows = list(csv.reader(text.splitlines()))
        elif suffix == ".xlsx":
            try:
                from openpyxl import load_workbook
            except ImportError:
                raise ConfigError("缺少 openpyxl，无法读取 xlsx 清单；"
                                   "请安装 openpyxl 或把清单另存为 CSV")
            wb = load_workbook(str(path), read_only=True, data_only=True)
            try:
                ws = wb.active
                raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]
            finally:
                wb.close()
        elif suffix == ".xls":
            try:
                import pandas as pd
            except ImportError:
                raise ConfigError("缺少 pandas，无法读取老格式 .xls 清单；"
                                   "请另存为 .xlsx 或 CSV")
            df = pd.read_excel(path, header=None)
            raw_rows = df.values.tolist()
        else:
            raise ConfigError("清单格式不支持（仅 .xlsx/.xls/.csv）：%s" % path)

        rows = []
        for raw in raw_rows[1:]:  # 首行表头
            cells = [_clean_cell(c) for c in (list(raw) + ["", "", ""])[:3]]
            if not any(cells):
                continue  # 全空行跳过
            rows.append(tuple(cells))
        return rows
