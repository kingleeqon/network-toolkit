# -*- coding: utf-8 -*-
"""接口 CRC 对比分析（收敛 ALL_CHECK_CRC-2.py，复用 infra/vendor_parser）。

对比昨日/今日两个目录下的接口采集日志，按接口汇总 CRC 值并计算差值，
输出 Excel（含日期列，供 CRC 趋势分析按天累积）。
支持华为/中兴/锐捷/华三/思科/烽火(交换机)/迪普(防火墙)。
"""
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from core.errors import ConfigError
from core.tool_base import BaseTool, ParamSpec
from infra.vendor_parser import (detect_vendor, extract_crc_info,
                                 extract_interface_desc)

# 厂商中文名
_VENDOR_NAMES = {
    "huawei": "华为", "zte": "中兴", "ruijie": "锐捷", "h3c": "华三",
    "cisco": "思科", "fiberhome": "烽火(交换机)", "dptech": "迪普(防火墙)",
    "unknown": "未知",
}

# 结果表最多展示的「CRC 变化接口」行数（全量明细始终在 Excel 中）
_MAX_RESULT_ROWS = 5000

# Excel 落盘列（比结果表多一列「日期」，供趋势分析按天累积）
# Excel 落盘列（日期放最后：界面/Excel 打开先看数据，趋势分析按列名取日期不受影响）
_EXCEL_COLUMNS = ["设备名称", "接口名称", "今日CRC值", "昨日CRC值", "CRC差值", "厂商",
                  "备注", "日期"]

# CRC 差值超过这个值才在「备注」里写上接口描述（方便直接看出是哪个口出问题）
REMARK_CRC_DIFF = 1000


def _guess_date(dir_path):
    """从目录名解析日期（形如 2026-10-28 / 20261028），失败返回今天。"""
    name = Path(dir_path).name
    m = re.search(r"(20\d{2})[-_]?(\d{1,2})[-_]?(\d{1,2})", name)
    if m:
        try:
            return "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    return datetime.now().strftime("%Y-%m-%d")


def _latest_two_day_dirs(root):
    """取根目录下最近两个「YYYY-MM-DD」子目录 → (昨日目录, 今日目录)；不够两个返回 None。

    归档结构是 <根>/<日期>/<设备名>.log，定时任务每天跑都想比"最近两天"，
    所以按日期目录名排序取最后两个，不用每天改参数。
    """
    base = Path(root)
    if not base.is_dir():
        return None
    days = [p for p in base.iterdir()
            if p.is_dir() and re.fullmatch(r"20\d{2}-\d{2}-\d{2}", p.name)]
    if len(days) < 2:
        return None
    days.sort(key=lambda p: p.name)
    return days[-2], days[-1]


# —— 紧凑索引：界面回退路径与 scripts/backfill_crc_index.py 共用 ——
_COMPACT_COLS = ["设备名称", "接口名称", "今日CRC值", "昨日CRC值",
                 "CRC差值", "厂商", "备注"]


def _compact_num(x):
    """整数列若混过空值会变 float，读回来带 .0，显示前归一成整数。"""
    try:
        f = float(x)
        return int(f) if f == int(f) else x
    except (TypeError, ValueError):
        return x


def build_compact_from_excel(path):
    """从 xlsx 全量明细生成紧凑内容 → (rows, total, changed)。

    只在这里定义一次口径：界面回退读 Excel、批量补索引脚本都走它。
    """
    import pandas as pd
    df = pd.read_excel(str(path))
    # 空单元格（差值没超 1000 的行备注为空）会被 pandas 读成 NaN，
    # 且 NaN 是真值，`or ""` 拦不住，不清掉界面上会显示成 "nan"
    df = df.fillna("")
    if "CRC差值" not in df.columns:
        return [], 0, 0
    for c in _COMPACT_COLS:
        if c not in df.columns:
            df[c] = ""
    total = len(df)
    diff = pd.to_numeric(df["CRC差值"], errors="coerce").fillna(0)
    mask = diff != 0
    changed = int(mask.sum())
    sub = df[mask].copy()
    sub["_abs"] = diff[mask].abs()
    sub = sub.sort_values("_abs", ascending=False).head(_MAX_RESULT_ROWS)
    # 向量化过滤/排序：原先 iterrows 逐行跑 5.8 万次要 1.1s，这里约 5ms
    rows = [[r[0], r[1], _compact_num(r[2]), _compact_num(r[3]),
             _compact_num(r[4]), r[5], r[6] or "", "成功", ""]
            for r in sub[_COMPACT_COLS].values.tolist()]
    return rows, total, changed


def write_compact_json(xlsx_path, columns, rows, total, changed, date_str):
    """写「变化接口」紧凑 JSON（.tmp + 原子替换），返回目标路径。"""
    target = Path(xlsx_path).with_suffix(".json")
    payload = {"version": 1, "columns": list(columns),
               "rows": [list(r) for r in rows],
               "total": int(total), "changed": int(changed),
               "date": date_str}
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, default=str),
                       encoding="utf-8")
        os.replace(str(tmp), str(target))
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    return target


class CrcCompareTool(BaseTool):
    id = "crc_compare"
    name = "接口CRC对比分析"
    version = "1.1.1"
    category = "采集分析类"
    description = "对比昨日/今日接口采集日志，按接口汇总 CRC 值并计算差值（结果按日期落盘，供趋势分析）"

    params = [
        ParamSpec(key="auto_root", label="自动取最近两日（根目录，可选）", type="dir",
                  required=False,
                  help="填了它就不用选下面两个目录：自动取该根目录下最近两个日期子目录"
                       "（形如 2026-11-03）。定时任务建议用这个——每天自动对比最近两天"),
        ParamSpec(key="yesterday_dir", label="昨日日志目录", type="dir", required=False,
                  help="时间1（昨日）接口采集日志目录"),
        ParamSpec(key="today_dir", label="今日日志目录", type="dir", required=False,
                  help="时间2（今日）接口采集日志目录"),
        ParamSpec(key="out_dir", label="结果输出目录（可选）", type="dir", required=False,
                  help="填了就把 Excel 另存一份到该目录（按日期命名 CRC对比_YYYY-MM-DD.xlsx，"
                       "同日重复运行会覆盖）；任务目录里始终保留一份"),
    ]

    result_columns = ["设备名称", "接口名称", "今日CRC值", "昨日CRC值", "CRC差值", "厂商",
                      "备注", "状态", "失败原因"]

    # 本工具只产出结果表，无需图表标签页
    output_tabs = ["result", "log", "summary"]

    # 界面在参数区右侧展示「结果输出目录」里的历史结果
    result_files_param = "out_dir"

    def list_result_files(self, folder):
        """列出结果输出目录里的历史对比结果（新的在前）。"""
        try:
            files = sorted(Path(folder).glob("CRC对比_*.xlsx"),
                           key=lambda p: p.name, reverse=True)
        except Exception:
            return []
        return [(p.name, str(p)) for p in files]

    def load_result_file(self, path):
        """把历史结果读成结果表行：只留有变化的接口（与运行时展示口径一致）。

        优先读同名紧凑 JSON（CRC 对比另存结果时同步生成，只含变化接口、
        十几 KB 级）：5.8 万行的 xlsx 全量读要 3.7s，读紧凑文件只要 0.007s。
        历史文件没有 JSON、或 JSON 比 xlsx 旧时自动回退向量化读 Excel。
        快路径刻意不 import pandas（首次导入约 1s，会把秒开又拖慢）。
        """
        p = Path(path)
        cache = p.with_suffix(".json")
        try:
            if cache.is_file() and cache.stat().st_mtime >= p.stat().st_mtime:
                data = json.loads(cache.read_text(encoding="utf-8"))
                if data.get("version") == 1 and data.get("columns"):
                    return list(data["columns"]), [list(r) for r in data.get("rows") or []]
        except Exception:
            pass

        rows, _total, _changed = build_compact_from_excel(p)
        return list(self.result_columns), rows

    def _write_compact_json(self, xlsx_path, shown, date_str, total, changed):
        """另存结果时同步写紧凑索引；写失败不影响主流程（会自动回退读 Excel）。"""
        try:
            write_compact_json(xlsx_path, self.result_columns, shown,
                               total, changed, date_str)
        except Exception:
            pass

    def validate_params(self, params):
        """启用定时前的前置校验：要么填自动根目录，要么两个目录都选。"""
        if (params.get("auto_root") or "").strip():
            return ""
        if not (params.get("yesterday_dir") or "").strip():
            return "请选择「昨日日志目录」，或填写「自动取最近两日」的根目录"
        if not (params.get("today_dir") or "").strip():
            return "请选择「今日日志目录」，或填写「自动取最近两日」的根目录"
        return ""

    def run(self, params, ctx, emit):
        # 目录解析：优先「自动取最近两日」，否则用选定的两个目录。
        # 缺参时给中文提示，不能直接 params["x"] 崩成 KeyError
        auto_root = (params.get("auto_root") or "").strip()
        if auto_root:
            pair = _latest_two_day_dirs(auto_root)
            if not pair:
                raise ConfigError("「自动取最近两日」的根目录下不足两个日期子目录"
                                  "（需形如 2026-11-03）：%s" % auto_root)
            t1, t2 = str(pair[0]), str(pair[1])
            ctx.log("自动选取最近两日：昨日 %s，今日 %s"
                    % (Path(t1).name, Path(t2).name))
        else:
            t1 = (params.get("yesterday_dir") or "").strip()
            t2 = (params.get("today_dir") or "").strip()
            if not t1 or not t2:
                raise ConfigError("请先选择「昨日日志目录」和「今日日志目录」，"
                                  "或填写「自动取最近两日」的根目录")

        if not Path(t2).is_dir():
            # 光说"不存在"用户不知道下一步干什么：最常见就是今天还没采集
            raise ConfigError(
                "今日日志目录不存在：%s\n"
                "如果今天还没采集，先跑「接口日志采集」生成当天目录；"
                "也可以把「今日日志目录」改成已有的日期目录。" % t2)
        if not Path(t1).is_dir():
            raise ConfigError(
                "昨日日志目录不存在：%s\n"
                "请选择一个确实有 .log 文件的日期目录作为对比基准。" % t1)

        date_str = _guess_date(t2)

        results = []
        processed = 0
        skipped = 0
        vendor_stats = {}

        files = sorted(f for f in os.listdir(t2) if f.lower().endswith(".log"))
        total_files = len(files)

        for i, filename in enumerate(files, 1):
            if ctx.cancelled():
                ctx.log("已取消，剩余 %d 个文件未对比" % (len(files) - i + 1),
                        level="WARN")
                break
            device_name = os.path.splitext(filename)[0]
            f2 = Path(t2) / filename
            f1 = Path(t1) / filename

            # 进度反馈，让 GUI 进度条与日志可见
            emit("progress", {"current": i, "total": total_files})

            if not f1.exists():
                ctx.log("%s 缺少昨日同名文件，跳过" % filename, level="WARN")
                skipped += 1
                continue

            c2, text2 = self._read_crc(f2, ctx)
            c1, _ = self._read_crc(f1, ctx)
            if not c2 or not c1:
                ctx.log("%s 提取失败，跳过" % filename, level="WARN")
                skipped += 1
                continue

            # 厂商识别复用 _read_crc 已解码的文本（utf-8→gbk 回退），
            # 不再二次读盘，也避免纯 utf-8 重读时 GBK 日志中文被吞导致误判
            vendor = detect_vendor(text2)
            vendor_stats[vendor] = vendor_stats.get(vendor, 0) + 1

            # 接口描述：差值异常时写进「备注」，方便直接看出是哪个口
            descs = extract_interface_desc(text2, vendor)
            all_ifaces = set(c2.keys()) | set(c1.keys())
            for iface in sorted(all_ifaces):
                today = c2.get(iface, 0)
                yesterday = c1.get(iface, 0)
                diff = today - yesterday
                remark = ""
                if diff < 0:
                    # 今日<昨日不是链路变好了，是计数器清零/设备重启/回绕。
                    # 备注里写死这个口径，免得看表的人把负数当改善。
                    remark = "计数器重置（今日<昨日）"
                    desc = descs.get(iface, "")
                    if desc:
                        remark += " " + desc
                elif diff > REMARK_CRC_DIFF:
                    remark = descs.get(iface, "")
                # 结果表行（9 列，供 GUI/Excel 展示）
                results.append([device_name, iface, today, yesterday, diff,
                                _VENDOR_NAMES.get(vendor, vendor), remark, "", ""])
            processed += 1

        # 结果表展示「有 CRC 变化」的接口明细（列与内容一一对应）；
        # 全量明细始终在 Excel 中，避免 5.8 万行卡死界面。
        # 口径只在这里定义一次：另存的紧凑 JSON 与 emit 的结果行同源
        reset_rows = [r for r in results if r[4] < 0]
        changed_rows = [r for r in results if r[4] != 0]
        changed_rows.sort(key=lambda r: abs(r[4]), reverse=True)
        shown = changed_rows[:_MAX_RESULT_ROWS]

        if ctx.cancelled():
            # 取消后不写 Excel/不另存（重活），只把已对比出的变化行交出去，
            # 终态由引擎判 CANCELLED，summary 里带 cancelled 标记
            for r in shown:
                emit("result", {"row": r, "status": "OK"})
            ctx.log("CRC 对比已取消：已处理 %d/%d 设备，记录 %d 条"
                    % (processed, total_files, len(results)), level="WARN")
            emit("done", {"summary": {
                              "total": processed,
                              "devices_total": total_files,
                              "devices_processed": processed,
                              "devices_skipped": skipped,
                              "records": len(results),
                              "changed_interfaces": len(changed_rows),
                              "shown_rows": len(shown),
                              "date": date_str,
                              "cancelled": True},
                          "warnings": ["用户取消，对比未完成，Excel 未生成"]})
            return

        out = self._write_excel(results, date_str, ctx)
        ctx.log("CRC 对比完成：成功 %d 设备 / 跳过 %d，记录 %d 条（日期 %s）-> %s"
                % (processed, skipped, len(results), date_str, out))

        # 另存到指定目录（定时任务用参数快照，配一次就一直生效）
        out_dir = (params.get("out_dir") or "").strip()
        if out_dir and out:
            try:
                folder = Path(out_dir)
                folder.mkdir(parents=True, exist_ok=True)
                target = folder / ("CRC对比_%s%s" % (date_str, out.suffix))
                shutil.copy2(str(out), str(target))
                self._write_compact_json(target, shown, date_str,
                                         len(results), len(changed_rows))
                ctx.log("结果已另存：%s（同日重复运行会覆盖同名文件）" % target)
            except Exception as exc:
                ctx.log("另存到「%s」失败，结果仍在任务目录：%s" % (out_dir, exc),
                        level="WARN")

        for r in shown:
            emit("result", {"row": r, "status": "OK"})
        warnings = []
        if reset_rows:
            warnings.append(
                "%d 个接口今日 CRC 小于昨日，疑似计数器重置"
                "（清零/重启/回绕），已在备注标记，不计入增长排行"
                % len(reset_rows))
        if skipped:
            warnings.append("%d 台设备被跳过（缺昨日同名文件或提取失败），"
                            "未纳入对比" % skipped)
        if len(changed_rows) > len(shown):
            ctx.log("CRC 变化的接口 %d 个，结果表仅展示前 %d 个（差值最大），完整清单见 Excel"
                    % (len(changed_rows), len(shown)), level="WARN")
            warnings.append("CRC 变化接口 %d 个，结果表仅展示前 %d 个，"
                            "完整清单见 Excel" % (len(changed_rows), len(shown)))

        # 统计口径写清：total 是处理设备数（兼容旧字段），不是结果行数；
        # 结果行只是「有变化接口」子集，661 台设备可能只有 175 行
        emit("done", {"summary": {
                          "total": processed,
                          "devices_total": total_files,
                          "devices_processed": processed,
                          "devices_skipped": skipped,
                          "skipped": skipped,
                          "records": len(results),
                          "changed_interfaces": len(changed_rows),
                          "reset_interfaces": len(reset_rows),
                          "changed": len(changed_rows),
                          "shown_rows": len(shown),
                          "date": date_str},
                      "warnings": warnings})

    @staticmethod
    def _read_crc(path, ctx):
        """读日志：utf-8 优先，失败回退 GBK（SecureCRT 之类导出的日志常见）。

        返回 (crc_info, content)；读取/解析失败返回 (None, None)。
        content 一并返回供厂商识别复用，避免重复读盘与编码不一致。

        原来固定 utf-8 + errors="ignore"：GBK 日志里的中文会被整段吞掉，
        虽然接口名/CRC 这些 ASCII 还能匹配上，但一旦日志是 GBK 且带损坏字节，
        整行会被丢弃、CRC 就解析不到了。
        """
        try:
            raw = path.read_bytes()
        except Exception as e:
            ctx.log("读取失败 %s: %s" % (path.name, e), level="WARN")
            return None, None
        content = None
        for enc in ("utf-8-sig", "utf-8", "gbk"):
            try:
                content = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if content is None:
            content = raw.decode("utf-8", errors="ignore")
        info = extract_crc_info(content)
        return (info, content) if info else (None, None)

    @staticmethod
    def _write_excel(rows, date_str, ctx):
        import pandas as pd
        out = ctx.output_dir / "result.xlsx"
        if not rows:
            return None
        # Excel 落盘 7 列（含日期），去掉「状态」「失败原因」两列框架占位
        data = [[r[0], r[1], r[2], r[3], r[4], r[5], r[6], date_str] for r in rows]
        from core.textio import escape_spreadsheet_cell
        data = [[escape_spreadsheet_cell(v) for v in r] for r in data]
        df = pd.DataFrame(data, columns=_EXCEL_COLUMNS)
        df.sort_values(["设备名称", "接口名称"], inplace=True)
        try:
            df.to_excel(str(out), index=False)
        except Exception as e:
            ctx.log("Excel 导出失败，降级 CSV: %s" % e, level="WARN")
            out = ctx.output_dir / "result.csv"
            df.to_csv(str(out), index=False, encoding="utf-8-sig")
        return out
