"""酸化处置单领域服务：按页段把已确认的严重酸化检测页交给处理人员。

规则：
- 只有 ``status == 已确认`` 的检测记录可以纳入；未确认检测一律拒绝。
- 严重酸化判定严格取 ``pH < 4.0``；``pH == 4.0`` 是边界，不自动派单。
- 一张处置单按“页段”签发，页号与依据读数在签发时快照，后续复测不改写快照。
- 同一页、同一次检测最多只有一份有效派工；重复提交（断线重试）返回原处置单。
- 处置人员逐页领取、开工、签收；已完成页的回执固定采用原检测记录与原读数，
  同页复测只会让原单进入“待复核”，不会改成另一笔读数，也不会销掉同册其他待处理页。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

SEVERE_PH_THRESHOLD = 4.0
SEVERE_PH_RULE = "pH 小于 4.0（严格小于，4.0 为边界不按严重酸化自动派单）"
ACID_PH_CEILING = 5.0
# 修复工序侧引用的处理标准；按册次覆盖时优先取具体标准。
TREATMENT_STANDARDS = {
    "severe": {
        "标准编号": "STD-DEACID-SEVERE-2026",
        "标准名称": "严重酸化纸页脱酸处理规范",
        "依据": "已确认检测页 pH < 4.0，逐页脱酸、留样复核",
        "适用范围": "*",
    },
}

STATUS_ORDER = ["草稿", "待派工", "待处理", "处理中", "部分完成", "已完成", "已撤回"]
OPEN_STATUSES = ("待派工", "待处理", "处理中", "部分完成")

ACTION_ALIASES = {
    "签发处置单": "issuance",
    "确认处置单": "issuance",
    "提交处置单": "issuance",
    "领取任务": "claim",
    "领取": "claim",
    "领取处置": "claim",
    "领取酸化处置": "claim",
    "派工": "claim",
    "开始处理": "start",
    "开工": "start",
    "开始处置": "start",
    "处置开工": "start",
    "完成处理": "finish",
    "处理完成": "finish",
    "完成处置": "finish",
    "完成": "finish",
    "签收": "finish",
    "签收页号": "finish",
    "复核": "review",
    "确认复核": "review",
    "复核处置": "review",
    "撤回处置单": "withdraw",
    "撤回": "withdraw",
}
ACTION_RULES = {
    name: {
        "issuance": "待派工",
        "claim": "待处理",
        "start": "处理中",
        "finish": "已完成",
        "review": "待复核",
        "withdraw": "已撤回",
    }[kind]
    for name, kind in ACTION_ALIASES.items()
}


def parse_ph(value: Any) -> float | None:
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def ph_text(value: Any) -> str:
    text = str(value if value is not None else "").strip()
    ph = parse_ph(value)
    return text if text else ("" if ph is None else str(ph))


def is_severe_acid(value: Any) -> bool:
    ph = parse_ph(value)
    return ph is not None and ph < SEVERE_PH_THRESHOLD


def is_acid_affected(value: Any) -> bool:
    ph = parse_ph(value)
    return ph is not None and ph < ACID_PH_CEILING


def page_number(value: Any) -> str:
    text = str(value if value is not None else "").strip()
    if text.startswith("第"):
        text = text[1:]
    if text.endswith("页"):
        text = text[:-1]
    text = text.strip()
    if text.isdigit():
        return str(int(text))
    return text


def page_label(value: Any) -> str:
    text = page_number(value)
    return f"第{text}页" if text else ""


def page_sort_key(value: Any) -> tuple[int, str]:
    text = page_number(value)
    return (int(text), "") if text.isdigit() else (10**9, text)


def page_segment(value: Any) -> str:
    """页段归属：每 10 页为一段；非数字页号归入附加段。"""
    text = page_number(value)
    if text.isdigit():
        num = int(text)
        start = (num - 1) // 10 * 10 + 1
        return f"第{start}-{start + 9}页"
    return "附加页段"


def idempotency_key(test_id: Any, book_id: Any, page: Any) -> str:
    return f"paper_test:{int(test_id)}:{str(book_id).strip()}:{page_number(page)}"


def row_id_v(row):
    return int(row.get("id"))


def _key_parts(key: str) -> tuple[str, str, str]:
    parts = str(key).split(":")
    if len(parts) < 4:
        return ("", "", "")
    return parts[1], parts[2], parts[3]


def page_basis(test_row: dict[str, Any], severity: str) -> str:
    ph = ph_text(test_row.get("pH值"))
    if severity == "严重酸化":
        rule = SEVERE_PH_RULE
    else:
        rule = "酸性页（4.0 ≤ pH < 5.0，随所在页段列入人工处置）"
    return (
        f"检测记录#{test_row.get('id')} {page_label(test_row.get('页号'))} "
        f"pH={ph}（{rule}）；检测员 {test_row.get('检测员') or '—'}，"
        f"虫蛀程度 {test_row.get('虫蛀程度') or '—'}"
    )


class AcidDisposalService(BaseModuleService):
    MODULE = "acid_disposal"
    ENTITY = "酸化处置单"
    OPERATION_TERM = "签发处置单"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "处置单号", "古籍编号", "页段", "处理标准", "页号清单", "依据读数",
        "处置状态", "经办人", "派工时间", "签收页号", "复核状态", "备注",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = STATUS_ORDER
    ACTION_RULES = ACTION_RULES
    NEGATIVE_ACTIONS = ["撤回处置单", "撤回"]

    # ---------------------------------------------------------------- 查询
    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        rows = list(store.rows(self.MODULE))
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS or field in ("状态", "派工状态"):
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            field = self.LIST_FIELDS[0]
            rows = [row for row in rows if keyword.casefold() in str(row.get(field, "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        return self._with_live_review(entry)

    def eligible_pages(self, book_id: str | None = None, segment: str | None = None) -> list[dict[str, Any]]:
        """可进入严重酸化处置的已确认检测页（pH < 4.0）。"""
        active_keys = self._active_keys()
        result = []
        for row in store.rows("paper_test"):
            if row.get("status") != "已确认":
                continue
            if not is_severe_acid(row.get("pH值")):
                continue
            book = str(row.get("古籍编号", "")).strip()
            if book_id and book != str(book_id).strip():
                continue
            page = page_number(row.get("页号"))
            seg = page_segment(page)
            if segment and segment != seg:
                continue
            key = idempotency_key(row["id"], book, page)
            result.append({
                "检测记录": int(row["id"]),
                "古籍编号": book,
                "页号": page,
                "页段": seg,
                "pH值": ph_text(row.get("pH值")),
                "检测员": row.get("检测员"),
                "检测状态": row.get("status"),
                "严重酸化": True,
                "已派工": key in active_keys,
                "依据": page_basis(row, "严重酸化"),
            })
        result.sort(key=lambda item: (item["古籍编号"], page_sort_key(item["页号"])))
        return result

    def _active_keys(self) -> set[str]:
        keys = set()
        for row in store.rows(self.MODULE):
            if row.get("status") == "已撤回":
                continue
            keys.update(str(k) for k in (row.get("幂等键") or []))
        return keys

    def _active_order_for(self, key: str) -> dict[str, Any] | None:
        for row in store.rows(self.MODULE):
            if row.get("status") == "已撤回":
                continue
            if key in (row.get("幂等键") or []):
                return row
        return None

    # ---------------------------------------------------------------- 签发
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 请求值规整：字符串化的检测记录 id 列表也接受。
        values = dict(values or {})
        with store.edit(self.MODULE):
            return self._issue(values)

    def requested_test_ids(self, values: dict[str, Any]) -> list[int]:
        return self._selected_test_ids(values)

    def _selected_test_ids(self, values: dict[str, Any]) -> list[int]:
        raw: Any = None
        for field in ("检测记录ids", "检测记录", "检测记录ID", "检测记录id",
                      "原检测号", "检测号", "检测记录号"):
            if values.get(field) not in (None, "", []):
                raw = values.get(field)
                break
        if isinstance(raw, (list, tuple, set)):
            items = list(raw)
        elif raw in (None, ""):
            items = []
        else:
            items = [part for part in str(raw).replace("，", ",").split(",") if part.strip()]
        ids = []
        for item in items:
            try:
                ids.append(int(str(item).strip()))
            except (TypeError, ValueError):
                continue
        return ids

    def _issue(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        test_rows = store.rows("paper_test")
        tests = {int(row["id"]): row for row in test_rows}
        requested = self._selected_test_ids(values)
        book_filter = str(values.get("古籍编号") or "").strip()
        errors: list[str] = []
        selected: list[dict[str, Any]] = []
        severe_count = 0

        if requested:
            for test_id in requested:
                row = tests.get(test_id)
                if row is None:
                    errors.append(f"检测记录#{test_id} 不存在")
                    continue
                if row.get("status") != "已确认":
                    errors.append(
                        f"检测记录#{test_id} 尚未确认（当前状态：{row.get('status')}），不能纳入酸化处置"
                    )
                    continue
                book = str(row.get("古籍编号", "")).strip()
                if book_filter and book != book_filter:
                    errors.append(
                        f"检测记录#{test_id} 属于 {book}，与指定古籍 {book_filter} 不符"
                    )
                    continue
                ph = parse_ph(row.get("pH值"))
                if ph is None:
                    errors.append(f"检测记录#{test_id} 的 pH 值无法识别，不能作为酸化依据")
                    continue
                if ph == SEVERE_PH_THRESHOLD:
                    errors.append(
                        f"检测记录#{test_id} pH={ph_text(row.get('pH值'))} 恰好为4.0边界，不能按严重酸化自动派单"
                    )
                    continue
                if ph >= ACID_PH_CEILING:
                    errors.append(
                        f"检测记录#{test_id} pH={ph_text(row.get('pH值'))} 未达到酸化处置条件"
                    )
                    continue
                selected.append(row)
                if ph < SEVERE_PH_THRESHOLD:
                    severe_count += 1
            if errors:
                return None, errors
            if severe_count == 0:
                return None, ["所选页均未达到严重酸化（pH < 4.0），不能签发严重酸化处置单"]
        else:
            pool = []
            for row in test_rows:
                if row.get("status") != "已确认":
                    continue
                book = str(row.get("古籍编号", "")).strip()
                if book_filter and book != book_filter:
                    continue
                if is_severe_acid(row.get("pH值")):
                    pool.append(row)
            if not pool:
                return None, ["没有符合条件的已确认严重酸化检测页，无法签发处置单"]
            selected = pool

        # 同页段内的其余已确认酸性页随页段一并列入，便于整段处理；
        # 4.0 边界页不随自动派单纳入，>=5.0 不具酸化依据也不纳入。
        selected_ids = {int(row["id"]) for row in selected}
        pages_in_segments = {
            (str(row.get("古籍编号", "")).strip(), page_segment(row.get("页号")))
            for row in selected
        }
        for row in test_rows:
            if row.get("status") != "已确认" or int(row["id"]) in selected_ids:
                continue
            book = str(row.get("古籍编号", "")).strip()
            if book_filter and book != book_filter:
                continue
            if (book, page_segment(row.get("页号"))) not in pages_in_segments:
                continue
            ph = parse_ph(row.get("pH值"))
            if ph is None or ph == SEVERE_PH_THRESHOLD or ph >= ACID_PH_CEILING:
                continue
            selected.append(row)
            selected_ids.add(int(row["id"]))

        selected.sort(key=lambda row: page_sort_key(row.get("页号")))
        book_id = str(selected[0].get("古籍编号", "")).strip()
        pages = sorted({page_number(row.get("页号")) for row in selected}, key=page_sort_key)
        segments = sorted(
            {page_segment(p) for p in pages},
            key=lambda seg: (int("".join(ch for ch in seg if ch.isdigit()) or 10**9), seg),
        )
        standard = self._standard_for(book_id)

        keys = [idempotency_key(row["id"], book_id, row.get("页号")) for row in selected]
        existing = []
        for key in keys:
            order = self._active_order_for(key)
            if order is not None and order not in existing:
                existing.append(order)
        if existing:
            # 断线重试：全部页号都已在该有效处置单上，直接返回原单。
            if len(existing) == 1 and all(
                key in (existing[0].get("幂等键") or []) for key in keys
            ):
                original = self._with_live_review(existing[0])
                original["签发结果"] = "复用原单"
                return original, []
            covered = [
                f"第{_key_parts(key)[2]}页"
                for key in keys
                if any(key in (order.get("幂等键") or []) for order in existing)
            ]
            return None, [
                f"{'、'.join(covered)} 已有有效酸化派工（{'、'.join(o['处置单号'] for o in existing)}），"
                "同一页同一次检测只能有一份有效派工"
            ]

        rows = store.rows(self.MODULE)
        entry = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "处置单号": self._next_number(rows),
            "古籍编号": book_id,
            "页段": "、".join(segments),
            "处理标准": standard["标准编号"],
            "处理标准名称": standard["标准名称"],
            "处理标准依据": standard["依据"],
            "适用处理标准": standard["标准编号"],
            "页号清单": "、".join(pages),
            "页号": "、".join(pages),
            "页次清单": [page_label(p) for p in pages],
            "依据读数": "；".join(
                page_basis(row, "严重酸化" if is_severe_acid(row.get("pH值")) else "酸化")
                for row in selected
            ),
            "依据": [
                {
                    "页号": page_number(row.get("页号")),
                    "页段": page_segment(row.get("页号")),
                    "检测记录": int(row["id"]),
                    "pH值": ph_text(row.get("pH值")),
                    "严重酸化": is_severe_acid(row.get("pH值")),
                    "阈值": "<4.0",
                    "说明": page_basis(
                        row, "严重酸化" if is_severe_acid(row.get("pH值")) else "酸化"
                    ),
                }
                for row in selected
            ],
            "检测记录清单": [int(row["id"]) for row in selected],
            "检测记录": int(selected[0]["id"]),
            "原检测号清单": [
                {"页号": page_number(row.get("页号")), "检测记录": int(row["id"])}
                for row in selected
            ],
            "检测读数快照": [
                {
                    "检测记录": int(row["id"]),
                    "页号": page_number(row.get("页号")),
                    "pH值": ph_text(row.get("pH值")),
                    "严重酸化": is_severe_acid(row.get("pH值")),
                }
                for row in selected
            ],
            "幂等键": keys,
            "派工幂等键": "",
            "页段明细": [
                {
                    "页号": page_number(row.get("页号")),
                    "页段": page_segment(row.get("页号")),
                    "检测记录": int(row["id"]),
                    "原检测号": int(row["id"]),
                    "pH值": ph_text(row.get("pH值")),
                    "严重酸化": is_severe_acid(row.get("pH值")),
                    "依据": page_basis(
                        row, "严重酸化" if is_severe_acid(row.get("pH值")) else "酸化"
                    ),
                    "适用处理标准": standard["标准编号"],
                    "适用页次": page_label(row.get("页号")),
                    "处理状态": "待处理",
                    "经办人": None,
                    "领取时间": None,
                    "开工时间": None,
                    "签收时间": None,
                    "采用检测记录": None,
                    "采用读数": None,
                    "回执检测记录": None,
                    "回执页号": None,
                    "复核状态": None,
                }
                for row in selected
            ],
            "状态": "待派工",
            "处置状态": "待派工",
            "经办人": None,
            "派工时间": None,
            "签收页号": None,
            "签收时间": None,
            "完成时间": None,
            "复核状态": None,
            "复核说明": None,
            "备注": values.get("备注") or "",
            "status": "待派工",
            "pending": True,
            "abnormal": False,
        }
        rows.append(entry)
        issued = self._with_live_review(entry)
        issued["签发结果"] = "新签发"
        return issued, []

    @staticmethod
    def _next_number(rows: list[dict[str, Any]]) -> str:
        used = []
        for row in rows:
            text = str(row.get("处置单号", ""))
            suffix = text.rsplit("-", 1)[-1]
            if suffix.isdigit():
                used.append(int(suffix))
        return f"AD-{datetime.now().year}-{max(used, default=0) + 1:04d}"

    def _standard_for(self, book_id: str) -> dict[str, Any]:
        """按册次选适用处理标准；没有专项标准时使用严重酸化通用标准。"""
        standards = [
            row for row in store.rows("treatment_standard")
            if row.get("status") == "已确认"
        ] if "treatment_standard" in store.module_names() else []
        specific = [
            row for row in standards
            if str(row.get("适用范围", "")).strip() not in ("", "*")
            and book_id in str(row.get("适用范围", ""))
        ]
        if specific:
            return sorted(specific, key=lambda row: str(row.get("标准编号", "")))[0]
        general = [row for row in standards
                   if str(row.get("适用范围", "")).strip() in ("", "*")]
        if general:
            return sorted(general, key=lambda row: str(row.get("标准编号", "")))[0]
        standard = dict(TREATMENT_STANDARDS["severe"])
        standard["适用范围"] = book_id
        return standard

    # ---------------------------------------------------------------- 动作
    def _run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None):
        values = values or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        kind = ACTION_ALIASES.get(action)
        if kind is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        handler = {
            "issuance": self._issuance,
            "claim": self._claim,
            "start": self._start,
            "finish": self._finish,
            "review": self._review,
            "withdraw": self._withdraw,
        }[kind]
        result, message = handler(entry, values)
        if result is None:
            return None, message
        return self._with_live_review(result), message

    # -- 发放/确认 -----------------------------------------------------
    def _issuance(self, entry, values):
        if entry.get("status") not in ("草稿", "待派工"):
            return None, f"处置单当前为「{entry.get('status')}」，不能重复签发"
        if values.get("页段"):
            if str(values["页段"]) not in str(entry.get("页段", "")):
                return None, f"页段 {values['页段']} 不属于处置单（{entry.get('页段')}）"
        self._sync(entry, "待派工")
        return entry, f"酸化处置单已签发，页号：{entry.get('页号清单')}"

    # -- 领取 -----------------------------------------------------------
    def _claim(self, entry, values):
        if entry.get("status") == "已撤回":
            return None, "处置单已撤回，不能领取"
        operator = str(values.get("经办人") or values.get("处置人") or values.get("处理人") or "").strip()
        if not operator:
            return None, "领取任务必须填写经办人"
        tasks = entry.get("页段明细") or []
        page = page_number(values.get("页号") or values.get("领取页号") or values.get("页次") or "")
        if not page:
            pending = [task for task in tasks if task.get("处理状态") != "已完成"]
            if len(pending) == 1:
                page = pending[0]["页号"]
            else:
                return None, f"处置单包含多页（{entry.get('页号清单')}），领取时请指定页号"
        task = self._task(entry, page)
        if task is None:
            return None, f"第{page}页不在处置单（{entry.get('页号清单')}）范围内"
        if values.get("页段") and str(values["页段"]) != task.get("页段"):
            return None, f"第{page}页归属页段 {task.get('页段')}，与指定页段 {values['页段']} 不符"
        current = task.get("处理状态")
        if current == "已完成":
            return task, f"第{page}页已完成处置，回执采用检测记录#{task.get('采用检测记录')}，不能重复领取"
        if current in ("已领取", "处理中"):
            if task.get("经办人") != operator:
                return None, f"第{page}页已由 {task.get('经办人')} 领取，不能重复领取"
            # 同人断线重试：返回原领取状态，不产生第二份派工。
            note = self._review_note(entry, page)
            return (
                task,
                f"第{page}页任务已由你领取（原检测号#{task.get('检测记录')}，"
                f"处理标准 {task.get('适用处理标准')}，页次 {task.get('适用页次')}）；{note}",
            )

        task["处理状态"] = "已领取"
        task["经办人"] = operator
        task["领取时间"] = self._now()
        task["适用处理标准"] = task.get("适用处理标准") or entry.get("处理标准")
        task["适用页次"] = task.get("适用页次") or page_label(page)
        entry["经办人"] = operator if not entry.get("经办人") else f"{entry.get('经办人')}、{operator}"
        entry["派工时间"] = task["领取时间"]
        entry["派工幂等键"] = idempotency_key(task.get("检测记录"), entry.get("古籍编号"), page)
        entry["适用处理标准"] = entry.get("处理标准")
        entry["适用页次"] = entry.get("页号清单")
        self._refresh_review(entry)
        self._sync(entry, self._aggregate_status(entry))
        note = self._review_note(entry, page)
        message = (
            f"已领取{page_label(page)}任务；原检测号#{task.get('检测记录')} 关联处理标准 "
            f"{task.get('适用处理标准')}、页次 {task.get('适用页次')}。{note}"
        )
        entry["pending"] = True
        entry["abnormal"] = False
        return entry, message

    # -- 开工 -----------------------------------------------------------
    def _start(self, entry, values):
        if entry.get("status") == "已撤回":
            return None, "处置单已撤回，不能开工"
        page = page_number(values.get("页号") or values.get("页次") or entry.get("领取页号") or "")
        if not page:
            pending = [t for t in (entry.get("页段明细") or []) if t.get("处理状态") == "已领取"]
            if len(pending) == 1:
                page = pending[0]["页号"]
            else:
                return None, "开工时必须指定页号"
        task = self._task(entry, page)
        if task is None:
            return None, f"第{page}页不在处置单（{entry.get('页号清单')}）范围内"
        status = task.get("处理状态")
        if status == "已完成":
            return task, f"第{page}页已完成处置，回执采用检测记录#{task.get('采用检测记录')}，状态为已完成"
        if status == "待处理":
            return None, f"第{page}页尚未领取，需先领取任务才能开工"
        if status == "处理中":
            note = self._review_note(entry, page)
            return entry, f"第{page}页已在处理中；{note}"
        task["处理状态"] = "处理中"
        task["开工时间"] = task.get("开工时间") or self._now()
        self._refresh_review(entry)
        self._sync(entry, self._aggregate_status(entry))
        entry["pending"] = True
        note = self._review_note(entry, page)
        return entry, f"第{page}页已开工；{note}"

    # -- 签收/完成 -----------------------------------------------------
    def _finish(self, entry, values):
        if entry.get("status") == "已撤回":
            return None, "处置单已撤回，不能签收"
        raw = values.get("签收页号") or values.get("页号") or values.get("页次")
        if raw in (None, "", []):
            raw = [t["页号"] for t in (entry.get("页段明细") or []) if t.get("处理状态") in ("已领取", "处理中")]
            if len(raw) == 1:
                raw = raw[0]
            else:
                return None, "完成处理必须签收实际处理页号"
        if isinstance(raw, (list, tuple, set)):
            signed = [page_number(item) for item in raw if str(item).strip()]
        else:
            signed = [page_number(item) for item in str(raw).replace("，", ",").split(",") if str(item).strip()]
        if not signed:
            return None, "完成处理必须签收实际处理页号"
        errors: list[str] = []
        for page in signed:
            task = self._task(entry, page)
            if task is None:
                errors.append(f"签收页号 {page} 不在处置单（{entry.get('页号清单')}）范围内")
                continue
            if task.get("处理状态") not in ("已领取", "处理中", "已完成"):
                errors.append(f"第{page}页尚未领取，不能签收")
        if errors:
            return None, "；".join(errors)

        messages = []
        for page in signed:
            task = self._task(entry, page)
            if task.get("处理状态") == "已完成":
                # 断线重试或重复签收：保留原回执，绝不被后续复测改写。
                messages.append(
                    f"第{page}页已完成，回执采用检测记录#{task.get('采用检测记录')}、"
                    f"读数 pH={task.get('采用读数')}"
                )
                continue
            task["处理状态"] = "已完成"
            task["签收时间"] = self._now()
            # 实际采用的检测记录与页号固定为签发时快照，后续复测不参与回执。
            task["采用检测记录"] = task.get("检测记录")
            task["采用读数"] = task.get("pH值")
            task["回执检测记录"] = task.get("检测记录")
            task["回执页号"] = page_label(page)
            messages.append(
                f"第{page}页已签收，采用检测记录#{task.get('采用检测记录')}、读数 pH={task.get('采用读数')}"
            )
        signed_labels = [f"第{p}页" for p in signed]
        merged = ([entry.get("签收页号")] if entry.get("签收页号") else []) + signed_labels
        entry["签收页号"] = "、".join(dict.fromkeys(merged))
        entry["签收时间"] = self._now()
        entry["完成时间"] = entry["签收时间"] if self._all_done(entry) else entry.get("完成时间")
        self._refresh_review(entry)
        self._sync(entry, self._aggregate_status(entry))
        entry["pending"] = entry["状态"] != "已完成"
        entry["abnormal"] = False

        remaining = [
            f"第{t['页号']}页" for t in (entry.get("页段明细") or [])
            if t.get("处理状态") != "已完成"
        ]
        note = self._review_note(entry, signed[0] if signed else None)
        message = "；".join(messages)
        if remaining:
            message += f"；本册仍有待处理页：{'、'.join(remaining)}，原处置单保持未完成"
        if note:
            message += f"；{note}"
        # 处置单上直接写明实际采用的检测记录和页号，便于打印与追溯。
        latest = self._task(entry, signed[-1]) if signed else None
        if latest:
            entry["实际采用检测记录"] = latest.get("采用检测记录")
            entry["实际采用页号"] = latest.get("回执页号")
            entry["采用检测记录清单"] = [
                {"页号": t.get("页号"), "检测记录": t.get("采用检测记录"),
                 "pH值": t.get("采用读数"), "处理状态": t.get("处理状态")}
                for t in entry.get("页段明细") or []
            ]
        return entry, message

    # -- 复核 -----------------------------------------------------------
    def _review(self, entry, values):
        if entry.get("status") == "已撤回":
            return None, "处置单已撤回，无可复核任务"
        page = page_number(values.get("页号") or values.get("页次") or "")
        targets = [self._task(entry, page)] if page else (entry.get("页段明细") or [])
        if page and targets[0] is None:
            return None, f"第{page}页不在处置单范围内"
        reviewed = []
        for task in targets:
            if not task:
                continue
            if task.get("复核状态") == "待复核":
                task["复核状态"] = "已复核"
                reviewed.append(task["页号"])
            elif task.get("处理状态") in ("已领取", "处理中", "已完成"):
                task["复核状态"] = task.get("复核状态") or "已复核"
                reviewed.append(task["页号"])
        if not reviewed:
            return None, "当前没有需要复核的同页复测"
        # 同步动态提示：未复核的同页复测清空，其它页仍保留。
        self._sync(entry, self._aggregate_status(entry))
        entry["复核状态"] = "已复核"
        entry["复核说明"] = f"已复核页号：{'、'.join(reviewed)}；回执仍采用原检测记录读数"
        return entry, entry["复核说明"]

    # -- 撤回 -----------------------------------------------------------
    def _withdraw(self, entry, values):
        if entry.get("status") == "已撤回":
            return None, "处置单已撤回"
        if any(task.get("处理状态") == "已完成" for task in (entry.get("页段明细") or [])):
            return None, "处置单已有页完成并签收，不能撤回；如需更正请走复核"
        retests = [
            self._confirmed_retests(entry, task.get("页号"))
            for task in entry.get("页段明细") or []
            if task.get("处理状态") in ("已领取", "处理中")
        ]
        if any(retests):
            return None, (
                "经办页已收到同页已确认复测，需先复核再决定是否撤回，"
                "不能直接销单"
            )
        entry["状态"] = "已撤回"
        entry["处置状态"] = "已撤回"
        entry["status"] = "已撤回"
        entry["pending"] = False
        entry["abnormal"] = True
        for task in entry.get("页段明细") or []:
            if task.get("处理状态") != "已完成":
                task["处理状态"] = "已撤回"
        return entry, f"{self.ENTITY}已撤回"

    # ---------------------------------------------------------------- 辅助
    def _task(self, entry, page):
        for task in entry.get("页段明细") or []:
            if str(task.get("页号")) == str(page_number(page)):
                return task
        return None

    def _all_done(self, entry) -> bool:
        tasks = entry.get("页段明细") or []
        return bool(tasks) and all(task.get("处理状态") == "已完成" for task in tasks)

    def _aggregate_status(self, entry) -> str:
        if entry.get("status") == "已撤回":
            return "已撤回"
        tasks = entry.get("页段明细") or []
        states = [task.get("处理状态") for task in tasks]
        if not states:
            return "待派工"
        if all(state == "已完成" for state in states):
            return "已完成"
        if any(state == "已完成" for state in states):
            return "部分完成"
        if any(state == "处理中" for state in states):
            return "处理中"
        if any(state == "已领取" for state in states):
            return "待处理"
        return "待派工"

    def _sync(self, entry, status: str) -> None:
        entry["状态"] = status
        entry["处置状态"] = status
        entry["status"] = status
        entry["pending"] = status not in ("已完成", "已撤回")
        if status == "已撤回":
            entry["abnormal"] = True

    def _confirmed_retests(self, entry, page) -> list[dict[str, Any]]:
        """同册同页、晚于该页原检测记录且已确认的复测记录。"""
        book_id = str(entry.get("古籍编号", "")).strip()
        tasks = entry.get("页段明细") or []
        original_ids = {
            int(task["检测记录"]) for task in tasks
            if str(task.get("页号")) == str(page_number(page))
        } or set(entry.get("检测记录清单") or [])
        retests = []
        for row in store.rows("paper_test"):
            row_id = int(row.get("id"))
            if row_id in original_ids:
                continue
            if row.get("status") != "已确认":
                continue
            if page_number(row.get("页号")) != str(page_number(page)):
                continue
            if str(row.get("古籍编号", "")).strip() != book_id:
                continue
            # 晚于原检测的记录才算复测（ID 单调递增）。
            if original_ids and row_id < min(original_ids):
                continue
            retests.append(row)
        retests.sort(key=lambda row: row_id_v(row))
        return retests

    def _review_note(self, entry, page=None) -> str:
        tasks = None
        if page and self._task(entry, page) is not None:
            tasks = [self._task(entry, page)]
        elif self._task(entry, page) is None and page:
            tasks = entry.get("页段明细") or []
        else:
            tasks = entry.get("页段明细") or []
        notes = []
        for task in tasks:
            if not task:
                continue
            if task.get("处理状态") not in ("待处理", "已领取", "处理中", "已完成"):
                continue
            retests = self._confirmed_retests(entry, task.get("页号"))
            if not retests:
                continue
            readings = "、".join(
                f"检测记录#{row['id']} pH={ph_text(row.get('pH值'))}" for row in retests
            )
            state = {
                "待处理": "待处理",
                "已领取": "待处理",
                "处理中": "处理中",
                "已完成": "已完成",
            }.get(task.get("处理状态"), task.get("处理状态"))
            if task.get("处理状态") == "已完成":
                verdict = (
                    f"原处置单第{task.get('页号')}页已完成，回执固定采用原检测记录"
                    f"#{task.get('采用检测记录')}、pH={task.get('采用读数')}，复测不改写回执"
                )
            elif task.get("复核状态") == "已复核":
                verdict = f"原处置单第{task.get('页号')}页{state}，复测已复核"
            else:
                verdict = (
                    f"原处置单第{task.get('页号')}页{state}，同页复测 {readings}，需要复核"
                )
            notes.append(
                f"第{task.get('页号')}页：{verdict}；仍按确有酸化依据的原检测读数 "
                f"pH={task.get('pH值')} 办理"
            )
        if not notes:
            if any((task or {}).get("处理状态") in ("已领取", "处理中", "已完成") for task in tasks):
                return "未收到同页已确认复测，原单无需复核"
            return "处置尚未领取，暂无复核事项"
        return "；".join(notes)

    def _refresh_review(self, entry) -> None:
        pending = []
        for task in entry.get("页段明细") or []:
            if task.get("处理状态") not in ("待处理", "已领取", "处理中", "已完成"):
                task["复核状态"] = None
                continue
            retests = self._confirmed_retests(entry, task.get("页号"))
            if not retests:
                task["复核状态"] = None
                continue
            if task.get("复核状态") != "已复核":
                task["复核状态"] = "待复核"
            pending.append(task["页号"])
        if pending:
            entry["复核状态"] = "待复核"
            entry["复核说明"] = self._review_note(entry)
        elif any(task.get("复核状态") == "已复核" for task in entry.get("页段明细") or []):
            entry["复核状态"] = "已复核"
        else:
            entry["复核状态"] = None
            entry["复核说明"] = None

    def _with_live_review(self, entry: dict[str, Any]) -> dict[str, Any]:
        """返回读取副本：把最新的同页复测提示带到经办人面前，不改写已存快照。"""
        live = dict(entry)
        if entry.get("status") == "已撤回":
            return live
        live["页段明细"] = [dict(task) for task in entry.get("页段明细") or []]
        pending = False
        for task in live["页段明细"]:
            # 未领取页的复测提示归入“待处理”，只有真正经办中的页才触发复核。
            if task.get("处理状态") not in ("待处理", "已领取", "处理中", "已完成"):
                continue
            retests = self._confirmed_retests(entry, task.get("页号"))
            if retests and task.get("复核状态") != "已复核":
                task["复核状态"] = "待复核"
                pending = True
        if pending:
            live["复核状态"] = "待复核"
            live["复核说明"] = self._review_note(live)
        else:
            live["复核状态"] = entry.get("复核状态")
            live["复核说明"] = entry.get("复核说明")
        live["复核提示"] = self._review_note(live)
        return live

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def treatment_standards(self) -> list[dict[str, Any]]:
        """可供处置单引用的处理标准清单。"""
        listed = [
            {
                "标准编号": row.get("标准编号"),
                "标准名称": row.get("标准名称"),
                "依据": row.get("依据") or row.get("适用范围说明"),
                "适用范围": row.get("适用范围"),
                "status": row.get("status"),
            }
            for row in store.rows("treatment_standard")
        ] if "treatment_standard" in store.module_names() else []
        if not listed:
            listed = [dict(TREATMENT_STANDARDS["severe"], status="已确认")]
        return listed

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in STATUS_ORDER
        }
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录",
            "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
            "page_count": sum(len(row.get("页段明细") or []) for row in rows),
            "open": sum(1 for row in rows if row.get("status") in OPEN_STATUSES),
        }
