"""样本归属授权与转检办理的回归测试（标准库 unittest，独立临时库）。

运行：.venv/bin/python -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="workbench-test-")
os.environ["WORKBENCH_DB"] = os.path.join(_TMP, "workbench.sqlite3")

from app.seed import SEED_ROWS  # noqa: E402
from app.services import SERVICES  # noqa: E402
from app.store import store  # noqa: E402

quality = SERVICES["quality"]
transfer = SERVICES["transfer"]
pesticide = SERVICES["pesticide"]
auth = SERVICES["sampleauth"]


def new_quality(**values):
    entry, missing, message = quality.create_entry(
        {"检测日期": "2026-12-11", "检测项目": "农药残留", **values}
    )
    assert missing == [], message
    return entry


def new_transfer(**values):
    entry, missing, message = transfer.create_entry(
        {"检测项目": "农药残留", "原检测组": "甲组", "接管检测组": "乙组", **values}
    )
    assert missing == [], message
    return entry


def effective_transfer(**values):
    entry = new_transfer(**values)
    result, message = transfer.run_action(entry["id"], "交接生效")
    assert result is not None, message
    return result


def ownership_of(sample, item="农药残留"):
    return next(
        row for row in store.rows("sampleauth")
        if row.get("样本编号") == sample and row.get("检测项目") == item
    )


def new_pesticide(**values):
    record, missing, message = pesticide.create_entry(
        {"施药日期": "2026-12-11", "药剂名称": "毒死蜱", "用量毫升": "30", **values}
    )
    assert missing == [], message
    return record


def patch(module, entry_id, **values):
    """事务提交后返回值是副本，测试里用显式补录模拟页面上的字段填写。"""
    with store.edit(module) as rows:
        row = next(item for item in rows if item.get("id") == entry_id)
        row.update(values)
        return row


class SampleTransferTest(unittest.TestCase):
    def setUp(self):
        """每个用例从示例数据重建，避免样本、交接单在用例之间串用。"""
        for module in ("quality", "transfer", "sampleauth", "pesticide"):
            with store.edit(module) as rows:
                rows[:] = [dict(row) for row in SEED_ROWS[module]]

    def test_transfer_covers_only_listed_sample_and_item(self):
        handover = effective_transfer(样本编号="S-1", 采样批号="B-1")
        new_quality(样本编号="S-2", 采样批号="B-1", 检测组="甲组")
        new_quality(样本编号="S-1", 检测项目="农艺性状", 采样批号="B-1", 检测组="甲组")

        scope = transfer.batch_scope(handover["交接单编号"])
        self.assertTrue(scope["ok"])
        retained = {(row["样本编号"], row["检测项目"]) for row in scope["未列明未拆封样本"]}
        self.assertIn(("S-2", "农药残留"), retained)
        self.assertIn(("S-1", "农艺性状"), retained)
        self.assertNotIn(("S-1", "农药残留"), retained)

    def test_unlisted_sample_stays_with_original_group(self):
        effective_transfer(样本编号="S-1")
        new_quality(样本编号="S-2", 检测组="甲组")
        entry = new_quality(样本编号="S-2", 检测组="乙组")
        ok, message = quality.run_action(entry["id"], "提交确认")
        self.assertIsNone(ok)
        self.assertIn("原检测组", message)

    def test_original_group_can_only_read_after_transfer(self):
        measured = new_quality(样本编号="S-1", 检测组="甲组", 检测结果="0.03mg/kg")
        self.assertEqual(measured["实测人"], "甲组")
        self.assertEqual(measured["拆封样本"], "S-1")
        self.assertEqual(measured["拆封状态"], "已拆封")
        effective_transfer(样本编号="S-1")

        ok, message = quality.run_action(measured["id"], "提交确认")
        self.assertIsNone(ok)
        self.assertIn("只读", message)
        self.assertIn("实测人 甲组", message)
        self.assertIsNone(quality.run_action(measured["id"], "确认检测")[0])

    def test_takeover_group_needs_effective_transfer(self):
        draft = new_transfer(样本编号="S-1")
        new_quality(样本编号="S-1", 检测组="甲组")
        handover = new_quality(样本编号="S-1", 检测组="乙组")
        ok, message = quality.run_action(handover["id"], "提交确认")
        self.assertIsNone(ok)
        self.assertIn("原检测组", message)

        self.assertIsNotNone(transfer.run_action(draft["id"], "交接生效")[0])
        ok, message = quality.run_action(handover["id"], "提交确认")
        self.assertIsNotNone(ok, message)

    def test_one_effective_result_per_sample_item(self):
        effective_transfer(样本编号="S-1")
        first = new_quality(样本编号="S-1", 检测组="乙组", 检测结果="0.04mg/kg")
        self.assertIsNotNone(quality.run_action(first["id"], "提交确认")[0])
        self.assertIsNotNone(quality.run_action(first["id"], "确认检测")[0])

        second = new_quality(样本编号="S-1", 检测组="乙组", 检测结果="0.05mg/kg")
        ok, message = quality.run_action(second["id"], "确认检测")
        self.assertIsNone(ok)
        self.assertIn("生效报告", message)
        self.assertIsNone(quality.run_action(second["id"], "提交确认")[0])

        # 报告尚待核对时可以继续核对，但只能保留一份生效结论。
        effective = [
            row for row in store.rows("quality")
            if row.get("样本编号") == "S-1" and row.get("status") == "已确认"
        ]
        self.assertEqual(len(effective), 1)

    def test_pesticide_requires_handover_and_effective_result(self):
        handover = effective_transfer(样本编号="S-1")
        record = new_pesticide()
        patch("pesticide", record["id"], 实际经办="植保-王")
        ok, message = pesticide.run_action(record["id"], "办理处置")
        self.assertIsNone(ok)
        self.assertIn("原田样品编号", message)

        patch("pesticide", record["id"], 原田样品编号="S-1", 检测项目="农药残留")
        ok, message = pesticide.run_action(record["id"], "办理处置")
        self.assertIsNone(ok)
        self.assertIn("交接单", message)

        patch("pesticide", record["id"], 样本转检交接单编号=handover["交接单编号"])
        ok, message = pesticide.run_action(record["id"], "办理处置")
        self.assertIsNone(ok)
        self.assertIn("有效检测结果", message)

        report = new_quality(样本编号="S-1", 检测组="乙组", 检测结果="0.04mg/kg")
        quality.run_action(report["id"], "提交确认")
        quality.run_action(report["id"], "确认检测")

        ok, message = pesticide.run_action(record["id"], "办理处置")
        self.assertIsNotNone(ok, message)
        saved = next(row for row in store.rows("pesticide") if row["id"] == record["id"])
        self.assertIn(handover["交接单编号"], saved["处置记载"])
        self.assertIn("植保-王", saved["处置记载"])
        self.assertIn("S-1", saved["处置记载"])
        self.assertIn("RPT-", saved["处置记载"])

    def test_retry_without_response_does_not_create_second_report(self):
        payload = {"样本编号": "S-1", "检测组": "甲组", "检测结果": "0.02mg/kg"}
        first = new_quality(**payload)
        retried = new_quality(**payload)
        self.assertEqual(retried["id"], first["id"])
        self.assertEqual(
            len([row for row in store.rows("quality") if row.get("样本编号") == "S-1"]), 1
        )

        quality.run_action(first["id"], "提交确认")
        quality.run_action(first["id"], "确认检测")
        again = new_quality(**payload)
        self.assertEqual(again["id"], first["id"])
        self.assertIsNotNone(quality.run_action(first["id"], "确认检测")[0])
        effective = [
            row for row in store.rows("quality")
            if row.get("样本编号") == "S-1" and row.get("status") == "已确认"
        ]
        self.assertEqual(len(effective), 1)

    def test_reopen_keeps_original_fact_and_report(self):
        measured = new_quality(样本编号="S-1", 检测组="甲组", 检测结果="0.03mg/kg")
        quality.run_action(measured["id"], "提交确认")
        quality.run_action(measured["id"], "确认检测")

        result, message = auth.run_action(ownership_of("S-1")["id"], "重新打开样本")
        self.assertIsNotNone(result)
        self.assertIn("不生成第二份正式结果", message)
        self.assertIn("甲组", message)
        effective = [
            row for row in store.rows("quality")
            if row.get("样本编号") == "S-1" and row.get("status") == "已确认"
        ]
        self.assertEqual(len(effective), 1)

    def test_transfer_authorization_records_readonly_scope(self):
        effective_transfer(样本编号="S-1")
        ownership = ownership_of("S-1")
        self.assertEqual(ownership["原组权限"], "只读")
        self.assertIn("只", ownership["原组办理范围"])
        self.assertTrue(ownership["接管组复核时间"])
        self.assertEqual(ownership["接管检测组"], "乙组")

    def test_original_group_measurement_is_kept_after_transfer(self):
        measured = new_quality(样本编号="S-1", 检测组="甲组", 检测结果="0.03mg/kg")
        effective_transfer(样本编号="S-1")
        result, message = auth.run_action(ownership_of("S-1")["id"], "补录实测值")
        self.assertIsNotNone(result)
        self.assertEqual(ownership_of("S-1")["实测值"], "0.03mg/kg")
        self.assertEqual(ownership_of("S-1")["实测人"], "甲组")
        self.assertEqual(ownership_of("S-1")["拆封样本"], "S-1")
        # 补录不产生第二份正式结果。
        self.assertEqual(
            len([row for row in store.rows("quality") if row.get("样本编号") == "S-1"]), 1
        )

    def test_manual_authorization_requires_effective_handover(self):
        entry, missing, _ = auth.create_entry(
            {"样本编号": "S-1", "检测项目": "农药残留", "原检测组": "甲组", "接管检测组": "乙组"}
        )
        self.assertEqual(missing, [])
        ok, message = auth.run_action(entry["id"], "转检授权")
        self.assertIsNone(ok)
        self.assertIn("交接单", message)

    def test_withdrawing_handover_restores_original_group(self):
        handover = effective_transfer(样本编号="S-1")
        ok, message = transfer.run_action(handover["id"], "撤回交接")
        self.assertIsNotNone(ok, message)
        ownership = ownership_of("S-1")
        self.assertEqual(ownership["原组权限"], "可办理")
        self.assertEqual(ownership["接管检测组"], "")

        entry = new_quality(样本编号="S-1", 检测组="甲组", 检测结果="0.01mg/kg")
        self.assertIsNotNone(quality.run_action(entry["id"], "提交确认")[0])


    def test_disposal_without_transfer_uses_effective_result(self):
        """未转检的样本不强制交接单，但仍必须有有效结果和实际经办。"""
        report = new_quality(样本编号="S-9", 检测组="甲组", 检测结果="0.01mg/kg")
        quality.run_action(report["id"], "提交确认")
        quality.run_action(report["id"], "确认检测")

        record = new_pesticide(原田样品编号="S-9", 检测项目="农药残留")
        ok, message = pesticide.run_action(record["id"], "办理处置")
        self.assertIsNone(ok)
        self.assertIn("实际经办", message)

        patch("pesticide", record["id"], 实际经办="植保-李")
        ok, message = pesticide.run_action(record["id"], "办理处置")
        self.assertIsNotNone(ok, message)
        saved = next(row for row in store.rows("pesticide") if row["id"] == record["id"])
        self.assertIn("S-9", saved["处置记载"])
        self.assertIn("植保-李", saved["处置记载"])

    def test_plain_pesticide_record_still_confirms(self):
        record = new_pesticide()
        ok, message = pesticide.run_action(record["id"], "确认植保")
        self.assertIsNotNone(ok, message)

    def test_disposal_check_lists_missing_items(self):
        effective_transfer(样本编号="S-1")
        record = new_pesticide(原田样品编号="S-1", 检测项目="农药残留", 实际经办="植保-王")
        check = pesticide.disposal_check(record["id"])
        self.assertTrue(check["ok"])
        self.assertFalse(check["可办理"])
        self.assertIn("尚无有效检测结果", check["待补事项"])


if __name__ == "__main__":
    unittest.main(verbosity=2)