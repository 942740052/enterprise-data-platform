"""Create a synthetic workbook only inside the private disposable acceptance directory."""
from pathlib import Path
from openpyxl import Workbook

if __name__ == "__main__":
    dest = Path(__file__).resolve().parents[1] / ".runtime/stage/acceptance.xlsx"
    book = Workbook()
    book.active.title = "库存"
    book.active.append(["仓库", "数量"])
    book.active.append(["一号库", 12])
    sheet = book.create_sheet("部门")
    sheet.append(["部门编号", "部门名称"])
    sheet.append(["001", "物流部"])
    sheet.append(["002", "采购部"])
    book.save(dest)
