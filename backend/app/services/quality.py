"""品质检测领域服务：报告按样本+项目控制，同一项目最多一份生效结论。"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.services.sampleauth import (
    AUTH_PENDING,
    AUTH_REVIEW,
    AUTH_TRANSFERRED,
    AUTH_WITHDRAWN,
    ORIGINAL_GROUP,
    SAMPLE_FIELD,
    TRANSFER_NO,
    auth_for,
    describe_measured,
    effective_quality,
    effective_transfer,
    group_of,
    item_of,
    measured_fact,
    sample_of,
    text,
)
from app.store import store


class QualityService(BaseModuleService):
    MODULE = "quality"
    ENTITY = "品质检测"
    OPERATION_TERM = "确认检测"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "检测日期", "样本编号", "检测项目", "检测结果", "检测组", "采样批号",
        "实测人", "拆封样本", "拆封状态", "报告编号", "报告状态", "样本转检交接单编号",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["检测日期", "样本编号", "检测项目"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认检测": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _prepare_create(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str], str]:
        sample, item = sample_of(entry), item_of(entry)
        if not text(entry.get("检测组")):
            entry["检测组"] = text(entry.get("负责人"))
        entry["报告状态"] = "未提交"
        self._stamp_measurement(entry)
        self._ensure_auth(entry)

        # 原提交请求丢失响应时重试，只回读原记录，不再生成第二份。
        duplicate = next(
            (
                row for row in store.rows(self.MODULE)
                if sample_of(row) == sample and item_of(row) == item
                and group_of(row) == group_of(entry)
                and text(row.get("检测结果")) == text(entry.get("检测结果"))
                and row.get("status") != "已撤回"
            ),
            None,
        )
        if duplicate is not None:
            return duplicate, [], (
                f"样本 {sample} 的{item}已存在本检测组记录，沿用原记录 "
                f"{text(duplicate.get('报告编号')) or '#' + str(duplicate.get('id'))}，不重复生成"
            )
        return entry, [], f"{self.ENTITY}已登记"

    @staticmethod
    def _ensure_auth(entry: dict[str, Any]) -> None:
        """首次登记样本项目时建立归属授权，之后一律按授权判断办理权限。"""
        sample, item = sample_of(entry), item_of(entry)
        if not sample or not item or auth_for(sample, item) is not None:
            return
        # 原检测组沿用最早登记该样本项目的检测组，避免后登记的其他组被当成原组。
        existing = sorted(
            (
                row for row in store.rows(QualityService.MODULE)
                if sample_of(row) == sample and item_of(row) == item
            ),
            key=lambda row: int(row.get("id", 0)),
        )
        owner = group_of(existing[0]) if existing else (group_of(entry) or text(entry.get("负责人")))
        with store.edit("sampleauth"):
            rows = store.rows("sampleauth")
            if any(sample_of(row) == sample and item_of(row) == item for row in rows):
                return
            rows.append({
                "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                "status": AUTH_PENDING,
                "pending": False,
                "abnormal": False,
                "归属状态": AUTH_PENDING,
                SAMPLE_FIELD: sample,
                "检测项目": item,
                "采样批号": text(entry.get("采样批号")),
                ORIGINAL_GROUP: owner,
                "接管检测组": "",
                "交接单编号": "",
                "拆封状态": text(entry.get("拆封状态")) or "未拆封",
                "拆封人": text(entry.get("拆封人")),
                "拆封样本": text(entry.get("拆封样本")),
                "实测人": text(entry.get("实测人")),
                "实测值": text(entry.get("检测结果")),
                "原组权限": "可办理",
                "原组办理范围": "本样本项目由原检测组办理",
                "接管组办理范围": "",
                "接管组复核时间": "",
                "报告编号": text(entry.get("报告编号")),
                "报告状态": "",
                "处置状态": "",
                "登记编号": text(entry.get("登记编号")),
                "备注说明": "由品质检测登记建立",
            })

    @staticmethod
    def _stamp_measurement(entry: dict[str, Any]) -> None:
        """有检测结果即视为已拆封实测，必须留下实测人和拆封样本。"""
        if not text(entry.get("检测结果")):
            return
        if not text(entry.get("检测组")):
            entry["检测组"] = text(entry.get("负责人"))
        if not text(entry.get("实测人")):
            entry["实测人"] = group_of(entry) or "未登记实测人"
        entry["拆封状态"] = "已拆封"
        if not text(entry.get("拆封样本")):
            entry["拆封样本"] = sample_of(entry)
        if not text(entry.get("拆封人")):
            entry["拆封人"] = entry["实测人"]
        if not text(entry.get("报告编号")):
            entry["报告编号"] = f"RPT-{int(entry.get('id', 0) or 0):04d}"

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "提交确认":
            return self._submit(entry)
        if action == "确认检测":
            return self._confirm(entry)

        resolved, message = super()._run_action(entry_id, action)
        if resolved is not None and action == "撤回记录":
            resolved["报告状态"] = "已撤回"
        return resolved, message

    def _ownership_block(self, entry: dict[str, Any]) -> str | None:
        """按样本授权判断当前检测组能否办理；返回拒绝原因或 None。"""
        sample, item = sample_of(entry), item_of(entry)
        if not sample or not item:
            return "缺少样本编号或检测项目，无法按样本授权办理"
        group = group_of(entry)
        auth = auth_for(sample, item)
        if auth is None:
            return None
        status = text(auth.get("status"))
        if status == AUTH_WITHDRAWN:
            return f"样本 {sample} 的{item}授权已撤回，不能继续办理"
        if status in (AUTH_TRANSFERRED, AUTH_REVIEW):
            takeover = text(auth.get("接管检测组"))
            if not group:
                return f"样本 {sample} 的{item}已转检，缺少检测组无法办理"
            if group != takeover and text(auth.get(TRANSFER_NO)):
                fact = measured_fact(sample, item, str(entry.get("检测组") or ""))
                return (
                    f"样本 {sample} 的{item}已转检给 {takeover}，原检测组只读，"
                    f"仅可补录实测值（{describe_measured(fact)}），不能提交或签发报告"
                )
            return None
        if status == AUTH_PENDING and text(auth.get(ORIGINAL_GROUP)) and group != text(auth.get(ORIGINAL_GROUP)):
            return (
                f"样本 {sample} 的{item}归属原检测组 {text(auth.get(ORIGINAL_GROUP))}，"
                f"转检生效前只能由原检测组办理"
            )
        return None

    def _submit(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        sample, item = sample_of(entry), item_of(entry)
        if effective_quality(sample, item):
            report = effective_quality(sample, item)[0]
            return None, (
                f"样本 {sample} 的{item}已有生效报告 {text(report.get('报告编号'))}，"
                "同一项目只能有一份生效结论"
            )
        blocked = self._ownership_block(entry)
        if blocked:
            return None, blocked

        entry["status"] = "待确认"
        entry["pending"] = True
        entry["abnormal"] = False
        entry["报告状态"] = "待核对"
        self._stamp_measurement(entry)
        transfer = effective_transfer(sample, item)
        note = f"；凭交接单 {text(transfer.get('交接单编号'))} 提交" if transfer else ""
        return entry, f"样本 {sample} 的{item}已提交确认{note}"

    def _confirm(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        sample, item = sample_of(entry), item_of(entry)
        if entry.get("status") == "已确认":
            return entry, (
                f"样本 {sample} 的{item}已生效，沿用报告 {text(entry.get('报告编号'))}，不重复签发"
            )
        if not text(entry.get("检测结果")):
            return None, f"样本 {sample} 的{item}缺少检测结果，不能签发报告"
        others = [
            row for row in effective_quality(sample, item) if row.get("id") != entry.get("id")
        ]
        if others:
            return None, (
                f"样本 {sample} 的{item}已有生效报告 {text(others[0].get('报告编号'))}，"
                "同一项目最多一份生效结论"
            )
        blocked = self._ownership_block(entry)
        if blocked:
            return None, blocked

        self._stamp_measurement(entry)
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["报告状态"] = "已生效"
        entry["报告编号"] = text(entry.get("报告编号")) or f"RPT-{int(entry.get('id', 0) or 0):04d}"
        entry["报告生效时间"] = text(entry.get("报告生效时间")) or date.today().isoformat()

        auth = auth_for(sample, item)
        if auth is not None:
            with store.edit("sampleauth"):
                # 事务内重新定位，避免改到事务外的旧副本。
                rows = store.rows("sampleauth")
                auth = next(
                    (
                        row for row in rows
                        if row.get("id") == auth.get("id")
                    ),
                    None,
                )
                if auth is not None:
                    auth["报告编号"] = entry["报告编号"]
                    auth["报告状态"] = "已生效"
                    auth["实测值"] = text(entry.get("检测结果"))
                    auth["实测人"] = text(entry.get("实测人")) or group_of(entry)
                    auth["拆封样本"] = text(entry.get("拆封样本")) or sample
                    auth["拆封状态"] = "已拆封"
                    if not text(auth.get("样本转检交接单编号")):
                        auth["样本转检交接单编号"] = text(entry.get("样本转检交接单编号"))

        transfer = effective_transfer(sample, item)
        handover = f"，凭交接单 {text(transfer.get('交接单编号'))}" if transfer else ""
        return entry, (
            f"样本 {sample} 的{item}报告 {entry['报告编号']} 已生效{handover}；"
            f"处置引用实测事实：{describe_measured(entry)}"
        )

    # ---- 供植保记录和跨模块查询读取 ----
    def report_view(self, quality_id: int) -> dict[str, Any]:
        """按检测记录回看样本归属、实测事实和报告可否继续核对。"""
        entry = store.find(self.MODULE, quality_id)
        if entry is None:
            return {"ok": False, "error": f"品质检测 {quality_id} 不存在"}
        sample, item = sample_of(entry), item_of(entry)
        auth = auth_for(sample, item)
        effective = effective_quality(sample, item)
        pending = [
            row for row in store.rows(self.MODULE)
            if sample_of(row) == sample and item_of(row) == item
            and row.get("status") in ("草稿", "待确认")
        ]
        fact = measured_fact(sample, item, group_of(entry))
        transfer = effective_transfer(sample, item)
        return {
            "ok": True,
            "样本编号": sample,
            "检测项目": item,
            "检测组": group_of(entry),
            "归属状态": text(auth.get("归属状态")) if auth else "未授权",
            "原检测组": text(auth.get(ORIGINAL_GROUP)) if auth else group_of(entry),
            "接管检测组": text(auth.get("接管检测组")) if auth else "",
            "原组权限": text(auth.get("原组权限")) if auth else "",
            "原组办理范围": text(auth.get("原组办理范围")) if auth else "",
            "接管组复核时间": text(auth.get("接管组复核时间")) if auth else "",
            "有效报告": [
                {
                    "报告编号": text(row.get("报告编号")),
                    "检测结果": text(row.get("检测结果")),
                    "检测组": group_of(row),
                    "实测人": text(row.get("实测人")),
                    "拆封样本": text(row.get("拆封样本")),
                }
                for row in effective
            ],
            "待核对报告": [
                {
                    "记录编号": row.get("id"),
                    "状态": row.get("status"),
                    "检测组": group_of(row),
                    "检测结果": text(row.get("检测结果")),
                    "实测人": text(row.get("实测人")),
                    "拆封样本": text(row.get("拆封样本")),
                }
                for row in pending
            ],
            "原实测事实": (
                {
                    "实测人": text(fact.get("实测人")) or group_of(fact),
                    "拆封样本": text(fact.get("拆封样本")) or sample_of(fact),
                    "实测值": text(fact.get("检测结果")),
                    "来源记录": fact.get("id"),
                    "检测组": group_of(fact),
                }
                if fact else None
            ),
            "转检交接单": (
                {
                    "交接单编号": text(transfer.get("交接单编号")),
                    "接管检测组": text(transfer.get("接管检测组")),
                    "接管组复核时间": text(transfer.get("接管组复核时间")),
                    "原组办理范围": text(transfer.get("原组办理范围")),
                }
                if transfer else None
            ),
            "可继续核对": entry.get("status") != "已撤回",
        }
