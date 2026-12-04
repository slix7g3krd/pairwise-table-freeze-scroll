# pairwise-table-freeze-scroll

## 领域

应用开发

## 主题

表格冻结行列与滚动同步

## 说明

冻结按独立层、行高按同步计算、编辑按滚动跟随。

## 修复原则与函数对应

| 故障现象 | 修复原则 | 入口函数 |
| --- | --- | --- |
| 横向滚动时姓名列跟着滚走 | 冻结按独立层（corner / frozen-head / frozen-body / main 四层，冻结层不参与横向滚动） | `fzr_layer_separate`、`build_frzscroll` |
| 表头与内容列宽不一致、错位半列 | 列宽按统一测量（全表一次测量，四层共用同一张列宽表） | `fzr_col_measure` |
| 换行后冻结区与滚动区行高对不上 | 行高按同步计算（取该行所有单元格折行后的最大高度） | `fzr_row_sync` |
| 拖到最右侧出现空白 | 宽度按全列累加（`contentWidth = Σ 全部列宽`，含冻结列） | `fzr_scroll_width` |
| 横向滚动后输入框留在原地、编辑错单元格 | 编辑按滚动跟随（目标不变，矩形每帧按统一列宽表重算；滚出视口按策略提交） | `fzr_edit_follow` |
| 越界滚动 | 滚动按边界约束（`scrollLeft/Top` 钳制在 `[0, content-viewport]`） | `fzr_bound_clamp` |

辅助入口：`load_frzscroll`（规格归一化）、`render_frzscroll`（四层渲染）、
`validate_frzscroll`（校验）、`metrics_frzscroll`（指标）、`audit_frzscroll`（六原则不变量审计）、
`fallback_frzscroll`（降级兜底）、`determinism_frzscroll`（确定性）、`replay_frzscroll`（事件回放）。

所有公开函数均支持单整数入参，返回内置演示规格的结果。

## 目录

- `web/__init__.py`
- `web/frzscroll.py`：无头表格布局 / 滚动 / 编辑引擎
- `tests/test_frzscroll.py`：15 个参数化用例
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q
```

当前状态：15 个用例全部通过；`audit_frzscroll` 的六项不变量审计全部通过。
