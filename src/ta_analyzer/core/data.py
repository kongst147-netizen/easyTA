# -*- coding: utf-8 -*-
"""Dataset 与 CSV 读写（P1 从 v1 main.py 迁出）。

来源：v1 main.py:732-766 (parse_csv)、1832-1923 (Dataset)、1822-1831
(write_dataset_csv)。Dataset / write_dataset_csv 与 v1 一致；parse_csv 增加了
分隔符自动识别（逗号 / 制表符 / 分号，含"整行挤在一列"与"引号单元格"导出），
逗号文件的解析结果与 v1 保持字节级一致。
"""
import io
import os
import re
import struct

import numpy as np


def _ufs_u32(data, offset):
    """Read one big-endian u32 at offset（越界 -> ValueError，带可读文案）。"""
    if offset + 4 > len(data):
        raise ValueError("UFS 文件截断：偏移 %d 处不足 4 字节。" % offset)
    return struct.unpack_from(">I", data, offset)[0], offset + 4


def _ufs_ascii(data, offset, length, what):
    """Read a length-prefixed ASCII string;所有长度都做边界校验。"""
    if length < 0 or offset + length > len(data):
        raise ValueError("UFS 文件截断：%s 需要 %d 字节，剩余 %d 字节。"
                         % (what, length, len(data) - offset))
    raw = data[offset:offset + length]
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        raise ValueError("UFS %s 不是 ASCII：%r" % (what, raw[:40]))
    return text, offset + length


def _ufs_read_axis(data, offset, what):
    count, offset = _ufs_u32(data, offset)
    if count <= 0:
        raise ValueError("UFS %s 点数非法：%d" % (what, count))
    if offset + count * 8 > len(data):
        raise ValueError("UFS 文件截断：%s 需要 %d 个 float64。"
                         % (what, count))
    values = np.frombuffer(data, dtype=">f8", count=count, offset=offset)
    return np.asarray(values, dtype=float), offset + count * 8


def parse_ufs(path):
    """Parse an Ultrafast Systems Version2 .ufs file.

    Container: big-endian TLV.  Blocks are [u32 name_len][name ascii]
    [u32 unit_len][unit ascii], followed by either one axis (u32 count +
    count float64) or the 2D DA block (u32 d1 + u32 d2 + d1*d2 float64
    row-major).  The file starts with [u32 8]['Version2'] and may end with
    [u32 meta_len][metadata ascii].

    Returns (times, wavelengths, data, metadata) where data has the same
    orientation as CSV datasets: shape (n_wavelengths, n_times).
    """
    with open(path, "rb") as handle:
        raw_file = handle.read()
    total = len(raw_file)
    offset = 0
    version_len, offset = _ufs_u32(raw_file, offset)
    version, offset = _ufs_ascii(raw_file, offset, version_len, "版本")
    if version != "Version2":
        raise ValueError("不支持的 UFS 版本：%r（仅支持 Version2）。" % version)

    axes = {}
    units = {}
    da = None
    da_unit = ""
    while len(axes) + (1 if da is not None else 0) < 3:
        if offset >= total:
            raise ValueError("UFS 文件截断：缺少 Wavelength/Time/DA 数据块。")
        name_len, offset = _ufs_u32(raw_file, offset)
        name, offset = _ufs_ascii(raw_file, offset, name_len, "块名")
        unit_len, offset = _ufs_u32(raw_file, offset)
        unit, offset = _ufs_ascii(raw_file, offset, unit_len, "块单位 %s" % name)
        if name in axes or (name == "DA" and da is not None):
            raise ValueError("UFS 数据块重复：%s" % name)
        if name in ("Wavelength", "Time"):
            values, offset = _ufs_read_axis(raw_file, offset, name)
            axes[name] = values
            units[name] = unit
        elif name == "DA":
            d1, offset = _ufs_u32(raw_file, offset)
            d2, offset = _ufs_u32(raw_file, offset)
            if d1 <= 0 or d2 <= 0:
                raise ValueError("UFS DA 维度非法：%d x %d" % (d1, d2))
            count = d1 * d2
            if offset + count * 8 > total:
                raise ValueError("UFS 文件截断：DA 需要 %d 个 float64。" % count)
            raw = np.frombuffer(raw_file, dtype=">f8", count=count,
                                offset=offset)
            da = (d1, d2, np.asarray(raw, dtype=float))
            da_unit = unit
            offset += count * 8
        else:
            raise ValueError("不支持的 UFS 数据块：%s（仅支持 Wavelength/Time/DA）"
                             % name)

    if "Wavelength" not in axes or "Time" not in axes or da is None:
        missing = [key for key in ("Wavelength", "Time", "DA")
                   if key not in axes and not (key == "DA" and da is not None)]
        raise ValueError("UFS 缺少数据块：%s" % ", ".join(missing))

    wavelengths = np.asarray(axes["Wavelength"], dtype=float)
    times = np.asarray(axes["Time"], dtype=float)
    d1, d2, raw = da
    n_wl, n_t = wavelengths.size, times.size
    if (d1, d2) == (n_wl, n_t):
        data = raw.reshape(d1, d2)
    elif (d1, d2) == (n_t, n_wl):
        data = raw.reshape(d1, d2).T
    else:
        raise ValueError("UFS 维度与轴不一致：DA=(%d,%d)，wavelength=%d，"
                         "time=%d" % (d1, d2, n_wl, n_t))

    remaining = total - offset
    if remaining == 0:
        meta_text = ""
    elif remaining < 4:
        raise ValueError("UFS 尾部截断：剩余 %d 字节。" % remaining)
    else:
        meta_len, offset = _ufs_u32(raw_file, offset)
        if meta_len > total - offset:
            raise ValueError("UFS 尾部元数据长度超出文件结尾：%d > %d"
                             % (meta_len, total - offset))
        meta_text = raw_file[offset:offset + meta_len].decode(
            "ascii", "replace")
        offset += meta_len
        if offset != total:
            raise ValueError("UFS 尾部长度不匹配：多出 %d 字节。"
                             % (total - offset))

    fields = {}
    for line in meta_text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip()
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if key:
            fields[key] = value.strip()
    time_zero = re.search(
        r"Time Zero:\s*([-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?\d+)?)\s*ps",
        meta_text)
    metadata = {
        "version": version,
        "units": dict(units),
        "da_unit": da_unit,
        "raw": meta_text,
        "fields": fields,
        "time_zero_ps": float(time_zero.group(1)) if time_zero else None,
    }
    return times, wavelengths, np.asarray(data, dtype=float), metadata


# CSV / TSV 自动识别：仪器与 Excel 导出的文本矩阵并不总是逗号分隔，
# 常见"整行数据挤在第一列"的制表符文件（.csv 扩展名 + TSV 内容），以及把整批
# 数据塞进一个带引号单元格的导出。这里按 逗号 -> 制表符 -> 分号 依次尝试，用
# 第一个能解析出合法矩阵的分隔符；逗号文件的结果与 v1 parse_csv 保持一致。
CSV_DELIMITERS = (b",", b"\t", b";")
_FAST_NUMERIC_BYTES = b"0123456789+-.eEnNaAiIfFtTyY \n"
_FAST_ALLOWED_BYTES = {
    delim: _FAST_NUMERIC_BYTES + delim for delim in CSV_DELIMITERS
}


def _unquote(field):
    """剥掉字段外层的 CSV 引号（含双写转义 "" -> "）。"""
    if len(field) >= 2 and field[:1] == b'"' and field[-1:] == b'"':
        return field[1:-1].replace(b'""', b'"')
    return field


def _split_row(line, delimiter):
    """按分隔符拆一行，并剥掉每个字段外层的引号与空白。"""
    return [_unquote(part).strip() for part in line.split(delimiter)]


def _parse_matrix(raw_lines, delimiter):
    """用指定分隔符按 v1 规则解析；不是合法矩阵时返回 None。

    与 v1 的唯一差异：字段先剥掉外层引号（v1 数据不含引号，结果不变）。
    """
    rows = []
    ncols = None
    for ln in raw_lines:
        line = ln.strip()
        if not line:
            continue
        parts = _split_row(line, delimiter)
        if ncols is None:
            ncols = len(parts)
        if len(parts) != ncols:
            break  # 到达尾部注释区
        rows.append(parts)

    arr = []
    for parts in rows:
        try:
            arr.append([float(p) for p in parts])
        except ValueError:
            break  # 跳过非数字行
    matrix = np.asarray(arr, dtype=float)

    if matrix.ndim != 2 or matrix.shape[0] < 2 or matrix.shape[1] < 2:
        return None
    return matrix


def _sniff_delimiter(raw_lines):
    """从前 4 条非空行快速嗅探无引号标准数字矩阵的分隔符。"""
    sample = []
    for ln in raw_lines:
        line = ln.strip()
        if line:
            sample.append(line)
            if len(sample) >= 4:
                break
    if len(sample) < 2:
        return None
    if any(b'"' in line or b"_" in line for line in sample):
        return None

    for delimiter in CSV_DELIMITERS:
        ncols = sample[0].count(delimiter) + 1
        if ncols < 2 or sample[1].count(delimiter) + 1 != ncols:
            continue
        try:
            for row in sample[:2]:
                for part in row.split(delimiter):
                    float(part.strip())
        except ValueError:
            continue
        return delimiter
    return None


def _parse_matrix_fast(raw_lines, delimiter):
    """对无引号标准数字块走 numpy.loadtxt C 级快路径；不满足则返回 None。"""
    valid_lines = []
    expected_seps = None
    for ln in raw_lines:
        line = ln.strip()
        if not line:
            continue
        seps = line.count(delimiter)
        if expected_seps is None:
            if seps < 1:
                return None
            expected_seps = seps
        elif seps != expected_seps:
            break  # 到达尾部注释区
        if b'"' in line or b"_" in line:
            return None
        valid_lines.append(line)

    if len(valid_lines) < 2:
        return None

    ncols = expected_seps + 1
    blob = b"\n".join(valid_lines)
    if blob.translate(None, _FAST_ALLOWED_BYTES[delimiter]):
        return None
    sep = delimiter.decode("ascii")
    try:
        matrix = np.loadtxt(
            io.BytesIO(blob),
            delimiter=sep,
            dtype=float,
            comments=None,
            quotechar=None,
            ndmin=2,
        )
    except (ValueError, UnicodeDecodeError):
        return None

    if matrix.shape != (len(valid_lines), ncols):
        return None
    return matrix


def _unquote_rows(raw_lines):
    """把"每行一个引号单元格"的导出还原成普通行（无引号行原样保留）。"""
    return [_unquote(ln.strip()) for ln in raw_lines]


def _unquote_single_cell(raw):
    """把"整份数据一个引号单元格"的导出还原成普通行；不是则返回 None。"""
    text = raw.strip()
    if len(text) < 4 or text[:1] != b'"' or text[-1:] != b'"':
        return None
    lines = _unquote(text).splitlines()
    return lines if len(lines) >= 2 else None


def parse_csv(path):
    """解析瞬态吸收 CSV。

    文件结构：首行为时间轴，之后每行首列为波长，其余为信号值。

    分隔符自动识别（逗号 / 制表符 / 分号）：Excel 打开制表符导出时整行会挤在
    第一格/第一列，这里按真实分隔符分成行列；同时兼容"每行一个引号单元格"
    （引号内含制表符）与"整份数据一个引号单元格"（引号内含换行）的导出。
    尾部可能含有编码 / 列数不一致的元数据注释行，这些行会被跳过。
    """
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]                    # Excel 导出的 UTF-8 BOM
    raw_lines = raw.splitlines()

    delim = _sniff_delimiter(raw_lines)
    if delim is not None:
        matrix = _parse_matrix_fast(raw_lines, delim)
        if matrix is not None:
            return matrix[0, 1:], matrix[1:, 0], matrix[1:, 1:]

    def _candidate_lines():
        yield raw_lines
        unquoted_rows = _unquote_rows(raw_lines)
        if unquoted_rows != raw_lines:
            yield unquoted_rows
        single_cell = _unquote_single_cell(raw)
        if single_cell is not None and single_cell != raw_lines:
            yield single_cell

    for lines in _candidate_lines():
        for delimiter in CSV_DELIMITERS:
            matrix = _parse_matrix(lines, delimiter)
            if matrix is not None:
                return matrix[0, 1:], matrix[1:, 0], matrix[1:, 1:]

    raise ValueError(
        "CSV 格式不符合要求：需要至少 2 行 2 列的数字矩阵"
        "（已尝试逗号 / 制表符 / 分号分隔与引号单元格导出）。")

class Dataset:
    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)
        # 扩展名分派：.ufs（Ultrafast Systems Version2）走二进制解析，
        # 其它（CSV/TSV 文本）走 parse_csv（含分隔符自动识别）。
        if str(path).lower().endswith(".ufs"):
            (self.times, self.wavelengths, self.data,
             self.ufs_metadata) = parse_ufs(path)
        else:
            self.times, self.wavelengths, self.data = parse_csv(path)
            self.ufs_metadata = None
        # Chirp correction keeps both representations: the traditional
        # common-time-axis matrix and the raw signal paired with a distinct
        # corrected time vector for every wavelength.
        self.chirp_common_data = None
        self.chirp_individual_data = None
        self.chirp_individual_times = None
        self.chirp_t0_curve = None
        # Provenance used by the processing pipeline (see run_pipeline_op):
        # source files keep is_derived False, every operation result is a
        # derived node that points back at its parent node.
        self.is_derived = False
        self.node_id = None
        self.parent_id = None
        self.op = None

    @classmethod
    def derived(cls, times, wavelengths, data, name, node_id=None,
                parent_id=None, op=None, chirp_common_data=None,
                chirp_individual_data=None, chirp_individual_times=None,
                chirp_t0_curve=None):
        """Build an in-memory dataset produced by one pipeline step."""
        dataset = cls.__new__(cls)
        dataset.path = None
        dataset.name = str(name)
        dataset.ufs_metadata = None
        dataset.times = np.asarray(times, dtype=float)
        dataset.wavelengths = np.asarray(wavelengths, dtype=float)
        dataset.data = np.asarray(data, dtype=float)
        dataset.chirp_common_data = chirp_common_data
        dataset.chirp_individual_data = chirp_individual_data
        dataset.chirp_individual_times = chirp_individual_times
        dataset.chirp_t0_curve = chirp_t0_curve
        dataset.is_derived = True
        dataset.node_id = node_id
        dataset.parent_id = parent_id
        dataset.op = op
        return dataset


# 主题调色板已统一到 ui_qt/theme.py（B6 去重；core 不得承载 UI 配色）。

# 用户偏好（当前主题等）存放在一个小 JSON 文件里，程序启动时读取。
PREFS_FILENAME = "TA_Data_Viewer_settings.json"
ICON_FILENAME = "ta_icon.ico"



def write_dataset_csv(path, dataset):
    """Write one dataset in the same layout the CSV reader expects."""
    matrix = np.empty((dataset.wavelengths.size + 1, dataset.times.size + 1))
    matrix[0, 0] = np.nan
    matrix[0, 1:] = dataset.times
    matrix[1:, 0] = dataset.wavelengths
    matrix[1:, 1:] = dataset.data
    np.savetxt(path, matrix, delimiter=",", fmt="%.8g")
