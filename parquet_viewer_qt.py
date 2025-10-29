#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from __future__ import annotations

import sys
import os
import datetime
from typing import List, Optional, Tuple, Dict

try:
    from PySide6 import QtWidgets, QtCore, QtGui
except Exception as e:
    raise SystemExit("This app requires PySide6. Install with: pip install PySide6\n\n" + str(e))

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except Exception as e:
    raise SystemExit("This app requires pyarrow. Install with: pip install pyarrow\n\n" + str(e))

APP_TITLE = "Arrow Parquet Viewer (responsive, lazy-loading)"


class ArrowParquetModel(QtCore.QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._pf: Optional[pq.ParquetFile] = None
        self._schema: Optional[pa.Schema] = None
        self._columns: List[str] = []
        self._nrows: int = 0
        self._row_group_offsets: List[int] = []
        self._cache: Dict[int, pa.Table] = {}
        self._max_cache_groups: int = 3
        self._cache_order: List[int] = []

        self._sort_key: Optional[Tuple[int, bool]] = None
        self._sorted_row_indices: Optional[List[int]] = None
        self._date_col_index: Optional[int] = None
        self._day_boundary_cache: Dict[int, bool] = {}
        self._boundary_bg_brush = None
        self._boundary_fg_brush = None

    def load(self, path: str):
        pf = pq.ParquetFile(path, memory_map=True)
        schema = pf.schema_arrow
        # PyArrow Schema no longer exposes `num_fields` in recent versions; use names directly
        columns = list(schema.names)
        offsets = []
        acc = 0
        for rg in range(pf.num_row_groups):
            n = pf.metadata.row_group(rg).num_rows
            offsets.append(acc)
            acc += n
        nrows = acc

        self.beginResetModel()
        self._pf = pf
        self._schema = schema
        self._columns = columns
        self._nrows = nrows
        self._row_group_offsets = offsets
        self._cache.clear()
        self._cache_order.clear()
        self._sort_key = None
        self._sorted_row_indices = None
        self._date_col_index = self._infer_date_column_index(schema)
        self._day_boundary_cache.clear()
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if self._pf is None else self._nrows

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if self._pf is None else len(self._columns)

    def headerData(self, section, orientation, role=QtCore.Qt.DisplayRole):
        if role != QtCore.Qt.DisplayRole:
            return None
        if orientation == QtCore.Qt.Horizontal:
            if 0 <= section < len(self._columns):
                return self._columns[section]
        else:
            return str(section + 1)
        return None

    def data(self, index, role=QtCore.Qt.DisplayRole):
        # Background shading for first row of each new day
        if role == QtCore.Qt.BackgroundRole:
            if not index.isValid() or self._pf is None:
                return None
            row = index.row()
            if self._row_is_day_boundary(row):
                return self._get_boundary_brushes()[0]
            return None

        # Ensure readable text on shaded rows
        if role == QtCore.Qt.ForegroundRole:
            if not index.isValid() or self._pf is None:
                return None
            row = index.row()
            if self._row_is_day_boundary(row):
                return self._get_boundary_brushes()[1]
            return None

        # Slight emphasis on boundary rows: bold font
        if role == QtCore.Qt.FontRole:
            if not index.isValid() or self._pf is None:
                return None
            row = index.row()
            if self._row_is_day_boundary(row):
                f = QtGui.QFont()
                f.setBold(True)
                return f
            return None

        if role not in (QtCore.Qt.DisplayRole, QtCore.Qt.ToolTipRole):
            return None
        if not index.isValid() or self._pf is None:
            return None

        row = index.row()
        col = index.column()

        if self._sorted_row_indices is not None:
            file_row = self._sorted_row_indices[row]
        else:
            file_row = row

        rg_idx = self._row_group_for_row(file_row)
        in_rg_row = file_row - self._row_group_offsets[rg_idx]

        table = self._ensure_rg_cached(rg_idx)
        if table is None:
            return None

        try:
            col_array = table.column(col)
            value = self._value_from_chunked(col_array, in_rg_row)
            if value is None:
                return ""
            return str(value)
        except Exception:
            return ""

    def _value_from_chunked(self, carr: pa.ChunkedArray, idx: int):
        for chunk in carr.chunks:
            if idx < len(chunk):
                return chunk[idx].as_py()
            idx -= len(chunk)
        return None

    def flags(self, index):
        if not index.isValid():
            return QtCore.Qt.NoItemFlags
        return QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable

    def sort(self, column: int, order: QtCore.Qt.SortOrder = QtCore.Qt.AscendingOrder):
        if self._pf is None:
            return
        ascending = (order == QtCore.Qt.AscendingOrder)
        self.layoutAboutToBeChanged.emit()
        try:
            col_name = self._columns[column]
            col_chunks = []
            for rg in range(self._pf.num_row_groups):
                tbl = self._pf.read_row_group(rg, columns=[col_name])
                col_chunks.extend(tbl.column(0).chunks)
            big_col = pa.chunked_array(col_chunks)

            import pandas as pd
            s = pd.Series(big_col.to_pandas())
            order_idx = s.sort_values(ascending=ascending, kind="mergesort").index.to_list()

            self._sorted_row_indices = order_idx
            self._sort_key = (column, ascending)
            self._day_boundary_cache.clear()
        except Exception:
            self._sorted_row_indices = None
            self._sort_key = None
            self._day_boundary_cache.clear()
        self.layoutChanged.emit()

    def _row_group_for_row(self, row: int) -> int:
        lo, hi = 0, len(self._row_group_offsets) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            start = self._row_group_offsets[mid]
            end = self._row_group_offsets[mid + 1] if mid + 1 < len(self._row_group_offsets) else self._nrows
            if start <= row < end:
                return mid
            if row < start:
                hi = mid - 1
            else:
                lo = mid + 1
        return max(0, min(len(self._row_group_offsets) - 1, lo))

    def _ensure_rg_cached(self, rg_idx: int) -> Optional[pa.Table]:
        if rg_idx in self._cache:
            if rg_idx in self._cache_order:
                self._cache_order.remove(rg_idx)
            self._cache_order.append(rg_idx)
            return self._cache[rg_idx]

        if self._pf is None:
            return None

        tbl = self._pf.read_row_group(rg_idx)

        self._cache[rg_idx] = tbl
        self._cache_order.append(rg_idx)
        while len(self._cache_order) > self._max_cache_groups:
            evict = self._cache_order.pop(0)
            if evict in self._cache:
                del self._cache[evict]
        return tbl

    def _get_boundary_brushes(self) -> Tuple[QtGui.QBrush, QtGui.QBrush]:
        # Compute and cache brushes for boundary rows based on current palette,
        # blending in highlight color for better visibility.
        if self._boundary_bg_brush is not None and self._boundary_fg_brush is not None:
            return self._boundary_bg_brush, self._boundary_fg_brush

        pal = QtWidgets.QApplication.palette()
        base = pal.base().color()
        hi = pal.highlight().color()

        # Blend base with highlight by a factor to ensure visibility across themes
        factor = 0.18  # 18% highlight tint
        r = int(base.red()   * (1 - factor) + hi.red()   * factor)
        g = int(base.green() * (1 - factor) + hi.green() * factor)
        b = int(base.blue()  * (1 - factor) + hi.blue()  * factor)
        bg = QtGui.QColor(r, g, b)

        # Choose contrasting foreground
        lum_bg = (0.2126 * bg.red() + 0.7152 * bg.green() + 0.0722 * bg.blue()) / 255.0
        fg = QtGui.QColor(255, 255, 255) if lum_bg < 0.55 else QtGui.QColor(0, 0, 0)

        self._boundary_bg_brush = QtGui.QBrush(bg)
        self._boundary_fg_brush = QtGui.QBrush(fg)
        return self._boundary_bg_brush, self._boundary_fg_brush

    def _infer_date_column_index(self, schema: pa.Schema) -> Optional[int]:
        # Prefer Arrow date or timestamp types
        for i, field in enumerate(schema):
            t = field.type
            try:
                from pyarrow import types as pat
            except Exception:
                pat = None
            if pat is not None:
                if pat.is_date32(t) or pat.is_date64(t) or pat.is_timestamp(t):
                    return i
        return None

    def _get_value_at_file_row(self, file_row: int, col: int):
        rg_idx = self._row_group_for_row(file_row)
        in_rg_row = file_row - self._row_group_offsets[rg_idx]
        tbl = self._ensure_rg_cached(rg_idx)
        if tbl is None:
            return None
        try:
            col_array = tbl.column(col)
            return self._value_from_chunked(col_array, in_rg_row)
        except Exception:
            return None

    def _normalize_to_date(self, v):
        if v is None:
            return None
        if isinstance(v, datetime.date) and not isinstance(v, datetime.datetime):
            return v
        if isinstance(v, datetime.datetime):
            # Normalize to date; if timezone-aware, keep local interpretation
            try:
                return v.date()
            except Exception:
                return None
        # Try pandas Timestamp if present
        try:
            import pandas as pd  # noqa
            if isinstance(v, pd.Timestamp):
                return v.date()
        except Exception:
            pass
        return None

    def _row_is_day_boundary(self, row: int) -> bool:
        if self._pf is None or self._date_col_index is None:
            return False
        if row <= 0:
            return True  # First visible row is a boundary
        # Cache check
        if row in self._day_boundary_cache:
            return self._day_boundary_cache[row]

        # Map to file rows considering sort
        cur_file_row = self._sorted_row_indices[row] if self._sorted_row_indices is not None else row
        prev_file_row = self._sorted_row_indices[row - 1] if self._sorted_row_indices is not None else (row - 1)

        cur_v = self._get_value_at_file_row(cur_file_row, self._date_col_index)
        prev_v = self._get_value_at_file_row(prev_file_row, self._date_col_index)

        cur_d = self._normalize_to_date(cur_v)
        prev_d = self._normalize_to_date(prev_v)

        is_boundary = (cur_d is not None and prev_d is not None and cur_d != prev_d) or (cur_d is not None and prev_d is None)
        self._day_boundary_cache[row] = is_boundary
        return is_boundary


class ParquetViewer(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.resize(1200, 800)

        self.model = ArrowParquetModel(self)
        self.view = QtWidgets.QTableView(self)
        self.view.setModel(self.model)
        self.view.setSortingEnabled(True)
        self.view.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.view.setAlternatingRowColors(True)
        self.view.verticalHeader().setDefaultSectionSize(22)
        self.view.verticalHeader().setVisible(False)

        hh = self.view.horizontalHeader()
        # We'll compute proportional widths ourselves; don't stretch only the last column
        hh.setStretchLastSection(False)
        hh.setSectionsMovable(True)
        hh.setHighlightSections(False)
        hh.setSortIndicatorShown(True)

        self.setCentralWidget(self.view)

        self.status = self.statusBar()
        self._current_path = None

        open_action = QtGui.QAction("Open…", self)
        open_action.setShortcut(QtGui.QKeySequence("Ctrl+O"))
        open_action.triggered.connect(self.open_file)
        self.addAction(open_action)

        open_action_mac = QtGui.QAction("Open…", self)
        open_action_mac.setShortcut(QtGui.QKeySequence("Meta+O"))
        open_action_mac.triggered.connect(self.open_file)
        self.addAction(open_action_mac)

        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(open_action)

        # View menu: Zoom in/out (text size)
        view_menu = self.menuBar().addMenu("&View")

        zoom_in = QtGui.QAction("Zoom In", self)
        zoom_in.setShortcut(QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.ZoomIn))
        zoom_in.triggered.connect(lambda: self.adjust_text_size(+1))
        view_menu.addAction(zoom_in)

        zoom_out = QtGui.QAction("Zoom Out", self)
        zoom_out.setShortcut(QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.ZoomOut))
        zoom_out.triggered.connect(lambda: self.adjust_text_size(-1))
        view_menu.addAction(zoom_out)

        self._auto_resize_scheduled = False

    def resizeEvent(self, event: QtGui.QResizeEvent):
        super().resizeEvent(event)
        # Recompute proportional widths on window resize
        self.schedule_auto_resize()

    def open_file(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open Parquet file", "", "Parquet files (*.parquet *.pq);;All files (*.*)"
        )
        if path:
            self.load_parquet(path)

    def load_parquet(self, path: str):
        self.model.load(path)
        self._current_path = path
        self.status.showMessage(f"Loaded {os.path.basename(path)} — {self.model.rowCount():,} rows × {self.model.columnCount():,} columns")
        self.schedule_auto_resize()

    def schedule_auto_resize(self):
        if self._auto_resize_scheduled:
            return
        self._auto_resize_scheduled = True
        QtCore.QTimer.singleShot(0, self.auto_resize_columns)

    def adjust_text_size(self, delta: int):
        # Adjust the font size of the table and headers; then recompute row height and column widths
        f = self.view.font()
        size = f.pointSize()
        if size <= 0:
            size = 12
        new_size = max(8, min(36, size + delta))
        if new_size == size:
            return
        f.setPointSize(new_size)
        self.view.setFont(f)
        self.view.horizontalHeader().setFont(f)
        self.view.verticalHeader().setFont(f)

        # Update row height based on new font metrics
        fm = self.view.fontMetrics()
        self.view.verticalHeader().setDefaultSectionSize(int(fm.height() * 1.4))

        # Re-run column sizing using the new font
        self.schedule_auto_resize()

    def auto_resize_columns(self):
        self._auto_resize_scheduled = False
        if self.model._pf is None:
            return
        fm = self.fontMetrics()
        pad = 16

        # Measure a base width per column using header and the first row's text only
        try:
            rg0 = self.model._pf.read_row_group(0)
        except Exception:
            rg0 = None

        ncols = self.model.columnCount()
        if ncols <= 0:
            return

        base_widths = []
        for c in range(ncols):
            header_text = self.model.headerData(c, QtCore.Qt.Horizontal, QtCore.Qt.DisplayRole)
            header_w = fm.horizontalAdvance(str(header_text)) + pad

            sample_w = 0
            if rg0 is not None and rg0.num_rows > 0:
                try:
                    col = rg0.column(c)
                    val = ArrowParquetModel._value_from_chunked(self.model, col, 0)
                except Exception:
                    val = None
                s = "" if val is None else str(val)
                sample_w = fm.horizontalAdvance(s) + pad

            base_w = max(header_w, sample_w)
            # Avoid zero to preserve proportionality
            base_widths.append(max(1, base_w))

        total_base = sum(base_widths)
        viewport_w = self.view.viewport().width()
        if total_base <= 0 or viewport_w <= 0:
            # Fallback: equal widths
            equal = max(20, viewport_w // max(1, ncols))
            for c in range(ncols):
                self.view.setColumnWidth(c, int(equal))
            return

        scale = viewport_w / float(total_base)
        # First pass: floor the scaled widths
        scaled = [bw * scale for bw in base_widths]
        widths = [int(w) for w in scaled]
        remainder = viewport_w - sum(widths)

        if remainder != 0:
            # Distribute remaining pixels to columns with largest fractional parts
            fracs = sorted(((i, scaled[i] - widths[i]) for i in range(ncols)), key=lambda x: x[1], reverse=True)
            for i in range(min(remainder, ncols)):
                idx = fracs[i][0]
                widths[idx] += 1

        for c, w in enumerate(widths):
            self.view.setColumnWidth(c, int(max(1, w)))


def main():
    app = QtWidgets.QApplication(sys.argv)
    win = ParquetViewer()
    win.show()

    if len(sys.argv) > 1 and os.path.exists(sys.argv[1]):
        win.load_parquet(sys.argv[1])

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
