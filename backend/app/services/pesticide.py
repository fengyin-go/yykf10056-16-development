"""植保记录领域服务：凭样本转检交接单和有效结果办理原田样品处置。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.sampleauth import (
    auth_for,
    effective_quality,
    effective_transfer,
    group_of,
    sample_of,
    text,
)
from app.store import store


class PesticideService(BaseModuleService):
    MODULE = "pesticide"
    ENTITY = "植保记录"
    OPERATION_TERM = "确认植保"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "施药日期", "药剂名称", "用量毫升", "防治对象", "田块编号",
        "原田样品编号", "检测项目", "样本转检交接单编号", "有效报告编号",
        "处置方式", "处置日期", "实际经办", "处置记载", "登记编号",
        "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["施药日期", "药剂名称", "用量毫升"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认植保": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        # 「办理处置」只用于原田样品处置；普通植保记录仍按原流程「确认植保」。
        if action == "办理处置":
            return self._dispose(entry, confirm=False)
        if action == "确认植保" and text(entry.get("原田样品编号")):
            return self._dispose(entry, confirm=True)

        resolved, message = super()._run_action(entry_id, action)
        return resolved, message

    def _apply_update(self, entry: dict[str, Any], values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """处置办理前把交接单、实际经办和处置方式补到本行；不改报告和检测事实。"""
        for field, value in values.items():
            if field in self.LIST_FIELDS:
                entry[field] = value
        if not text(entry.get("实际经办")):
            return entry, "缺少实际经办，处置记载必须落到实际经办人"
        return entry, (
            f"已补录处置字段：样本 {text(entry.get('原田样品编号'))} 由 {text(entry.get('实际经办'))} 经办"
        )

    def _dispose(self, entry: dict[str, Any], confirm: bool) -> tuple[dict[str, Any] | None, str]:
        sample = text(entry.get("原田样品编号"))
        item = text(entry.get("检测项目"))
        transfer_no = text(entry.get("样本转检交接单编号"))
        operator = text(entry.get("实际经办"))
        if not sample:
            return None, "缺少原田样品编号，无法关联处置样本"
        if not item:
            return None, "缺少检测项目，处置只能按具体样本项目办理"
        if not operator:
            return None, "缺少实际经办，处置记载必须落到实际经办人"

        # 样本项目已经转检时必须凭生效交接单办理；未转检的沿用原检测组有效结果。
        has_transfer = any(
            row.get("status") == "已生效" and sample_of(row) == sample and text(row.get("检测项目")) == item
            for row in store.rows("transfer")
        )
        transfer = None
        if transfer_no or has_transfer:
            if not transfer_no:
                return None, (
                    f"样本 {sample} 的{item}已转检，缺少样本转检交接单编号，"
                    "植保处置须凭交接单办理"
                )
            transfer = effective_transfer(sample, item, transfer_no)
            if transfer is None:
                return None, f"样本转检交接单 {transfer_no} 未生效或未列明样本 {sample} 的{item}"

        reports = effective_quality(sample, item)
        if not reports:
            return None, f"样本 {sample} 的{item}尚无有效检测结果，不能办理处置"
        report = reports[0]
        auth = auth_for(sample, item)
        if auth is not None and text(auth.get("报告编号")) not in ("", text(report.get("报告编号"))):
            return None, (
                f"样本 {sample} 的{item}有效结果与授权报告不一致，"
                f"以 {text(report.get('报告编号'))} 为准"
            )

        entry["原田样品编号"] = sample
        entry["检测项目"] = item
        if transfer is not None:
            entry["样本转检交接单编号"] = text(transfer.get("交接单编号"))
        entry["有效报告编号"] = text(report.get("报告编号"))
        handover_part = (
            f"凭交接单 {text(transfer.get('交接单编号'))}，"
            if transfer is not None else ""
        )
        entry["处置记载"] = (
            f"{handover_part}按有效报告 "
            f"{text(report.get('报告编号'))}（{text(report.get('检测结果'))}，"
            f"实测人 {text(report.get('实测人')) or group_of(report)}）"
            f"处置原田样品 {sample} 的{item}；实际经办 {operator}"
        )
        entry["报告状态"] = "已生效"
        entry["pending"] = not confirm
        entry["status"] = "已确认" if confirm else "待确认"
        entry["abnormal"] = False
        return entry, (
            f"植保记录已{handover_part}按有效报告 {text(report.get('报告编号'))} "
            f"办理原田样品 {sample} 的{item}处置，实际经办 {operator}"
        )

    def disposal_check(self, pesticide_id: int) -> dict:
        """办理处置前的自查：交接单、有效报告、实际经办、实测事实是否齐备。"""
        entry = store.find(self.MODULE, pesticide_id)
        if entry is None:
            return {"ok": False, "error": f"植保记录 {pesticide_id} 不存在"}
        sample = text(entry.get("原田样品编号"))
        item = text(entry.get("检测项目"))
        transfer_no = text(entry.get("样本转检交接单编号"))
        reports = effective_quality(sample, item) if sample and item else []
        transfer = effective_transfer(sample, item, transfer_no) if transfer_no else None
        reasons = []
        if not sample:
            reasons.append("缺少原田样品编号")
        if not item:
            reasons.append("缺少检测项目")
        if not text(entry.get("实际经办")):
            reasons.append("缺少实际经办")
        if transfer_no and transfer is None:
            reasons.append(f"交接单 {transfer_no} 未生效或未列明该样本项目")
        if sample and item and not reports:
            reasons.append("尚无有效检测结果")
        return {
            "ok": True,
            "原田样品编号": sample,
            "检测项目": item,
            "样本转检交接单编号": transfer_no,
            "交接单生效": transfer is not None,
            "有效报告": [
                {
                    "报告编号": text(row.get("报告编号")),
                    "检测结果": text(row.get("检测结果")),
                    "实测人": text(row.get("实测人")),
                    "拆封样本": text(row.get("拆封样本")),
                }
                for row in reports
            ],
            "实际经办": text(entry.get("实际经办")),
            "处置记载": text(entry.get("处置记载")),
            "可办理": not reasons,
            "待补事项": reasons,
        }

    def suggest_residue_check(self, pesticide_id: int) -> dict:
        """农药喷洒 → 质检生成：喷药后建议生成药残检测项。"""
        pest = store.find(self.MODULE, pesticide_id)
        if not pest:
            return {"ok": False, "error": f"植保记录 {pesticide_id} 不存在"}
        qualities = store.rows("quality")
        existing = [q for q in qualities if pest.get("药剂名称", "") in (q.get("登记编号", ""))]
        result = {
            "ok": True,
            "spray_date": pest.get("施药日期"),
            "pesticide_name": pest.get("药剂名称"),
            "target": pest.get("防治对象"),
            "check_items": ["农药残留安全检测", "施药量合规检测"],
            "existing_quality_count": len(existing),
        }
        sample = text(pest.get("原田样品编号"))
        if sample:
            result["sample"] = sample
            result["transfers"] = [
                row.get("交接单编号")
                for row in store.rows("transfer")
                if sample_of(row) == sample and row.get("status") == "已生效"
            ]
        return result
