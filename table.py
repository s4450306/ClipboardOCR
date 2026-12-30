"""把模型回傳的 HTML 表格轉成可貼到 Excel / Word 的剪貼簿格式"""
import csv
import html
import io
import re
from html.parser import HTMLParser


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.cell = [], None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            if not self.rows:
                self.rows.append([])
            color = attrs.get("bgcolor") or ""
            self.cell = {
                "text": "",
                "colspan": _span(attrs.get("colspan")),
                "rowspan": _span(attrs.get("rowspan")),
                "bgcolor": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "",
            }
            self.rows[-1].append(self.cell)
        elif tag == "br" and self.cell is not None:
            self.cell["text"] += "\n"

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            # 原始碼的換行不算，只有 <br> 才換行
            self.cell["text"] += re.sub(r"\s*\n\s*", "", data)


def _span(value) -> int:
    return int(value) if value and value.isdigit() and int(value) > 0 else 1


def parse_table(text: str):
    """是表格就回傳列資料，否則回傳 None"""
    if "<table" not in text.lower():
        return None
    parser = _TableParser()
    parser.feed(text)
    rows = [row for row in parser.rows if row]
    return rows or None


def to_html(rows) -> str:
    out = ['<table style="border-collapse:collapse">']
    for row in rows:
        out.append("<tr>")
        for c in row:
            # mso-number-format:'\@' 讓 Excel 保持原文字，不自動改日期或編號
            style = "border:.5pt solid black;vertical-align:middle;mso-number-format:'\\@';"
            if c["bgcolor"]:
                style += f"background:{c['bgcolor']};"
            body = html.escape(c["text"].strip()).replace(
                "\n", '<br style="mso-data-placement:same-cell">')
            out.append(f'<td colspan="{c["colspan"]}" rowspan="{c["rowspan"]}" style="{style}">{body}</td>')
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def to_tsv(rows) -> str:
    """Tab 分隔的純文字版本（存 txt、或貼到只吃文字的地方）"""
    grid = {}
    for r, row in enumerate(rows):
        col = 0
        for c in row:
            while (r, col) in grid:
                col += 1
            for dr in range(c["rowspan"]):
                for dc in range(c["colspan"]):
                    grid[r + dr, col + dc] = c["text"].strip() if dr == dc == 0 else ""
            col += c["colspan"]
    height = max(r for r, _ in grid) + 1
    width = max(c for _, c in grid) + 1
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter="\t", lineterminator="\n")
    writer.writerows([[grid.get((r, c), "") for c in range(width)] for r in range(height)])
    return buffer.getvalue().rstrip("\n")


def build_cf_html(fragment: str) -> bytes:
    """Windows「HTML Format」剪貼簿格式，位移量以 UTF-8 位元組計算"""
    header = ("Version:0.9\r\nStartHTML:{:010d}\r\nEndHTML:{:010d}\r\n"
              "StartFragment:{:010d}\r\nEndFragment:{:010d}\r\n")
    prefix = b'<html><head><meta charset="utf-8"></head><body><!--StartFragment-->'
    suffix = b"<!--EndFragment--></body></html>"
    body = fragment.encode("utf-8")
    start = len(header.format(0, 0, 0, 0))
    start_frag = start + len(prefix)
    end_frag = start_frag + len(body)
    head = header.format(start, end_frag + len(suffix), start_frag, end_frag)
    return head.encode("ascii") + prefix + body + suffix


def copy_table(rows) -> None:
    """同時放入 HTML 表格與純文字兩種格式"""
    import win32clipboard as cb

    cb.OpenClipboard()
    try:
        cb.EmptyClipboard()
        cb.SetClipboardData(cb.RegisterClipboardFormat("HTML Format"), build_cf_html(to_html(rows)))
        cb.SetClipboardData(cb.CF_UNICODETEXT, to_tsv(rows).replace("\n", "\r\n"))
    finally:
        cb.CloseClipboard()
