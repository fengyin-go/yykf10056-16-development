"""样本转检交接：按交接单列明的样本编号与检测项目生效，未列明的样本不跟着走。"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.services.sampleauth import (
    AUTH_PENDING,
    AUTH_REVIEW,
    ORIGINAL_GROUP,
    SAMPLE_FIELD,
    SampleAuthService,
    TAKEOVER_GROUP,
    TRANSFER_MODULE,
    TRANSFER_NO,
    auth_for,
    effective_transfer,
    group_of,
    item_of,
    sample_of,
    text,
)
from app.store import store

QUALITY_MODULE = "quality"


class TransferService(BaseModuleService):
    MODULE = TRANSFER_MODULE
    ENTITY = "样本转检交接单"
    OPERATION_TERM = "交接生效"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "交接单编号", "样本编号", "检测项目", "采样批号", "原检测组", "接管检测组",
        "移交人", "接收人", "原组权限", "原组办理范围", "接管组办理范围",
        "接管组复核时间", "生效时间", "登记编号", "备注说明",
    ]
    REQUIRED_FIELDS = ["样本编号", "检测项目", "原检测组", "接管检测组"]
    STATUS_ORDER = ["草稿", "待确认", "已生效", "已撤回"]
    ACTION_RULES = {
        "提交交接": "待确认",
        "交接生效": "已生效",
        "撤回交接": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回交接"]

    def _prepare_create(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str], str]:
        if text(entry.get(ORIGINAL_GROUP)) == text(entry.get(TAKEOVER_GROUP)):
            return None, ["接管检测组不能与原检测组相同"], ""
        if not text(entry.get(TRANSFER_NO)):
            entry[TRANSFER_NO] = self._next_number()
        if not text(entry.get("原组权限")):
            entry["原组权限"] = "只读"
        if not text(entry.get("原组办理范围")):
            entry["原组办理范围"] = "转检生效后原检测组只读，仅可补录已实测值"
        if not text(entry.get("接管组办理范围")):
            entry["接管组办理范围"] = "按交接单列明的样本和项目办理报告提交与生效签发"
        return entry, [], f"{self.ENTITY}已登记"

    def _next_number(self) -> str:
        numbers = []
        for row in store.rows(self.MODULE):
            value = text(row.get(TRANSFER_NO))
            if value.startswith("SHT-") and value[4:].isdigit():
                numbers.append(int(value[4:]))
        return f"SHT-{max(numbers, default=0) + 1:04d}"

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "交接生效":
            return self._make_effective(entry)
        if action == "撤回交接":
            resolved, message = super()._run_action(entry_id, action)
            if resolved is not None:
                resolved["原组权限"] = "恢复办理"
                resolved["原组办理范围"] = "交接已撤回，样本按原检测组权限办理"
                self._restore_auth(resolved)
            return resolved, message

        if action == "提交交接":
            if effective_transfer(sample_of(entry), item_of(entry)):
                return None, (
                    f"样本 {sample_of(entry)} 的{item_of(entry)}已有生效交接单，"
                    "同一项目只能有一个接管组"
                )
        resolved, message = super()._run_action(entry_id, action)
        return resolved, message

    def _make_effective(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        sample, item = sample_of(entry), item_of(entry)
        if not sample or not item:
            return None, "缺少样本编号或检测项目，转检只能按具体样本项目生效"
        takeover = text(entry.get(TAKEOVER_GROUP))
        if not takeover:
            return None, "缺少接管检测组，不能生效"
        if takeover == text(entry.get(ORIGINAL_GROUP)):
            return None, "接管检测组不能与原检测组相同"
        other = next(
            (
                row for row in store.rows(self.MODULE)
                if row.get("status") == "已生效" and row.get("id") != entry.get("id")
                and sample_of(row) == sample and item_of(row) == item
            ),
            None,
        )
        if other is not None:
            return None, (
                f"样本 {sample} 的{item}已有生效交接单 {text(other.get(TRANSFER_NO))}，"
                "不能重复接管"
            )

        entry["status"] = "已生效"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["生效时间"] = text(entry.get("生效时间")) or date.today().isoformat()
        entry["原组权限"] = text(entry.get("原组权限")) or "只读"
        entry["原组办理范围"] = (
            text(entry.get("原组办理范围")) or "转检生效后原检测组只读，仅可补录已实测值"
        )
        entry["接管组办理范围"] = (
            text(entry.get("接管组办理范围")) or "按交接单列明的样本和项目办理报告提交与生效签发"
        )
        entry["接管组复核时间"] = text(entry.get("接管组复核时间")) or entry["生效时间"]

        auth = self._sync_auth(entry)
        fact_note = ""
        if auth is not None and text(auth.get("实测值")):
            fact_note = (
                f"；原实测值由 {text(auth.get('实测人')) or group_of(entry) or '原检测组'} 留存，"
                "接管组复核时沿用"
            )
        retained = self._retained_samples(entry)
        retained_note = (
            f"；同批未列明样本 {len(retained)} 个仍由原检测组办理" if retained else ""
        )
        return entry, (
            f"交接单 {text(entry.get(TRANSFER_NO))} 已生效：样本 {sample} 的{item}由 "
            f"{takeover} 接管，原检测组只读{fact_note}{retained_note}"
        )

    @staticmethod
    def _auth_fields() -> list[str]:
        return list(
            SampleAuthService.LIST_FIELDS
            + ["status", "pending", "abnormal"]
            + ["样本转检交接单编号", "拆封人", "报告状态", "报告生效时间"]
        )

    def _sync_auth(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """转检生效同步样本授权，避免交接单与授权表各说各话。"""
        sample, item = sample_of(entry), item_of(entry)
        with store.edit("sampleauth"):
            rows = store.rows("sampleauth")
            auth = next(
                (
                    row for row in rows
                    if sample_of(row) == sample and item_of(row) == item
                ),
                None,
            )
            if auth is None:
                auth = {
                    "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                    **dict.fromkeys(self._auth_fields(), ""),
                }
                auth.update({
                    SAMPLE_FIELD: sample,
                    "检测项目": item,
                    "采样批号": text(entry.get("采样批号")),
                    ORIGINAL_GROUP: text(entry.get(ORIGINAL_GROUP)),
                    "拆封状态": "未拆封",
                    "原组权限": "只读",
                    "原组办理范围": entry["原组办理范围"],
                    "登记编号": text(entry.get(TRANSFER_NO)),
                    "备注说明": "由样本转检交接单生效生成",
                    "status": "转检生效",
                    "pending": False,
                    "abnormal": False,
                })
                rows.append(auth)
            else:
                for field in self._auth_fields():
                    auth.setdefault(field, "")
            auth["status"] = AUTH_REVIEW if text(auth.get("实测值")) else "转检生效"
            auth["归属状态"] = auth["status"]
            auth["pending"] = False
            auth["abnormal"] = False
            auth[TAKEOVER_GROUP] = text(entry.get(TAKEOVER_GROUP))
            auth[TRANSFER_NO] = text(entry.get(TRANSFER_NO))
            auth["原组权限"] = "只读"
            auth["原组办理范围"] = entry["原组办理范围"]
            auth["接管组办理范围"] = entry["接管组办理范围"]
            auth["接管组复核时间"] = entry["接管组复核时间"]
        return auth

    def _restore_auth(self, entry: dict[str, Any]) -> None:
        sample, item = sample_of(entry), item_of(entry)
        auth = auth_for(sample, item)
        if auth is None:
            return
        with store.edit("sampleauth"):
            if text(auth.get(TRANSFER_NO)) != text(entry.get(TRANSFER_NO)):
                return
            auth["status"] = AUTH_PENDING
            auth["归属状态"] = AUTH_PENDING
            auth[TAKEOVER_GROUP] = ""
            auth[TRANSFER_NO] = ""
            auth["原组权限"] = "可办理"
            auth["原组办理范围"] = "交接已撤回，样本按原检测组权限办理"

    def _retained_samples(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        """同一采样批中未拆封、仅列在草稿交接单里的样本仍归原检测组办理。

        未列明指的是没有任何已提交（待确认/已生效）交接单覆盖它；草稿单只是意向，
        不能据此把样本从原组拿走。
        """
        batch = text(entry.get("采样批号"))
        if not batch:
            return []
        covered = {
            (sample_of(row), item_of(row))
            for row in store.rows(self.MODULE)
            if row.get("status") in ("待确认", "已生效")
        }
        retained: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for module in (QUALITY_MODULE, "sampleauth"):
            for row in store.rows(module):
                if text(row.get("采样批号")) != batch:
                    continue
                key = (sample_of(row), item_of(row))
                if key in covered or key in seen:
                    continue
                if text(row.get("拆封状态")) == "已拆封":
                    continue
                seen.add(key)
                retained.append(row)
        return retained

    def batch_scope(self, transfer_no: str) -> dict[str, Any]:
        """查看一张交接单实际覆盖范围和留在原组的样本。"""
        entry = next(
            (row for row in store.rows(self.MODULE) if text(row.get(TRANSFER_NO)) == text(transfer_no)),
            None,
        )
        if entry is None:
            return {"ok": False, "error": f"交接单 {transfer_no} 不存在"}
        return {
            "ok": True,
            "交接单编号": text(entry.get(TRANSFER_NO)),
            "status": entry.get("status"),
            "样本编号": sample_of(entry),
            "检测项目": item_of(entry),
            "生效范围": "仅列明的样本和检测项目",
            "原组权限": entry.get("原组权限"),
            "原组办理范围": entry.get("原组办理范围"),
            "接管组复核时间": entry.get("接管组复核时间"),
            "未列明未拆封样本": [
                {SAMPLE_FIELD: sample_of(row), "检测项目": item_of(row), "采样批号": row.get("采样批号")}
                for row in self._retained_samples(entry)
            ],
        }
