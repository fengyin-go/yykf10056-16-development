"""样本归属授权：把在途药残样本的原检测组、接管组和可办理范围固定到样本+项目。

转检只覆盖交接单上列明的具体样本和检测项目；其余未拆封样本仍留在原检测组。
已经测到的数值始终保留实测人和拆封样本，后续复核、重开和现场处置都沿用这份事实。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

SAMPLE_FIELD = "样本编号"
ITEM_FIELD = "检测项目"
ORIGINAL_GROUP = "原检测组"
TAKEOVER_GROUP = "接管检测组"
TRANSFER_NO = "交接单编号"

TRANSFER_MODULE = "transfer"
QUALITY_MODULE = "quality"
PESTICIDE_MODULE = "pesticide"

AUTH_PENDING = "原组办理"
AUTH_TRANSFERRED = "转检生效"
AUTH_REVIEW = "接管组复核"
AUTH_CLOSED = "已归档"
AUTH_WITHDRAWN = "已撤回"


def text(value: Any) -> str:
    return str(value or "").strip()


def sample_of(row: dict[str, Any]) -> str:
    return text(row.get(SAMPLE_FIELD))


def item_of(row: dict[str, Any]) -> str:
    return text(row.get(ITEM_FIELD))


def group_of(row: dict[str, Any]) -> str:
    """检测组缺省时沿用负责人，兼容历史记录。"""
    return text(row.get("检测组")) or text(row.get("负责人"))


def rows_for(module: str) -> list[dict[str, Any]]:
    return store.rows(module)


def auth_for(sample: str, item: str) -> dict[str, Any] | None:
    """样本+项目是最小授权单位，不能按整批样本或以邻代全。"""
    key = (text(sample), text(item))
    if not all(key):
        return None
    return next(
        (
            row for row in rows_for("sampleauth")
            if sample_of(row) == key[0] and item_of(row) == key[1]
        ),
        None,
    )


def transfer_by_no(transfer_no: str) -> dict[str, Any] | None:
    number = text(transfer_no)
    if not number:
        return None
    return next(
        (row for row in rows_for(TRANSFER_MODULE) if text(row.get(TRANSFER_NO)) == number),
        None,
    )


def effective_transfer(sample: str, item: str, transfer_no: str | None = None) -> dict[str, Any] | None:
    """只有已生效的交接单才能支撑办理，草稿/待确认/已撤回都不行。"""
    number = text(transfer_no)
    for row in rows_for(TRANSFER_MODULE):
        if row.get("status") != "已生效":
            continue
        if sample_of(row) != text(sample) or item_of(row) != text(item):
            continue
        if number and text(row.get(TRANSFER_NO)) != number:
            continue
        return row
    return None


def quality_rows(sample: str, item: str) -> list[dict[str, Any]]:
    return [
        row for row in rows_for(QUALITY_MODULE)
        if sample_of(row) == text(sample) and item_of(row) == text(item)
    ]


def effective_quality(sample: str, item: str) -> list[dict[str, Any]]:
    return [row for row in quality_rows(sample, item) if row.get("status") == "已确认"]


def pending_quality(sample: str, item: str) -> list[dict[str, Any]]:
    """已经留下检测值但尚未签发的记录，代表“报告尚待核对”。"""
    return [
        row for row in quality_rows(sample, item)
        if row.get("status") in ("草稿", "待确认")
    ]


def measured_fact(sample: str, item: str, group: str = "") -> dict[str, Any] | None:
    """找出样本已经实测过的事实：有检测结果的那一条，优先原检测组。"""
    candidates = [row for row in quality_rows(sample, item) if text(row.get("检测结果"))]
    if not candidates:
        return None
    if group:
        preferred = [row for row in candidates if group_of(row) == group]
        if preferred:
            candidates = preferred
    return sorted(candidates, key=lambda row: int(row.get("id", 0)))[0]


def describe_measured(fact: dict[str, Any] | None) -> str:
    if not fact:
        return "尚未留下实测值"
    measurer = text(fact.get("实测人")) or group_of(fact) or "未登记实测人"
    value = text(fact.get("检测结果")) or text(fact.get("实测值"))
    sample = text(fact.get("拆封样本")) or sample_of(fact)
    return f"实测人 {measurer}，拆封样本 {sample}，实测值 {value}"


def default_report_no(entry: dict[str, Any]) -> str:
    existing = text(entry.get("报告编号"))
    if existing:
        return existing
    return f"RPT-{int(entry.get('id', 0) or 0):04d}"


class SampleAuthService(BaseModuleService):
    MODULE = "sampleauth"
    ENTITY = "样本归属授权"
    OPERATION_TERM = "转检授权"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "样本编号", "检测项目", "采样批号", "原检测组", "接管检测组", "归属状态",
        "交接单编号", "拆封状态", "拆封人", "拆封样本", "实测人", "实测值",
        "原组权限", "原组办理范围", "接管组办理范围", "接管组复核时间",
        "报告编号", "处置状态", "登记编号", "备注说明",
    ]
    REQUIRED_FIELDS = ["样本编号", "检测项目", "原检测组"]
    STATUS_ORDER = [AUTH_PENDING, AUTH_TRANSFERRED, AUTH_REVIEW, AUTH_CLOSED, AUTH_WITHDRAWN]
    ACTION_RULES = {
        "转检授权": AUTH_TRANSFERRED,
        "接管组复核": AUTH_REVIEW,
        "归档": AUTH_CLOSED,
        "撤回授权": AUTH_WITHDRAWN,
    }
    NEGATIVE_ACTIONS = ["撤回授权"]

    def _prepare_create(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str], str]:
        entry["归属状态"] = entry.get("status")
        if not text(entry.get("原组权限")):
            entry["原组权限"] = "可办理"
        if not text(entry.get("原组办理范围")):
            entry["原组办理范围"] = "本样本项目由原检测组办理"
        return entry, [], f"{self.ENTITY}已登记"

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "转检授权":
            return self._authorize_transfer(entry)
        if action == "补录实测值":
            return self._record_measurement(entry)
        if action == "重新打开样本":
            return self._reopen(entry)

        resolved, message = super()._run_action(entry_id, action)
        if resolved is not None:
            resolved["归属状态"] = resolved.get("status")
            if action == "接管组复核":
                resolved["接管组复核时间"] = text(resolved.get("接管组复核时间")) or date.today().isoformat()
        return resolved, message

    def _live(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """事务内重新定位记录，避免写到打开事务前的旧副本。"""
        rows = store.rows(self.MODULE)
        return next((row for row in rows if row.get("id") == entry.get("id")), None)

    def _authorize_transfer(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        entry = self._live(entry)
        if entry is None:
            return None, "样本归属授权已不存在或已归档"
        sample, item = sample_of(entry), item_of(entry)
        if not sample or not item:
            return None, "缺少样本编号或检测项目，无法按样本授权"
        takeover = text(entry.get(TAKEOVER_GROUP))
        if not takeover:
            return None, "缺少接管检测组，无法转检授权"
        if takeover == text(entry.get(ORIGINAL_GROUP)):
            return None, "接管检测组不能与原检测组相同"
        transfer_no = text(entry.get(TRANSFER_NO))
        if not transfer_no:
            return None, "缺少样本转检交接单编号，转检授权须凭交接单办理"
        handover = transfer_by_no(transfer_no)
        if handover is None:
            return None, f"样本转检交接单 {transfer_no} 不存在，不能据此授权"
        if handover.get("status") != "已生效":
            return None, f"样本转检交接单 {transfer_no} 尚未生效，不能授权接管"
        if sample_of(handover) != sample or item_of(handover) != item:
            return None, f"交接单 {transfer_no} 未列明样本 {sample} 的检测项目 {item}"
        if text(handover.get(TAKEOVER_GROUP)) != takeover:
            return None, (
                f"交接单 {transfer_no} 的接管检测组为 {text(handover.get(TAKEOVER_GROUP))}，"
                f"与授权填写的 {takeover} 不一致"
            )
        other = next(
            (
                row for row in rows_for(self.MODULE)
                if row is not entry and sample_of(row) == sample and item_of(row) == item
                and row.get("status") in (AUTH_TRANSFERRED, AUTH_REVIEW)
                and text(row.get(TRANSFER_NO)) not in ("", transfer_no)
            ),
            None,
        )
        if other is not None:
            return None, (
                f"样本 {sample} 的{item}已由交接单 {text(other.get(TRANSFER_NO))} 授权接管，"
                "不能重复授权"
            )

        entry["样本转检交接单编号"] = transfer_no
        entry["status"] = AUTH_TRANSFERRED
        entry["归属状态"] = AUTH_TRANSFERRED
        entry["pending"] = False
        entry["abnormal"] = False
        entry["原组权限"] = "只读"
        entry["原组办理范围"] = "仅可补录已实测值，不得提交或签发报告"
        entry["接管组办理范围"] = "报告提交、生效签发与复核"
        if not text(entry.get("接管组复核时间")):
            entry["接管组复核时间"] = date.today().isoformat()
        if text(entry.get("实测值")):
            entry["status"] = AUTH_REVIEW
            entry["归属状态"] = AUTH_REVIEW
        return entry, (
            f"样本 {sample} 的{item}已授权接管组 {takeover} 办理；"
            f"原检测组仅可只读并补录实测值，接管组复核时点 {entry['接管组复核时间']}"
        )

    def _record_measurement(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """原组在转检生效后仍可补录已经发生的实测事实，但不能据此签发第二份报告。"""
        entry = self._live(entry)
        if entry is None:
            return None, "样本归属授权已不存在或已归档"
        if entry.get("status") == AUTH_WITHDRAWN:
            return None, "授权已撤回，不能再补录实测值"
        sample, item = sample_of(entry), item_of(entry)
        fact = measured_fact(sample, item, text(entry.get(ORIGINAL_GROUP)))
        if fact is not None:
            entry["实测值"] = fact.get("检测结果")
            entry["实测人"] = text(entry.get("实测人")) or text(fact.get("实测人")) or group_of(fact)
            entry["拆封样本"] = text(entry.get("拆封样本")) or sample
            entry["拆封状态"] = "已拆封"
            entry["拆封人"] = text(entry.get("拆封人")) or entry["实测人"]
        elif not text(entry.get("实测值")):
            return None, f"样本 {sample} 的{item}尚无实测值可补录"
        entry["pending"] = False
        return entry, (
            f"已补录实测值：{describe_measured(entry)}；"
            "实测事实保留在原样本项目下，不会另生成报告"
        )

    def _reopen(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """重开样本只返回原记录事实，绝不新增第二份正式结果。"""
        entry = self._live(entry)
        if entry is None:
            return None, "样本归属授权已不存在或已归档"
        sample, item = sample_of(entry), item_of(entry)
        reports = effective_quality(sample, item)
        fact = measured_fact(sample, item, text(entry.get(ORIGINAL_GROUP)))
        if reports:
            report = reports[0]
            return entry, (
                f"样本 {sample} 的{item}已有生效报告 {text(report.get('报告编号'))}，"
                f"重开沿用原记录，不生成第二份正式结果；{describe_measured(fact)}"
            )
        if fact is not None:
            return entry, (
                f"样本 {sample} 的{item}尚无生效报告，沿用原实测记录，不生成第二份正式结果；"
                f"{describe_measured(fact)}"
            )
        return None, f"样本 {sample} 的{item}没有可沿用的原检测记录"
