"""流水线测试：断言简历中的每个数字都由数据真实算出。

运行：python -m unittest discover -s tests -v
（先运行 python run_all.py 生成 results/ 与 audit/，或直接跑本测试，
测试会从 data/ 原始数据独立重算清洗与指标。）
"""

import csv
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import generate_data, metrics
from src.clean_data import load_and_clean, load_csv


class TestPipelineNumbers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = load_and_clean(ROOT / "data")
        cls.clean = cls.result["clean"]
        cls.funnel = metrics.compute_funnel(cls.clean)
        cls.retention = metrics.compute_retention(cls.clean)
        cls.rfm = metrics.compute_rfm(cls.clean)

    def test_raw_and_clean_counts(self):
        self.assertEqual(self.result["raw_count"], 97717)
        self.assertEqual(len(self.result["removed"]), 1158)
        self.assertEqual(len(self.clean), 96559)
        self.assertEqual(
            self.result["raw_count"] - len(self.result["removed"]),
            len(self.clean))

    def test_dirty_breakdown(self):
        counts = self.result["reason_counts"]
        self.assertEqual(set(counts),
                         {"duplicate", "missing_value",
                          "future_time", "orphan_dimension"})
        self.assertEqual(counts["duplicate"], 312)
        self.assertEqual(counts["missing_value"], 287)
        self.assertEqual(counts["future_time"], 264)
        self.assertEqual(counts["orphan_dimension"], 295)
        self.assertEqual(sum(counts.values()), 1158)
        # 每条被剔除行都有原因，且原因分布与汇总一致
        for row in self.result["removed"]:
            self.assertIn(row["reason_code"], counts)
            self.assertTrue(row["reason_label"])

    def test_funnel_browse_to_favorite_is_largest_drop(self):
        rows = self.funnel["rows"]
        self.assertEqual([r["stage"] for r in rows],
                         ["browse", "favorite", "cart", "purchase"])
        browse_to_favorite = rows[1]["step_conversion_pct"]
        self.assertEqual(round(browse_to_favorite, 1), 36.8)
        step_conversions = [r["step_conversion_pct"] for r in rows[1:]]
        self.assertEqual(min(step_conversions), browse_to_favorite)
        # 漏斗人数单调递减，购买阶段人数 = 付费用户数
        users = [r["users"] for r in rows]
        self.assertEqual(users, sorted(users, reverse=True))
        self.assertEqual(users[-1], self.rfm["paying_users"])

    def test_retention(self):
        summary = self.retention["summary"]
        self.assertEqual(round(summary["d1"]["retention_pct"], 1), 21.9)
        self.assertEqual(round(summary["d7"]["retention_pct"], 1), 13.1)
        # 分母为观察期完整的队列用户数，分子不超过分母
        for key in ("d1", "d7"):
            self.assertLessEqual(summary[key]["retained_users"],
                                 summary[key]["denominator_users"])
            self.assertGreater(summary[key]["denominator_users"], 0)

    def test_rfm_segments(self):
        self.assertEqual(self.rfm["paying_users"], 349)
        rows = self.rfm["rows"]
        self.assertEqual(len(rows), 6)
        self.assertEqual(sum(r["users"] for r in rows), 349)
        by_segment = {r["segment"]: r for r in rows}
        self.assertIn("重要保持", by_segment)
        self.assertIn("低价值客户", by_segment)
        low_value = by_segment["低价值客户"]
        self.assertEqual(low_value["users"], 140)
        self.assertEqual(round(low_value["user_share_pct"], 1), 40.1)
        # 重要保持人均消费为各群最高
        keep = by_segment["重要保持"]
        self.assertEqual(keep["avg_monetary"],
                         max(r["avg_monetary"] for r in rows))

    def test_result_tables_exist(self):
        results = sorted((ROOT / "results").glob("*.csv"))
        self.assertEqual(len(results), 8)
        for path in results:
            rows = load_csv(path)
            self.assertGreater(len(rows), 0, path.name)
        report = (ROOT / "results" / "report.html").read_text(encoding="utf-8")
        for text in ("36.8%", "21.9%", "13.1%", "40.1%", "重要保持"):
            self.assertIn(text, report)
        # 报告自包含：无外部资源引用
        self.assertNotIn("http://", report)
        self.assertNotIn("https://", report)
        self.assertNotIn("<script", report)

    def test_removed_rows_audit_file(self):
        with open(ROOT / "audit" / "removed_rows.csv",
                  encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1158)
        self.assertTrue(all(r["reason_code"] and r["reason_label"]
                            for r in rows))

    def test_generator_determinism(self):
        """固定种子重新生成，三个数据文件与仓库内版本字节一致。"""
        with tempfile.TemporaryDirectory() as tmp:
            stats = generate_data.generate(Path(tmp))
            self.assertEqual(stats["raw_events"], 97717)
            self.assertEqual(stats["clean_events"], 96559)
            self.assertEqual(stats["dirty_events"], 1158)
            for name, digest in stats["sha256"].items():
                committed = hashlib.sha256(
                    (ROOT / "data" / name).read_bytes()).hexdigest()
                self.assertEqual(digest, committed, name)


if __name__ == "__main__":
    unittest.main()
