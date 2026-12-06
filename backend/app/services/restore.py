"""修复工序领域服务：工序时间线（job-timeline），关联古籍、纸页检测、酸化处置单。"""
from __future__ import annotations
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.acid_disposal import page_label, page_number
from app.store import store


class RestoreService(BaseModuleService):
    MODULE = "restore"
    ENTITY = "修复单"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["古籍编号", "损坏描述", "修复方案", "修复师", "预计工时", "开始日期", "当前状态",
                   "酸化处置单号", "处理标准", "处理页次"]
    REQUIRED_FIELDS = ["古籍编号", "损坏描述", "修复方案"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "提交确认": "待确认", "提交修复单": "已确认", "撤回记录": "已撤回",
        "领取酸化处置": "已确认", "领取处置": "已确认", "领取任务": "已确认",
        "签收酸化处置": "已确认", "签收处理页": "已确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        start_date = str(values.get("开始日期", "")).strip()
        if start_date:
            try:
                sd = datetime.strptime(start_date, "%Y-%m-%d")
                if sd > datetime.now():
                    return None, [f"开始日期 {start_date} 不能晚于今天"]
            except ValueError:
                return None, [f"开始日期 {start_date} 格式不正确，请使用YYYY-MM-DD格式"]
        # 校验古籍编号是否存在
        book_id = str(values.get("古籍编号", "")).strip()
        if book_id:
            book_rows = [r for r in store.rows("book") if str(r.get("馆藏编号", "")) == book_id]
            if not book_rows:
                return None, [f"古籍编号 {book_id} 在古籍登记中未找到，请先登记古籍"]
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    # ------------------------------------------------------------ 酸化处置联动
    def _acid_service(self):
        from app.services import service_for
        return service_for("acid_disposal")

    def _resolve_order(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
        """按处置单号或 id 找到酸化处置单。"""
        rows = store.rows("acid_disposal")
        order_no = str(values.get("酸化处置单号") or values.get("处置单号")
                       or values.get("处置单") or "").strip()
        order_id = values.get("处置单id") or values.get("酸化处置单id") or values.get("acid_id")
        order = None
        if order_no:
            order = next((row for row in rows if str(row.get("处置单号")) == order_no), None)
        elif order_id not in (None, ""):
            try:
                order = next((row for row in rows if int(row.get("id")) == int(order_id)), None)
            except (TypeError, ValueError):
                order = None
        if order is None:
            return None, f"酸化处置单 {order_no or order_id or '（未指定）'} 不存在"
        return order, None

    def _claim_acid(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        order, error = self._resolve_order(values)
        if order is None:
            return None, error or "酸化处置单不存在"
        page = page_number(values.get("页号") or values.get("页次") or "")
        if not page:
            pending = [task for task in order.get("页段明细") or []
                       if task.get("处理状态") != "已完成"]
            if len(pending) == 1:
                page = pending[0]["页号"]
        result, message = self._acid_service().run_action(
            int(order["id"]),
            "领取任务",
            {
                "经办人": values.get("修复师") or values.get("经办人") or values.get("处置人"),
                "页号": page,
            },
        )
        if result is None:
            return None, message
        task = next(
            (item for item in result.get("页段明细") or []
             if str(item.get("页号")) == page),
            (result.get("页段明细") or [{}])[0],
        )
        if not page:
            # 单页处置单可由后端自动定位；按返回的实际页写修复单。
            page = task.get("页号")
        # 修复单领取时把“原检测号 -> 处理标准 -> 页次”写进自己的单据。
        return {
            "古籍编号": result.get("古籍编号"),
            "酸化处置单号": result.get("处置单号"),
            "处理标准": task.get("适用处理标准") or result.get("处理标准"),
            "处理标准名称": result.get("处理标准名称"),
            "处理页次": page_label(task.get("页号")),
            "原检测号": task.get("检测记录"),
            "原检测读数": task.get("pH值"),
            "当前状态": f"酸化处置已领取：第{task.get('页号')}页，待处理",
            "复核状态": result.get("复核状态"),
            "复核说明": result.get("复核说明"),
        }, message

    def _sign_acid(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        order, error = self._resolve_order(values)
        if order is None:
            return None, error or "酸化处置单不存在"
        page = page_number(values.get("签收页号") or values.get("页号") or values.get("页次") or "")
        result, message = self._acid_service().run_action(
            int(order["id"]),
            "完成处理",
            {"签收页号": page, "经办人": values.get("修复师") or values.get("经办人")},
        )
        if result is None:
            return None, message
        tasks = result.get("页段明细") or []
        changed = {
            "古籍编号": result.get("古籍编号"),
            "酸化处置单号": result.get("处置单号"),
            "处理标准": result.get("处理标准"),
            "处理标准名称": result.get("处理标准名称"),
            "处理页次": result.get("签收页号"),
            "当前状态": result.get("处置状态"),
            "复核状态": result.get("复核状态"),
            "复核说明": result.get("复核说明"),
            "采用检测记录清单": [
                {"页号": t.get("页号"), "检测记录": t.get("采用检测记录"),
                 "pH值": t.get("采用读数"), "处理状态": t.get("处理状态")}
                for t in tasks
            ],
        }
        return changed, message

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """修复单侧动作；酸化领取/签收先作用于处置单，再落到修复单。

        不能在外层再开本模块事务：sqlite 的写锁会让嵌套的处置单事务拿不到锁。
        """
        values = values or {}
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if action in ("领取酸化处置", "领取处置", "领取任务", "签收酸化处置", "签收处理页"):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if action in ("领取酸化处置", "领取处置", "领取任务"):
                changed, message = self._claim_acid(values)
            else:
                changed, message = self._sign_acid(values)
            if changed is None:
                return None, message
            with store.edit(self.MODULE):
                entry.update(changed)
                entry["status"] = "已确认"
                entry["pending"] = not str(changed.get("当前状态", "")).endswith("已完成")
                entry["abnormal"] = False
            return entry, message
        return super()._run_action(entry_id, action, values)

    def job_timeline(self) -> list[dict[str, Any]]:
        """返回修复工序时间线数据。"""
        rows = store.rows(self.MODULE)
        timeline = []
        for r in rows:
            timeline.append({
                "id": r["id"],
                "古籍编号": r.get("古籍编号"),
                "损坏描述": r.get("损坏描述"),
                "修复师": r.get("修复师"),
                "开始日期": r.get("开始日期"),
                "预计工时": r.get("预计工时"),
                "状态": r.get("status"),
                "当前进度": r.get("当前状态"),
            })
        timeline.sort(key=lambda x: str(x.get("开始日期", "")) or "9999", reverse=True)
        return timeline

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        # 关联古籍信息
        book_rows = store.rows("book")
        book_map = {str(b.get("馆藏编号", "")): b for b in book_rows}
        # 关联纸页检测
        paper_rows = store.rows("paper_test")
        paper_by_book = {}
        for p in paper_rows:
            bid = str(p.get("古籍编号", ""))
            paper_by_book[bid] = paper_by_book.get(bid, 0) + 1

        related_books = set()
        for r in rows:
            bid = str(r.get("古籍编号", ""))
            if bid in book_map:
                related_books.add(bid)

        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录", "count": len(rows),
            "by_status": by_status, "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "related_books": len(related_books),
            "related_paper_tests": sum(paper_by_book.values()),
            "timeline": self.job_timeline()[:10],
        }