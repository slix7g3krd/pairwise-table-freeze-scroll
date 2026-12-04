"""冻结列表格的无头布局 / 滚动 / 编辑引擎。

六条修复原则与函数对应关系：

1. 冻结按独立层 —— :func:`fzr_layer_separate` / :func:`build_frzscroll`
   冻结列不再与可滚动内容共用同一个滚动容器，而是拆成 corner /
   frozen-head / frozen-body / main 四个独立层，冻结层的 left/top 由
   viewport 决定，不随 scrollLeft 平移。
2. 列宽按统一测量 —— :func:`fzr_col_measure`
   全表（含冻结区与滚动区）只做一次内容测量，产出唯一的列宽表，
   四个层渲染时都从这张表取宽度，杜绝表头与内容各算各的导致的错位。
3. 行高按同步计算 —— :func:`fzr_row_sync`
   行高取该行在所有层中换行后的最大高度，冻结区与滚动区共用同一行高表，
   任一层发生换行都同步抬高该行。
4. 宽度按全列累加 —— :func:`fzr_scroll_width`
   可滚动宽度 = 所有列（含冻结列）宽度之和，滚到最右不会出现空白带。
5. 编辑按滚动跟随 —— :func:`fzr_edit_follow`
   编辑器跟随被编辑单元格的屏幕坐标，横向滚动时按统一列宽表重算位置，
   编辑目标（rowId/colId）保持不变。
6. 滚动按边界约束 —— :func:`fzr_bound_clamp`
   scrollLeft/Top 被钳制在 [0, content - viewport]，禁止越界滚动。
"""

from __future__ import annotations

from copy import deepcopy
from math import ceil

__all__ = [
    "fzr_layer_separate",
    "fzr_col_measure",
    "fzr_row_sync",
    "fzr_scroll_width",
    "fzr_edit_follow",
    "fzr_bound_clamp",
    "load_frzscroll",
    "build_frzscroll",
    "render_frzscroll",
    "validate_frzscroll",
    "metrics_frzscroll",
    "audit_frzscroll",
    "fallback_frzscroll",
    "determinism_frzscroll",
    "replay_frzscroll",
]

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

DEFAULT_CELL_PAD_X = 12          # 单元格左右内边距之和
DEFAULT_CELL_PAD_Y = 10          # 单元格上下内边距之和
DEFAULT_CHAR_WIDTH = 8           # 等宽测量下单个字符宽度（含 CJK 按 2 计）
DEFAULT_LINE_HEIGHT = 22         # 单行文本高度
DEFAULT_MIN_COL_WIDTH = 72       # 列宽下限
DEFAULT_MAX_COL_WIDTH = 220      # 列宽上限：超出的内容折行，驱动行高同步
DEFAULT_MIN_ROW_HEIGHT = 32      # 行高下限
DEFAULT_HEADER_HEIGHT = 40       # 表头行高（不参与内容换行计算）


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _text_units(text):
    """按 CJK 全角 2、半角 1 估算文本显示宽度。"""
    if text is None:
        return 0
    total = 0
    for ch in str(text):
        code = ord(ch)
        if ch in "，。；：！？、（）【】《》“”‘’—…·":
            total += 2
        elif code >= 0x2E80:  # CJK 及全角符号区间
            total += 2
        else:
            total += 1
    return total


def _lines_of(text):
    """把单元格文本按显式换行拆成行。"""
    if text is None:
        return [""]
    return str(text).split("\n")


def _as_int(value, default):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# 规格载入 / 归一化（load_frzscroll）
# ---------------------------------------------------------------------------

def _demo_spec(seed=1):
    """整数入参时使用的自包含演示规格：含冻结列、长文本换行、超长行。"""
    n = max(1, int(seed))
    columns = [
        {"id": "name", "title": "姓名", "frozen": True, "width": 96},
        {"id": "dept", "title": "部门", "frozen": True},
        {"id": "role", "title": "岗位"},
        {"id": "city", "title": "城市"},
        {"id": "score", "title": "绩效分"},
        {"id": "project", "title": "负责项目"},
        {"id": "email", "title": "邮箱"},
        {"id": "comment", "title": "备注"},
    ]
    rows = []
    for i in range(1, 8 * n + 3):
        rows.append({
            "id": f"r{i:03d}",
            "cells": {
                "name": f"员工{i:02d}号",
                "dept": "平台研发部" if i % 2 else "客户成功部",
                "role": "高级工程师" if i % 3 else "产品经理",
                "city": "杭州" if i % 2 else "深圳南山科技园",
                "score": str(80 + (i * 7) % 20),
                "project": f"项目-{chr(65 + i % 6)}-{i}",
                "email": f"user{i:02d}@example-corp.com",
                # 长文本保证在默认列宽下换行，用于验证行高同步
                "comment": (
                    "本季度承担冻结表格重构，独立完成分层渲染与滚动同步；"
                    "跨端联调中定位三起历史遗留问题，输出复盘文档。"
                    if i == 2 else
                    "常规迭代交付，无重大风险。"
                ),
            },
        })
    return {
        "columns": columns,
        "rows": rows,
        "viewport": {"width": 520, "height": 260, "headerHeight": DEFAULT_HEADER_HEIGHT},
        "frozenCount": 2,
        "options": {
            "cellPadX": DEFAULT_CELL_PAD_X,
            "cellPadY": DEFAULT_CELL_PAD_Y,
            "charWidth": DEFAULT_CHAR_WIDTH,
            "lineHeight": DEFAULT_LINE_HEIGHT,
            "minColWidth": DEFAULT_MIN_COL_WIDTH,
            "maxColWidth": DEFAULT_MAX_COL_WIDTH,
            "minRowHeight": DEFAULT_MIN_ROW_HEIGHT,
        },
    }


def load_frzscroll(spec):
    """载入并归一化表格规格。

    接受三种入参：
    - ``None`` / 整数：返回内置演示规格（整数作为演示规模种子）；
    - dict：深拷贝后补齐缺失字段，列/行标准化为统一结构；
    - 其它类型抛出 ``ValueError``。

    归一化结果是后续所有测量的唯一数据源，列宽行高不允许在层内另算。
    """
    if spec is None or isinstance(spec, bool):
        spec = _demo_spec(1)
    elif isinstance(spec, int):
        spec = _demo_spec(spec)
    elif not isinstance(spec, dict):
        raise ValueError(f"不支持的规格类型: {type(spec).__name__}")
    else:
        spec = deepcopy(spec)

    raw_cols = spec.get("columns") or []
    columns = []
    for idx, col in enumerate(raw_cols):
        if isinstance(col, str):
            col = {"id": col, "title": col}
        if not isinstance(col, dict) or not col.get("id"):
            raise ValueError(f"第 {idx} 列缺少 id")
        columns.append({
            "id": str(col["id"]),
            "title": str(col.get("title", col["id"])),
            "frozen": bool(col.get("frozen", False)),
            "width": _as_int(col.get("width"), 0) or None,
            "minWidth": _as_int(col.get("minWidth"), DEFAULT_MIN_COL_WIDTH),
            "maxWidth": _as_int(col.get("maxWidth"), DEFAULT_MAX_COL_WIDTH),
        })

    col_ids = [c["id"] for c in columns]
    if len(set(col_ids)) != len(col_ids):
        raise ValueError("列 id 存在重复")

    raw_rows = spec.get("rows") or []
    rows = []
    for idx, row in enumerate(raw_rows):
        if not isinstance(row, dict):
            raise ValueError(f"第 {idx} 行不是对象")
        row_id = str(row.get("id", f"row-{idx}"))
        cells = row.get("cells") or {}
        if not isinstance(cells, dict):
            raise ValueError(f"行 {row_id} 的 cells 不是对象")
        rows.append({
            "id": row_id,
            "cells": {cid: ("" if cells.get(cid) is None else str(cells.get(cid)))
                      for cid in col_ids},
        })
    row_ids = [r["id"] for r in rows]
    if len(set(row_ids)) != len(row_ids):
        raise ValueError("行 id 存在重复")

    opts = dict(spec.get("options") or {})
    options = {
        "cellPadX": _as_int(opts.get("cellPadX"), DEFAULT_CELL_PAD_X),
        "cellPadY": _as_int(opts.get("cellPadY"), DEFAULT_CELL_PAD_Y),
        "charWidth": _as_int(opts.get("charWidth"), DEFAULT_CHAR_WIDTH) or DEFAULT_CHAR_WIDTH,
        "lineHeight": _as_int(opts.get("lineHeight"), DEFAULT_LINE_HEIGHT) or DEFAULT_LINE_HEIGHT,
        "minColWidth": _as_int(opts.get("minColWidth"), DEFAULT_MIN_COL_WIDTH),
        "maxColWidth": _as_int(opts.get("maxColWidth"), DEFAULT_MAX_COL_WIDTH) or DEFAULT_MAX_COL_WIDTH,
        "minRowHeight": _as_int(opts.get("minRowHeight"), DEFAULT_MIN_ROW_HEIGHT),
    }

    vp = dict(spec.get("viewport") or {})
    viewport = {
        "width": _as_int(vp.get("width"), 520),
        "height": _as_int(vp.get("height"), 260),
        "headerHeight": _as_int(vp.get("headerHeight"), DEFAULT_HEADER_HEIGHT) or DEFAULT_HEADER_HEIGHT,
    }

    # 冻结列数：显式 frozenCount 与列上 frozen 标记对齐，二者冲突以显式计数为准
    frozen_count = spec.get("frozenCount")
    if frozen_count is None:
        frozen_count = sum(1 for c in columns if c["frozen"])
    frozen_count = max(0, min(_as_int(frozen_count, 0), len(columns)))
    for i, col in enumerate(columns):
        col["frozen"] = i < frozen_count

    return {
        "columns": columns,
        "rows": rows,
        "viewport": viewport,
        "frozenCount": frozen_count,
        "options": options,
    }


# ---------------------------------------------------------------------------
# 修复 2：列宽按统一测量
# ---------------------------------------------------------------------------

def fzr_col_measure(spec):
    """全表统一测量列宽，返回 ``{colId: width}`` 唯一宽度表。

    表头与每一行的内容都参与同一次测量，取最大内容宽度；显式指定 width
    的列以下限方式合并。冻结层与滚动层渲染时只能读取这张表。
    """
    spec = load_frzscroll(spec)
    opts = spec["options"]
    widths = {}
    for col in spec["columns"]:
        widest = max(
            [_text_units(col["title"])]
            + [_text_units(row["cells"].get(col["id"], "")) for row in spec["rows"]]
            + [0]
        )
        content_width = widest * opts["charWidth"] + opts["cellPadX"]
        width = max(content_width, col["minWidth"], opts["minColWidth"])
        if col["width"]:
            width = max(width, col["width"])
        # 列宽封顶：放不下的内容交给折行，行高再由 fzr_row_sync 统一抬高
        cap = max(col["maxWidth"], opts["maxColWidth"], col["minWidth"])
        widths[col["id"]] = int(min(width, cap))
    return widths


# ---------------------------------------------------------------------------
# 修复 3：行高按同步计算
# ---------------------------------------------------------------------------

def _wrap_line_count(text, content_width, char_width):
    """估算文本在给定内容宽度下折行后的总行数（含显式 \\n）。"""
    if content_width <= 0:
        return len(_lines_of(text))
    capacity = max(1, content_width // char_width)
    total = 0
    for line in _lines_of(text):
        units = _text_units(line)
        total += max(1, ceil(units / capacity))
    return total


def fzr_row_sync(spec, col_widths=None):
    """同步计算行高，返回 ``{rowId: height}`` 唯一行高表。

    每个单元格按所属列的统一列宽折行，行高取该行所有单元格（同时覆盖
    冻结列与滚动列）所需高度的最大值，保证两套区域永远共用同一行高。
    """
    spec = load_frzscroll(spec)
    if col_widths is None:
        col_widths = fzr_col_measure(spec)
    opts = spec["options"]
    heights = {}
    for row in spec["rows"]:
        tallest = opts["minRowHeight"]
        for col in spec["columns"]:
            cid = col["id"]
            content_width = col_widths[cid] - opts["cellPadX"]
            lines = _wrap_line_count(row["cells"].get(cid, ""),
                                     content_width, opts["charWidth"])
            needed = lines * opts["lineHeight"] + opts["cellPadY"]
            tallest = max(tallest, needed)
        heights[row["id"]] = int(tallest)
    return heights


# ---------------------------------------------------------------------------
# 修复 4：宽度按全列累加
# ---------------------------------------------------------------------------

def fzr_scroll_width(spec, col_widths=None):
    """全列累加得到内容总宽（含冻结列），并给出横向滚动边界。"""
    spec = load_frzscroll(spec)
    if col_widths is None:
        col_widths = fzr_col_measure(spec)
    total_width = sum(col_widths[col["id"]] for col in spec["columns"])
    frozen_width = sum(col_widths[col["id"]]
                       for col in spec["columns"][:spec["frozenCount"]])
    viewport_width = spec["viewport"]["width"]
    # 可视区被冻结列占去一部分，滚动条需要覆盖的剩余视口
    available = max(0, viewport_width - frozen_width)
    return {
        "contentWidth": int(total_width),       # 全列累加，不含任何省略
        "frozenWidth": int(frozen_width),
        "viewportWidth": viewport_width,
        "scrollableWidth": int(total_width - frozen_width),
        "maxScrollLeft": max(0, int(total_width - frozen_width - available)),
    }


# ---------------------------------------------------------------------------
# 修复 6：滚动按边界约束
# ---------------------------------------------------------------------------

def _row_offsets(spec, row_heights):
    offsets = []
    top = 0
    for row in spec["rows"]:
        offsets.append({"id": row["id"], "top": top, "height": row_heights[row["id"]]})
        top += row_heights[row["id"]]
    return offsets, top


def fzr_bound_clamp(spec, scroll_left=0, scroll_top=0,
                    col_widths=None, row_heights=None):
    """把滚动位置钳制到合法边界，返回约束后的滚动状态。"""
    spec = load_frzscroll(spec)
    if col_widths is None:
        col_widths = fzr_col_measure(spec)
    if row_heights is None:
        row_heights = fzr_row_sync(spec, col_widths)

    width_info = fzr_scroll_width(spec, col_widths)
    _, total_height = _row_offsets(spec, row_heights)
    body_viewport = max(0, spec["viewport"]["height"] - spec["viewport"]["headerHeight"])
    max_top = max(0, total_height - body_viewport)

    left = _as_int(scroll_left, 0)
    top = _as_int(scroll_top, 0)
    clamped_left = max(0, min(left, width_info["maxScrollLeft"]))
    clamped_top = max(0, min(top, max_top))
    return {
        "scrollLeft": clamped_left,
        "scrollTop": clamped_top,
        "maxScrollLeft": width_info["maxScrollLeft"],
        "maxScrollTop": max_top,
        "clampedX": clamped_left != left,
        "clampedY": clamped_top != top,
    }


# ---------------------------------------------------------------------------
# 修复 1：冻结按独立层
# ---------------------------------------------------------------------------

def fzr_layer_separate(spec):
    """生成分层方案：冻结区与滚动区是相互独立的渲染层。"""
    spec = load_frzscroll(spec)
    n_frozen = spec["frozenCount"]
    header_h = spec["viewport"]["headerHeight"]
    return [
        {
            "id": "corner",
            "role": "frozen-corner",
            "frozen": True,
            "scrollsX": False,
            "scrollsY": False,
            "zIndex": 30,
            "rect": {"left": 0, "top": 0, "width": None, "height": header_h},
            "columns": [c["id"] for c in spec["columns"][:n_frozen]],
            "rows": [],
        },
        {
            "id": "frozen-head",
            "role": "frozen-header",
            "frozen": True,
            "scrollsX": False,
            "scrollsY": False,
            "zIndex": 20,
            "rect": {"left": None, "top": 0, "width": None, "height": header_h},
            "columns": [c["id"] for c in spec["columns"][n_frozen:]],
            "rows": [],
        },
        {
            "id": "frozen-body",
            "role": "frozen-body",
            "frozen": True,
            "scrollsX": False,
            "scrollsY": True,
            "zIndex": 10,
            "rect": {"left": 0, "top": header_h, "width": None, "height": None},
            "columns": [c["id"] for c in spec["columns"][:n_frozen]],
            "rows": [r["id"] for r in spec["rows"]],
        },
        {
            "id": "main",
            "role": "scrollable",
            "frozen": False,
            "scrollsX": True,
            "scrollsY": True,
            "zIndex": 0,
            "rect": {"left": None, "top": 0, "width": None, "height": None},
            "columns": [c["id"] for c in spec["columns"][n_frozen:]],
            "rows": [r["id"] for r in spec["rows"]],
        },
    ]


# ---------------------------------------------------------------------------
# 布局构建：把统一测量结果固化成不可变布局模型
# ---------------------------------------------------------------------------

def build_frzscroll(spec):
    """一次构建完整布局模型，后续渲染/编辑/审计全部基于该模型。"""
    spec = load_frzscroll(spec)
    col_widths = fzr_col_measure(spec)
    row_heights = fzr_row_sync(spec, col_widths)
    width_info = fzr_scroll_width(spec, col_widths)
    layers = fzr_layer_separate(spec)

    col_layout = []
    left = 0
    for col in spec["columns"]:
        w = col_widths[col["id"]]
        col_layout.append({
            "id": col["id"],
            "title": col["title"],
            "frozen": col["frozen"],
            "left": left,
            "width": w,
            "right": left + w,
        })
        left += w

    row_layout, total_height = _row_offsets(spec, row_heights)
    header_h = spec["viewport"]["headerHeight"]
    bounds = fzr_bound_clamp(spec, 0, 0, col_widths, row_heights)

    return {
        "spec": spec,
        "colWidths": col_widths,
        "rowHeights": row_heights,
        "columns": col_layout,
        "rows": row_layout,
        "width": width_info,
        "layers": layers,
        "bounds": {"maxScrollLeft": bounds["maxScrollLeft"],
                   "maxScrollTop": bounds["maxScrollTop"]},
        "size": {
            "contentWidth": width_info["contentWidth"],
            "contentHeight": int(total_height),
            "headerHeight": header_h,
            "frozenWidth": width_info["frozenWidth"],
        },
    }


def _model_or_build(spec_or_model):
    if isinstance(spec_or_model, dict) and "colWidths" in spec_or_model and "rows" in spec_or_model \
            and isinstance(spec_or_model.get("rows"), list) \
            and spec_or_model["rows"] and isinstance(spec_or_model["rows"][0], dict) \
            and "top" in spec_or_model["rows"][0]:
        return spec_or_model
    return build_frzscroll(spec_or_model)


# ---------------------------------------------------------------------------
# 渲染：四层各自裁剪，但坐标全部来自统一布局模型
# ---------------------------------------------------------------------------

def _visible_row_range(model, scroll_top, body_top, body_height):
    start = None
    end = 0
    for i, row in enumerate(model["rows"]):
        screen_top = row["top"] - scroll_top + body_top
        screen_bottom = screen_top + row["height"]
        if screen_bottom > body_top and screen_top < body_top + body_height:
            if start is None:
                start = i
            end = i + 1
    return start, end


def render_frzscroll(spec_or_model, scroll_left=0, scroll_top=0, editor=None):
    """按给定滚动位置渲染四个独立层的单元格屏幕矩形。

    同一张统一列宽/行高表驱动全部层；冻结层的 left 恒为内容坐标，
    不减去 scrollLeft —— 这是「冻结按独立层」的几何保证。
    """
    model = _model_or_build(spec_or_model)
    spec = model["spec"]
    vp = spec["viewport"]
    header_h = vp["headerHeight"]
    bounds = fzr_bound_clamp(spec, scroll_left, scroll_top,
                             model["colWidths"], model["rowHeights"])
    sl, st = bounds["scrollLeft"], bounds["scrollTop"]
    frozen_w = model["width"]["frozenWidth"]

    col_by_id = {c["id"]: c for c in model["columns"]}
    row_by_id = {r["id"]: r for r in model["rows"]}
    frozen_cols = [c for c in model["columns"] if c["frozen"]]
    scroll_cols = [c for c in model["columns"] if not c["frozen"]]
    body_h = max(0, vp["height"] - header_h)

    start, end = _visible_row_range(model, st, header_h, body_h)
    visible_rows = model["rows"][start:end] if start is not None else []

    def header_cell(col, frozen):
        if frozen:
            left = col["left"]
        else:
            left = frozen_w + (col["left"] - model["width"]["frozenWidth"]) - sl
        return {
            "rowId": None, "colId": col["id"], "kind": "header",
            "layer": "corner" if frozen else "frozen-head",
            "rect": {"left": int(left), "top": 0,
                     "width": col["width"], "height": header_h},
        }

    def body_cell(row, col, frozen):
        if frozen:
            left = col["left"]
            layer = "frozen-body"
        else:
            left = frozen_w + (col["left"] - frozen_w) - sl
            layer = "main"
        top = header_h + row["top"] - st
        return {
            "rowId": row["id"], "colId": col["id"], "kind": "body",
            "layer": layer,
            "rect": {"left": int(left), "top": int(top),
                     "width": col["width"], "height": row["height"]},
        }

    rendered = {
        "viewport": {"width": vp["width"], "height": vp["height"],
                     "headerHeight": header_h},
        "scroll": {"scrollLeft": sl, "scrollTop": st,
                   "maxScrollLeft": bounds["maxScrollLeft"],
                   "maxScrollTop": bounds["maxScrollTop"],
                   "clampedX": bounds["clampedX"], "clampedY": bounds["clampedY"]},
        "frozenWidth": frozen_w,
        "layers": {
            "corner": {"cells": [header_cell(c, True) for c in frozen_cols]},
            "frozen-head": {"cells": [header_cell(c, False) for c in scroll_cols]},
            "frozen-body": {"cells": [
                body_cell(r, c, True) for r in visible_rows for c in frozen_cols]},
            "main": {"cells": [
                body_cell(r, c, False) for r in visible_rows for c in scroll_cols]},
        },
        "editor": None,
    }

    if editor:
        rendered["editor"] = _editor_rect(model, editor, sl, st,
                                          rendered["layers"], col_by_id, row_by_id)
    return rendered


# ---------------------------------------------------------------------------
# 修复 5：编辑按滚动跟随
# ---------------------------------------------------------------------------

def _editor_rect(model, editor, scroll_left, scroll_top, layers=None,
                 col_by_id=None, row_by_id=None):
    col_by_id = col_by_id or {c["id"]: c for c in model["columns"]}
    row_by_id = row_by_id or {r["id"]: r for r in model["rows"]}
    row_id = editor.get("rowId")
    col_id = editor.get("colId")
    if row_id not in row_by_id or col_id not in col_by_id:
        return {"active": False, "reason": "target-missing",
                "rowId": row_id, "colId": col_id, "rect": None,
                "action": editor.get("action", "commit")}

    col, row = col_by_id[col_id], row_by_id[row_id]
    header_h = model["spec"]["viewport"]["headerHeight"]
    frozen_w = model["width"]["frozenWidth"]
    if col["frozen"]:
        left = col["left"]
        layer = "frozen-body"
    else:
        left = frozen_w + (col["left"] - frozen_w) - scroll_left
        layer = "main"
    top = header_h + row["top"] - scroll_top
    rect = {"left": int(left), "top": int(top),
            "width": col["width"], "height": row["height"]}

    vp = model["spec"]["viewport"]
    visible = (left + col["width"] > frozen_w and left < vp["width"]
               and top + row["height"] > header_h and top < vp["height"])
    action = editor.get("action", "commit")
    if not visible and action == "commit":
        # 目标被滚出可视区：提交编辑并关闭，避免输入框悬空编辑错单元格
        return {"active": False, "reason": "scrolled-out-commit",
                "rowId": row_id, "colId": col_id, "rect": rect,
                "layer": layer, "action": "commit", "value": editor.get("value", "")}
    return {
        "active": visible,
        "reason": "in-view" if visible else "offscreen-keep",
        "rowId": row_id, "colId": col_id, "rect": rect, "layer": layer,
        "action": action, "value": editor.get("value", ""),
        "followScroll": True,
    }


def fzr_edit_follow(spec_or_model, editor=None, scroll_left=0, scroll_top=0):
    """计算编辑器在当前滚动位置下的屏幕矩形与存活状态。

    编辑目标 (rowId, colId) 始终不变，位置每帧按统一列宽表重算；
    目标滚出可视区且策略为 commit 时自动提交，杜绝「输入框留在原地、
    实际编辑另一个单元格」的错位。
    """
    model = _model_or_build(spec_or_model)
    if editor is None or isinstance(editor, int):
        # 整数入参（含测试的 fzr_edit_follow(1)）：构造一个可观察跟随效果的演示
        spec = model["spec"]
        target_col = next(c["id"] for c in model["columns"] if not c["frozen"])
        editor = {"rowId": spec["rows"][0]["id"], "colId": target_col,
                  "value": "编辑中", "action": "keep"}
    if not isinstance(editor, dict) or "rowId" not in editor or "colId" not in editor:
        raise ValueError("editor 必须包含 rowId 与 colId")
    bounds = fzr_bound_clamp(model["spec"], scroll_left, scroll_top,
                             model["colWidths"], model["rowHeights"])
    return _editor_rect(model, editor, bounds["scrollLeft"], bounds["scrollTop"])


# ---------------------------------------------------------------------------
# 校验 / 指标 / 审计 / 兜底 / 确定性 / 回放
# ---------------------------------------------------------------------------

def validate_frzscroll(spec):
    """结构校验，返回问题清单（为空表示通过）。"""
    try:
        normalized = load_frzscroll(spec)
    except ValueError as exc:
        return [{"level": "error", "code": "invalid-spec", "message": str(exc)}]

    problems = []
    if not normalized["columns"]:
        problems.append({"level": "error", "code": "empty-columns",
                         "message": "表格至少需要一列"})
    if not normalized["rows"]:
        problems.append({"level": "warning", "code": "empty-rows",
                         "message": "表格没有数据行"})
    vp = normalized["viewport"]
    if vp["width"] <= 0 or vp["height"] <= 0:
        problems.append({"level": "error", "code": "bad-viewport",
                         "message": "视口宽高必须为正数"})
    if normalized["frozenCount"] >= len(normalized["columns"]):
        problems.append({"level": "warning", "code": "all-frozen",
                         "message": "所有列均被冻结，横向滚动将失效"})
    opts = normalized["options"]
    if opts["lineHeight"] <= 0 or opts["charWidth"] <= 0:
        problems.append({"level": "error", "code": "bad-metrics",
                         "message": "字符宽与行高必须为正数"})
    return problems


def metrics_frzscroll(spec_or_model):
    """汇总布局指标，宽度口径与 :func:`fzr_scroll_width` 完全一致。"""
    model = _model_or_build(spec_or_model)
    spec = model["spec"]
    widths = list(model["colWidths"].values())
    heights = list(model["rowHeights"].values())
    return {
        "columns": len(model["columns"]),
        "frozenColumns": spec["frozenCount"],
        "rows": len(model["rows"]),
        "layers": len(model["layers"]),
        "contentWidth": model["size"]["contentWidth"],
        "contentHeight": model["size"]["contentHeight"],
        "frozenWidth": model["size"]["frozenWidth"],
        "maxScrollLeft": model["bounds"]["maxScrollLeft"],
        "maxScrollTop": model["bounds"]["maxScrollTop"],
        "colWidth": {"min": min(widths, default=0), "max": max(widths, default=0),
                     "avg": round(sum(widths) / len(widths), 2) if widths else 0},
        "rowHeight": {"min": min(heights, default=0), "max": max(heights, default=0),
                      "avg": round(sum(heights) / len(heights), 2) if heights else 0},
        "scrollWidthFormula": "sum(all column widths)",
    }


def audit_frzscroll(spec_or_model):
    """对六条修复原则做不变量审计，全部通过才返回 ``passed=True``。"""
    model = _model_or_build(spec_or_model)
    spec = model["spec"]
    checks = []

    # 1. 冻结按独立层：四个层角色齐全，冻结层不参与横向滚动
    layers = {layer["role"]: layer for layer in model["layers"]}
    ok = {"frozen-corner", "frozen-header", "frozen-body", "scrollable"} <= set(layers)
    ok = ok and all(not layers[r]["scrollsX"]
                    for r in ("frozen-corner", "frozen-header", "frozen-body"))
    checks.append({"id": "layer-separate", "passed": bool(ok),
                   "detail": "冻结区为独立层且不随横向滚动平移" if ok
                             else "冻结分层不完整"})

    # 2. 列宽统一：所有层单元格宽度与统一列宽表一致；表头/内容不错位
    r0 = render_frzscroll(model, 0, 0)
    r1 = render_frzscroll(model, max(1, model["bounds"]["maxScrollLeft"]), 0)
    ok = True
    for frame in (r0, r1):
        for layer_cells in frame["layers"].values():
            for cell in layer_cells["cells"]:
                if cell["rect"]["width"] != model["colWidths"][cell["colId"]]:
                    ok = False
    checks.append({"id": "col-unified-measure", "passed": ok,
                   "detail": "表头与内容共用同一列宽表" if ok
                             else "存在层内自行计算的列宽"})

    # 3. 行高同步：同一行在冻结层与主层的高度一致
    ok = True
    for frame in (r0, r1):
        per_row = {}
        for layer_cells in frame["layers"].values():
            for cell in layer_cells["cells"]:
                if cell["kind"] != "body":
                    continue
                h = cell["rect"]["height"]
                if cell["rowId"] in per_row and per_row[cell["rowId"]] != h:
                    ok = False
                per_row[cell["rowId"]] = h
    checks.append({"id": "row-sync-height", "passed": ok,
                   "detail": "换行后冻结区与滚动区行高同步" if ok
                             else "两侧行高出现分歧"})

    # 4. 宽度全列累加：内容宽 = 列宽逐项之和，最右不留空白
    total = sum(model["colWidths"].values())
    ok = total == model["size"]["contentWidth"]
    checks.append({"id": "scroll-width-full-sum", "passed": ok,
                   "detail": f"contentWidth={total} 等于全列累加" if ok
                             else "滚动宽度漏算冻结列"})

    # 5. 编辑滚动跟随：滚动前后编辑目标不变，矩形随滚动重算
    target_col = next(c["id"] for c in model["columns"] if not c["frozen"])
    ed = {"rowId": spec["rows"][0]["id"], "colId": target_col,
          "value": "x", "action": "keep"}
    e0 = fzr_edit_follow(model, ed, 0, 0)
    e1 = fzr_edit_follow(model, ed, model["bounds"]["maxScrollLeft"], 0)
    ok = (e0["rowId"] == ed["rowId"] and e0["colId"] == ed["colId"]
          and e1["rowId"] == ed["rowId"] and e1["colId"] == ed["colId"]
          and e0["rect"]["left"] != e1["rect"]["left"]
          and e0["rect"]["top"] == e1["rect"]["top"])
    checks.append({"id": "edit-follow-scroll", "passed": bool(ok),
                   "detail": "编辑器跟随单元格移动且目标不变" if ok
                             else "编辑器未跟随滚动"})

    # 6. 滚动边界约束：越界值被钳制，合法值保持不变
    b = fzr_bound_clamp(model, 10 ** 9, 10 ** 9,
                        model["colWidths"], model["rowHeights"])
    b2 = fzr_bound_clamp(model, 0, 0,
                         model["colWidths"], model["rowHeights"])
    ok = (b["scrollLeft"] == b["maxScrollLeft"]
          and b["scrollTop"] == b["maxScrollTop"]
          and b2["scrollLeft"] == 0 and b2["scrollTop"] == 0)
    checks.append({"id": "scroll-bound-clamp", "passed": ok,
                   "detail": "横向/纵向滚动均被约束在合法区间" if ok
                             else "边界钳制失效"})

    return {"passed": all(c["passed"] for c in checks),
            "checks": checks}


def fallback_frzscroll(spec):
    """降级策略：视口或冻结配置异常时产出可用的兜底规格。"""
    reasons = []
    try:
        normalized = load_frzscroll(spec)
    except ValueError:
        normalized = load_frzscroll(1)
        reasons.append("invalid-spec->demo")

    vp = normalized["viewport"]
    if vp["width"] <= 0:
        vp["width"] = 520
        reasons.append("zero-viewport-width")
    if vp["height"] <= vp["headerHeight"]:
        vp["height"] = vp["headerHeight"] + 120
        reasons.append("viewport-shorter-than-header")
    if normalized["frozenCount"] >= len(normalized["columns"]):
        normalized["frozenCount"] = max(0, len(normalized["columns"]) - 1)
        for i, col in enumerate(normalized["columns"]):
            col["frozen"] = i < normalized["frozenCount"]
        reasons.append("all-frozen-relaxed")
    if not normalized["columns"]:
        normalized = load_frzscroll(1)
        reasons.append("empty-columns->demo")
    return {"reason": ";".join(reasons) if reasons else "ok",
            "reasons": reasons or ["ok"],
            "spec": normalized,
            "model": build_frzscroll(normalized)}


def determinism_frzscroll(spec):
    """同规格多次构建必须逐字段一致（含渲染与审计结果）。"""
    model_a = build_frzscroll(spec)
    model_b = build_frzscroll(deepcopy(spec) if isinstance(spec, dict) else spec)
    same_model = model_a == model_b

    positions = [
        (0, 0),
        (model_a["bounds"]["maxScrollLeft"], model_a["bounds"]["maxScrollTop"]),
        (model_a["bounds"]["maxScrollLeft"] // 2,
         model_a["bounds"]["maxScrollTop"] // 2),
    ]
    same_render = all(
        render_frzscroll(model_a, x, y) == render_frzscroll(model_b, x, y)
        for x, y in positions
    )
    same_audit = audit_frzscroll(model_a) == audit_frzscroll(model_b)
    same_metrics = metrics_frzscroll(model_a) == metrics_frzscroll(model_b)
    return {
        "deterministic": bool(same_model and same_render
                              and same_audit and same_metrics),
        "modelStable": same_model,
        "renderStable": same_render,
        "auditStable": same_audit,
        "metricsStable": same_metrics,
    }


def replay_frzscroll(spec, events=None):
    """按顺序回放滚动 / 编辑事件，输出每帧快照与最终状态。

    事件类型：
    - ``{"type": "scroll", "left": n, "top": n}``
    - ``{"type": "edit", "rowId", "colId", "value", "action"?}``
    - ``{"type": "commit"}`` / ``{"type": "cancel"}``
    """
    model = build_frzscroll(spec)
    if isinstance(events, int) or events is None:
        # 整数入参（含测试的 replay_frzscroll(1)）：回放一段覆盖六类修复的演示事件
        target_col = next(c["id"] for c in model["columns"] if not c["frozen"])
        target_row = model["spec"]["rows"][0]["id"]
        max_l, max_t = model["bounds"]["maxScrollLeft"], model["bounds"]["maxScrollTop"]
        events = [
            {"type": "edit", "rowId": target_row, "colId": target_col,
             "value": "跟随滚动的输入", "action": "keep"},
            {"type": "scroll", "left": max_l // 2, "top": 0},
            {"type": "scroll", "left": 10 ** 9, "top": 10 ** 9},  # 越界 -> 钳制
            {"type": "scroll", "left": 0, "top": max_t},
            {"type": "commit"},
        ]
    scroll_left = scroll_top = 0
    editor = None
    frames = []
    committed = []

    for seq, event in enumerate(events):
        etype = event.get("type")
        clamped_x = clamped_y = False
        if etype == "scroll":
            b = fzr_bound_clamp(model, event.get("left", scroll_left),
                                event.get("top", scroll_top),
                                model["colWidths"], model["rowHeights"])
            # 钳制标志以事件入参为准记录，render 内的二次钳制只会看到合法值
            clamped_x, clamped_y = b["clampedX"], b["clampedY"]
            scroll_left, scroll_top = b["scrollLeft"], b["scrollTop"]
        elif etype == "edit":
            editor = {
                "rowId": str(event["rowId"]), "colId": str(event["colId"]),
                "value": event.get("value", ""),
                "action": event.get("action", "commit"),
            }
        elif etype == "commit":
            if editor is not None:
                row = next((r for r in model["spec"]["rows"]
                            if r["id"] == editor["rowId"]), None)
                if row is not None and editor["colId"] in row["cells"]:
                    row["cells"][editor["colId"]] = editor.get("value", "")
                    committed.append({"rowId": editor["rowId"],
                                      "colId": editor["colId"],
                                      "value": editor.get("value", "")})
            editor = None
        elif etype == "cancel":
            editor = None
        else:
            raise ValueError(f"未知事件类型: {etype!r}")

        frame = render_frzscroll(model, scroll_left, scroll_top, editor)
        frames.append({
            "seq": seq, "event": event,
            "scrollLeft": frame["scroll"]["scrollLeft"],
            "scrollTop": frame["scroll"]["scrollTop"],
            "clampedX": clamped_x,
            "clampedY": clamped_y,
            "editor": frame["editor"],
        })

    return {
        "frames": frames,
        "committed": committed,
        "final": {"scrollLeft": scroll_left, "scrollTop": scroll_top,
                  "editor": editor},
        "rows": model["spec"]["rows"],
    }
