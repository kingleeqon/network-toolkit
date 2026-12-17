# -*- coding: utf-8 -*-
"""CRC 历史趋势库（扫描历史 result.xlsx 按天聚合）。

默认复用 output/crc_compare/*/result.xlsx；用户也可手动指定历史目录
（根目录/单个日期目录/output 目录/项目根目录都识别，见 resolve_history）。
每次 crc_compare 生成的 result.xlsx 天然就是按天的历史快照。
本模块负责：
- 扫描所有历史 result.xlsx，解析日期（优先用「日期」列，缺失时从目录名反推）
- 聚合为按天的时间序列：每天每接口的 CRC 绝对值 + 差值
- 提供查询：按设备/厂商/topN 筛选、单设备接口排行、接口走势

Python 3.8 兼容。可选依赖 pandas（缺失时降级提示）。
"""
import hashlib
import json
import logging
import re
from pathlib import Path

from core.textio import atomic_write_text, load_json_adaptive

logger = logging.getLogger(__name__)

# Excel 列名（与 crc_compare.py 的 _EXCEL_COLUMNS 一致）
_COL_DATE = "日期"
_COL_DEVICE = "设备名称"
_COL_IFACE = "接口名称"
_COL_TODAY = "今日CRC值"
_COL_YESTERDAY = "昨日CRC值"
_COL_DIFF = "CRC差值"
_COL_VENDOR = "厂商"

# 缓存版本：解析逻辑变更时自增，令旧缓存失效
# v2：设备/接口/厂商名统一 strip（兼容采集日志里的尾部空格脏数据）
# v3（S12）：pickle → JSON。旧 .history_cache.pkl 不再读取（pickle 反序列化
# 等于执行文件里的代码，output 目录常被拷贝/共享，不能信任）；旧文件留着
# 无害，可手动删除。新缓存 .history_cache.json 纯数据，损坏只会重扫。
_CACHE_VERSION = 3
_CACHE_NAME = ".history_cache.json"
_COLUMNS = ["日期", "设备名称", "接口名称", "今日CRC值", "昨日CRC值",
            "CRC差值", "厂商"]


def _guess_date_from_dir(dir_name):
    """从结果目录名反推日期：20261028-173522_x / 2026-10-28 / 2026_10_28。"""
    name = str(dir_name or "")
    m = re.search(r"(20\d{2})[-_](\d{2})[-_](\d{2})(?!\d)", name)
    if not m:
        m = re.search(r"(20\d{2})(\d{2})(\d{2})(?!\d)", name)
    if m:
        return "%s-%s-%s" % (m.group(1), m.group(2), m.group(3))
    return None


_EXPECTED_STRUCTURE = (
    "期望的目录结构（任选其一）：\n"
    "1) 历史根目录：其下有多个日期子目录，每个子目录里有 result.xlsx"
    "（如 D:\\历史\\20261217-083000_x\\result.xlsx）；\n"
    "2) 单个日期目录：目录里直接有 result.xlsx；\n"
    "3) output 目录或项目根目录：其下有 crc_compare\\<日期>\\result.xlsx。"
    "留空则使用默认的 output\\crc_compare。")


def _collect_result_files(base):
    """收集 base 下的 result.xlsx：先看一层，找不到再有限深度递归兜底。

    用户选的可能是拷贝出来的历史根目录（日期子目录/result.xlsx）、
    单个日期目录（直接 result.xlsx），也可能多套了一层文件夹。
    递归只兜底且限深度/数量，避免误选盘符根目录时全盘扫描。
    """
    base = Path(base)
    direct = []
    own = base / "result.xlsx"
    if own.is_file():
        direct.append(own)
    direct.extend(sorted(base.glob("*/result.xlsx")))
    if direct:
        return direct
    found = []
    try:
        for f in sorted(base.rglob("result.xlsx")):
            try:
                depth = len(f.relative_to(base).parts)
            except ValueError:
                continue
            if depth <= 4:
                found.append(f)
            if len(found) >= 1000:
                break
    except OSError:
        pass
    return found


def _pick_files(base):
    """挑选需要解析的 result.xlsx（每天只解析最新一份快照）。

    同一天多次运行时每次都会落一份全量快照，最终按 (日期,设备,接口) 去重
    keep=last，只有最后一次快照会生效，所以每个日期只需解析最新的一份，
    避免重复解析几十个 1.6MB 的 xlsx（实测 20 个文件 45s，按日期去重后仅 1 个约 2s）。
    目录名推不出日期的文件全部保留，靠表内「日期」列定日期。
    """
    by_date = {}
    others = []
    for f in _collect_result_files(base):
        d = _guess_date_from_dir(f.parent.name)
        if d:
            by_date[d] = f          # 排序靠后的覆盖靠前的 = 取当天最新
        else:
            others.append(f)
    return [by_date[d] for d in sorted(by_date)] + others


def default_history_base(output_base):
    return Path(output_base) / "output" / "crc_compare"


def resolve_history(output_base, history_dir=""):
    """把用户选的目录解析成 (实际历史根目录, 是否默认目录)。

    宽容识别：项目根（output/crc_compare）、output 目录（crc_compare）、
    历史根目录（日期子目录/result.xlsx）、单个日期目录（直接 result.xlsx）。
    留空 = 默认 output/crc_compare。选了但识别不了抛 ValueError（中文说明）。
    """
    raw = str(history_dir or "").strip().strip('"').strip("'")
    default_base = default_history_base(output_base)
    if not raw:
        return default_base, True
    selected = Path(raw).expanduser()
    if selected.is_file():
        # 用户误选到 result.xlsx 文件本身：按其所在目录处理
        selected = selected.parent
    if not selected.is_dir():
        raise ValueError("历史对比目录不存在或不是目录：%s\n%s"
                         % (raw, _EXPECTED_STRUCTURE))
    # 先认「项目根 / output」两种套娃形态，再认选中的目录本身
    for cand in (selected / "output" / "crc_compare",
                 selected / "crc_compare"):
        if cand.is_dir() and _collect_result_files(cand):
            return cand, _same_path(cand, default_base)
    if _collect_result_files(selected):
        return selected, _same_path(selected, default_base)
    raise ValueError("在所选目录里没找到任何 result.xlsx：%s\n%s"
                     % (raw, _EXPECTED_STRUCTURE))


def _same_path(a, b):
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return str(a) == str(b)


def cache_file_for(output_base, history_dir=""):
    """历史缓存文件位置。

    默认目录沿用 output/crc_compare/.history_cache.json；
    自定义目录的缓存写回程序自己的 output 目录（按目录路径哈希区分），
    绝不往用户选的目录写文件——那可能是只读共享盘/归档目录，
    写不进去不该让分析崩掉，也不该污染用户的历史数据。
    """
    base, is_default = resolve_history(output_base, history_dir)
    if is_default:
        return base / _CACHE_NAME
    digest = hashlib.sha1(
        str(base.resolve()).encode("utf-8", "replace")).hexdigest()[:12]
    return default_history_base(output_base) / (
        ".history_cache_%s.json" % digest)


def _fingerprint(files):
    """文件指纹：完整路径+修改时间+大小，用于判断缓存是否仍有效。"""
    out = []
    for f in files:
        try:
            st = f.stat()
            out.append((str(f), int(st.st_mtime), st.st_size))
        except OSError:
            out.append((str(f), 0, 0))
    return tuple(out)


def _df_from_cache(cached):
    """缓存 dict → DataFrame（结构不对返回 None，绝不反序列化任意对象）。"""
    import pandas as pd
    if not isinstance(cached, dict) or cached.get("version") != _CACHE_VERSION:
        return None
    records = cached.get("records")
    if not isinstance(records, list):
        return None
    df = pd.DataFrame(records, columns=_COLUMNS)
    for col in (_COL_TODAY, _COL_YESTERDAY, _COL_DIFF):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype("int64")
    return df


def _read_cache(cache_file):
    try:
        if not cache_file.is_file():
            return None
        return load_json_adaptive(cache_file)
    except Exception as exc:
        logger.warning("CRC 历史缓存读取失败，将重新扫描：%s", exc)
        return None


def load_cached(output_base, history_dir=""):
    """只读取已有缓存，不触发解析（供 UI 渲染下拉选项用，避免阻塞界面）。

    缓存不存在/版本不符/目录无效时返回 None。缓存与文件指纹对不上也
    返回 None——宁可下拉暂时占位，也不能拿旧目录的数据冒充新目录。
    """
    try:
        base, _is_default = resolve_history(output_base, history_dir)
        files = _pick_files(base)
        if not files:
            return None
        cached = _read_cache(cache_file_for(output_base, history_dir))
        if (isinstance(cached, dict)
                and cached.get("fingerprint")
                == [list(x) for x in _fingerprint(files)]):
            return _df_from_cache(cached)
    except Exception:
        pass
    return None


def _normalize_date_value(value):
    """日期列规范化为 YYYY-MM-DD。

    Excel 里日期列可能是真日期单元格，pandas 读出来是 Timestamp，
    astype(str) 会变成 "2026-12-17 00:00:00"，下拉和按日筛选全对不上。
    """
    text = str(value or "").strip()
    m = re.search(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})", text)
    if m:
        return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(20\d{2})(\d{2})(\d{2})(?!\d)", text)
    if m:
        return "%s-%s-%s" % (m.group(1), m.group(2), m.group(3))
    return text


def scan_history(output_base, use_cache=True, history_dir=""):
    """扫描历史 result.xlsx，返回按日期排序的 DataFrame。

    history_dir 留空 = 默认 output/crc_compare；非空时宽容识别
    历史根/单日目录/output/项目根（见 resolve_history），识别不了
    抛 ValueError 说明期望结构，不静默返回空。
    列：日期、设备名称、接口名称、今日CRC值、昨日CRC值、CRC差值、厂商
    返回 None 表示默认目录无数据或 pandas 缺失（调用方处理）。

    性能：同一天只解析最新一份快照；解析结果按文件指纹缓存
    （自定义目录的缓存写回程序 output，不写用户目录），未变化时秒开。
    """
    try:
        import pandas as pd
    except ImportError:
        return None

    base, is_default = resolve_history(output_base, history_dir)
    if not base.is_dir():
        return None

    files = _pick_files(base)
    if not files:
        if not is_default:
            raise ValueError("所选目录里没有可用的 result.xlsx：%s\n%s"
                             % (base, _EXPECTED_STRUCTURE))
        return None
    fingerprint = _fingerprint(files)
    cache_file = cache_file_for(output_base, history_dir)

    # 1) 命中缓存直接返回
    if use_cache:
        cached = _read_cache(cache_file)
        if (isinstance(cached, dict)
                and cached.get("fingerprint") == [list(x) for x in fingerprint]):
            df = _df_from_cache(cached)
            if df is not None and not df.empty:
                return df

    # 2) 未命中：解析（每天只读最新一份）
    frames = []
    required = (_COL_DEVICE, _COL_IFACE, _COL_DIFF)
    problems = []
    for result_file in files:
        try:
            df = pd.read_excel(str(result_file))
        except Exception as exc:
            problems.append("%s 读取失败（%s）" % (result_file, exc))
            continue
        if df.empty:
            problems.append("%s 是空表" % result_file)
            continue
        # 表头可能带空格/BOM 残留，先规范化再认列
        df.columns = [str(c).strip().lstrip("\ufeff") for c in df.columns]
        missing = [c for c in required if c not in df.columns]
        if missing:
            problems.append("%s 缺少列：%s" % (result_file, "、".join(missing)))
            continue
        # 兼容旧格式：无「日期」列时从目录名反推
        if _COL_DATE not in df.columns:
            date_str = _guess_date_from_dir(result_file.parent.name)
            if not date_str:
                problems.append("%s 无「日期」列且目录名推不出日期"
                                % result_file)
                continue
            df[_COL_DATE] = date_str
        # 缺失的可选列补默认值，后续 groupby/筛选不再 KeyError
        for col in _COLUMNS:
            if col not in df.columns:
                df[col] = "" if col == _COL_VENDOR else 0
        frames.append(df[_COLUMNS])

    if not frames:
        if problems:
            raise ValueError(
                "历史 result.xlsx 都无法使用：\n%s\n"
                "请确认选的是「接口CRC对比分析」产出的 result.xlsx"
                "（应含设备名称/接口名称/CRC差值等列）。"
                % "\n".join(problems[:5]))
        return None
    for p in problems:
        logger.warning("CRC 历史文件跳过：%s", p)

    all_df = pd.concat(frames, ignore_index=True)
    all_df[_COL_DATE] = all_df[_COL_DATE].map(_normalize_date_value)
    # 名称列规范化：采集日志里存在 "设备名  "（尾部空格）这类脏数据，
    # 不清理会导致按设备/接口精确查询时匹配不到；NaN 先填空，
    # 否则 astype(str) 会把空单元格变成字面量 "nan" 混进设备下拉
    for col in (_COL_DEVICE, _COL_IFACE, _COL_VENDOR):
        all_df[col] = (all_df[col].fillna("").astype(str).str.strip()
                       .replace({"nan": "", "None": ""}))
    all_df = all_df[(all_df[_COL_DEVICE] != "")
                    & (all_df[_COL_IFACE] != "")
                    & (all_df[_COL_DATE] != "")]
    if all_df.empty:
        raise ValueError("历史 result.xlsx 里没有有效的设备/接口记录，"
                         "请确认选的是 CRC 对比结果目录。")
    # 数值列规整
    for col in (_COL_TODAY, _COL_YESTERDAY, _COL_DIFF):
        all_df[col] = pd.to_numeric(all_df[col], errors="coerce").fillna(0).astype("int64")
    all_df = all_df.drop_duplicates(subset=[_COL_DATE, _COL_DEVICE, _COL_IFACE], keep="last")
    all_df = all_df.sort_values([_COL_DATE, _COL_DEVICE, _COL_IFACE]).reset_index(drop=True)

    # 3) 写缓存（失败不影响主流程）
    if use_cache:
        try:
            payload = {"version": _CACHE_VERSION,
                       "base": str(base),
                       "fingerprint": [list(x) for x in fingerprint],
                       "records": all_df.reindex(columns=_COLUMNS)
                       .values.tolist()}
            atomic_write_text(cache_file,
                              json.dumps(payload, ensure_ascii=False),
                              encoding="utf-8")
        except Exception as exc:
            logger.warning("CRC 历史缓存写入失败（不影响本次结果）：%s", exc)
    return all_df


def list_dates(df):
    """返回去重排序的日期列表。"""
    return sorted(df[_COL_DATE].unique().tolist()) if df is not None and not df.empty else []


def list_vendors(df):
    return sorted(df[_COL_VENDOR].dropna().unique().tolist()) if df is not None and not df.empty else []


def list_devices(df):
    return sorted(df[_COL_DEVICE].unique().tolist()) if df is not None and not df.empty else []


def filter_data(df, device=None, vendor=None):
    """按设备（精确）与厂商筛选，返回子集 DataFrame。"""
    d = df
    if device:
        d = d[d[_COL_DEVICE] == device]
    if vendor:
        d = d[d[_COL_VENDOR] == vendor]
    return d


def iface_trend(df, device, iface):
    """某设备某接口的按日 CRC 走势，返回 DataFrame（日期、今日CRC值、昨日CRC值、CRC差值）。"""
    d = df[(df[_COL_DEVICE] == device) & (df[_COL_IFACE] == iface)]
    return d[[_COL_DATE, _COL_TODAY, _COL_YESTERDAY, _COL_DIFF]].sort_values(_COL_DATE)


def top_ifaces(df, date=None, top_n=20):
    """全局（跨设备）按 CRC 差值绝对值排行的 top 接口。"""
    d = df if date is None else df[df[_COL_DATE] == date]
    if d.empty:
        return d
    agg = (d.groupby([_COL_DEVICE, _COL_IFACE, _COL_VENDOR], as_index=False)[_COL_DIFF].sum())
    agg = agg[agg[_COL_DIFF] > 0]   # 负差值=计数器重置，不进增长排行
    agg = agg.sort_values(_COL_DIFF, ascending=False).head(top_n)
    return agg.reset_index(drop=True)


def latest_date(df):
    """返回最新日期字符串；无数据返回 None。"""
    dates = list_dates(df)
    return dates[-1] if dates else None


def resolve_date(df, date=None):
    """把「空/auto」解析为最新日期，并校验其存在性。

    返回 (实际日期, 是否存在)。date 为空时取最新一天。
    """
    dates = list_dates(df)
    if not dates:
        return None, False
    if not date or str(date).strip().lower() in ("", "auto", "latest", "最新"):
        return dates[-1], True
    date = str(date).strip()
    return date, (date in dates)


def daily_rank(df, date=None, top_n=20):
    """指定单日的接口 CRC 差值排行（不跨日累加）。

    与 top_ifaces 的区别：top_ifaces 在不传 date 时会把所有日期求和，
    历史累积多天后语义会变成「累计差值」。本函数始终锁定一天，
    保证排行图反映的确实是「这一天」的增量。
    返回列：设备名称、接口名称、CRC差值、厂商
    """
    actual, ok = resolve_date(df, date)
    if not ok:
        return None
    d = df[df[_COL_DATE] == actual]
    if d.empty:
        return None
    agg = (d.groupby([_COL_DEVICE, _COL_IFACE, _COL_VENDOR], as_index=False)[_COL_DIFF].sum())
    # 只排正增长：负差值是计数器清零/重启/回绕（今日<昨日），不是链路
    # 「改善」，按绝对值混排会把重置接口排到增长排行前面，误导排查方向。
    # 重置接口由 crc_compare 备注 + crc_trend warnings 单独提示。
    agg = agg[agg[_COL_DIFF] > 0]
    agg = agg.sort_values(_COL_DIFF, ascending=False).head(top_n)
    return agg.reset_index(drop=True)


def worsening_ifaces(df, min_days=3, top_n=20):
    """找出「最近连续 N 天 CRC 差值都 > 0」的接口（持续恶化）。

    单日增长可能是突发流量，连续多日单调增长才是链路/光模块劣化的早期信号。
    仅统计从最新一天往前连续为正的天数（中间断一天即重新计算）。

    返回 DataFrame：设备名称、接口名称、厂商、连续天数、累计增量、最近差值
    按累计增量降序；无满足条件者返回 None。
    """
    try:
        import pandas as pd
    except ImportError:
        return None
    if df is None or df.empty or int(min_days) < 1:
        return None

    cols = [_COL_DATE, _COL_DEVICE, _COL_IFACE, _COL_DIFF, _COL_VENDOR]
    d = df[[c for c in cols if c in df.columns]].sort_values(
        [_COL_DEVICE, _COL_IFACE, _COL_DATE])
    if d.empty:
        return None

    # 计数器重置日（差值<0）忽略：那天计数器清零/重启，差值无意义，
    # 既不算增长天数，也不打断前后的连续增长判定；差值=0 才算断链。
    d = d[d[_COL_DIFF] >= 0]
    if d.empty:
        return None
    # 反转后逐组求「连续 >0」的长度（cumprod：一旦遇到 <=0 后续全为 0）
    rev = d.iloc[::-1]
    pos = (rev[_COL_DIFF] > 0).astype(int)
    run = pos.groupby([rev[_COL_DEVICE], rev[_COL_IFACE]]).cumprod()
    streak = run.groupby([rev[_COL_DEVICE], rev[_COL_IFACE]]).sum()
    hits = streak[streak >= int(min_days)]
    if hits.empty:
        return None

    groups = {k: v for k, v in d.groupby([_COL_DEVICE, _COL_IFACE])}
    rows = []
    for (dev, iface), days in hits.items():
        g = groups.get((dev, iface))
        if g is None or g.empty:
            continue
        seg = g.tail(int(days))
        rows.append({
            _COL_DEVICE: dev,
            _COL_IFACE: iface,
            _COL_VENDOR: seg[_COL_VENDOR].iloc[-1] if _COL_VENDOR in seg.columns else "",
            "连续天数": int(days),
            "累计增量": int(seg[_COL_DIFF].sum()),
            "最近差值": int(seg[_COL_DIFF].iloc[-1]),
        })
    if not rows:
        return None
    out = pd.DataFrame(rows)
    out = out.sort_values("累计增量", ascending=False).head(int(top_n)).reset_index(drop=True)
    return out
