"""Run with the project interpreter using python -m unittest -v."""

from dataclasses import replace
from math import isclose
import unittest

from streamlit.testing.v1 import AppTest

from analysis_model import Portfolio, find_target, load_orders


HEADER = (
    "Order_ID,Order_Date,Category,City,Units,Gross_Sales_INR,Net_Sales_INR,Unit_Cost_INR,"
    "Delivery_Cost_INR,Return_Handling_Cost_INR,Returned,Return_Reason,"
    "Promised_Delivery_Hours,Actual_Delivery_Hours,Customer_Rating,Contribution_Profit_INR"
)
KEPT = "one,2025-01-01,Audio,North,2,240,200,30,10,0,No,,20,18,4,130"
RETURNED = "two,2025-01-02,Homeware,South,1,120,100,30,10,8,Yes,Damaged,20,24,2,-48"
SAMPLE = f"{HEADER}\n{KEPT}\n{RETURNED}\n".encode()
MODIFIED = SAMPLE.replace(b"Damaged", b"Wrong item").replace(b",240,200,", b",240,180,").replace(b",4,130", b",4,110")


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.orders, self.notes = load_orders(SAMPLE)
        self.portfolio = Portfolio.from_orders(self.orders)

    def test_baseline_and_combined_interventions(self):
        historical = self.portfolio.scenario()
        self.assertEqual(historical, self.portfolio.scenario((0, 0, 0)))
        self.assertEqual(self.notes, [])
        self.assertEqual(historical["gross"], 360)
        self.assertEqual(historical["discount"], 60)
        self.assertEqual(historical["refund"], 100)
        self.assertEqual(historical["revenue"], 200)
        self.assertEqual(historical["profit"], 82)
        self.assertEqual(historical["margin"], 41)
        self.assertEqual(historical["return_rate"], 50)
        estimate = self.portfolio.scenario((0.5, 0.5, 0.25))
        self.assertEqual(estimate["discount"], 30)
        self.assertEqual(estimate["refund"], 55)
        self.assertEqual(estimate["revenue"], 275)
        self.assertEqual(estimate["profit"], 166)
        self.assertEqual(estimate["return_rate"], 25)
        self.assertTrue(isclose(estimate["margin"], 100 * 166 / 275))
        modified, notes = load_orders(MODIFIED)
        self.assertEqual(notes, [])
        self.assertEqual(Portfolio.from_orders(modified).scenario()["profit"], 62)

    def test_goal_statuses_and_cap(self):
        limits = (0.2, 0.3, 0.1)
        for metric, target in (("profit", 110), ("margin", 47)):
            with self.subTest(metric=metric):
                status, solution, maximum = find_target(self.portfolio, metric, target, limits)
                self.assertEqual(status, "feasible")
                self.assertTrue(all(0 <= value <= cap for value, cap in zip(solution, limits)))
                self.assertGreaterEqual(self.portfolio.scenario(solution)[metric], target)
                self.assertEqual(find_target(self.portfolio, metric, maximum[metric] + 0.01, limits)[0],
                                 "unattainable")
        self.assertEqual(find_target(self.portfolio, "margin", 41, limits)[0], "baseline")
        zero_cost = replace(self.portfolio, product_cost=0, delivery=0, handling=0, returned_handling=0)
        self.assertEqual(find_target(zero_cost, "margin", 100, limits)[0], "baseline")
        only_returns = Portfolio.from_orders(self.orders.loc[self.orders["Returned"]])
        self.assertIsNone(only_returns.scenario()["margin"])
        self.assertEqual(find_target(only_returns, "margin", 1, (0, 0, 0))[0], "unattainable")
        self.assertEqual(find_target(only_returns, "margin", 1, (0, 1, 0))[0], "feasible")
        for metric, value in (("unknown", 90), ("margin", 101), ("profit", float("inf"))):
            with self.assertRaises(ValueError):
                find_target(self.portfolio, metric, value, limits)
        with self.assertRaises(ValueError):
            self.portfolio.scenario((0, -0.1, 0))

    def test_validation_and_duplicate_cleanup(self):
        for content, message in (
            (b"", "empty"),
            (b"Units\n1\n", "Missing required columns"),
            (HEADER.encode(), "no orders"),
            (SAMPLE + b"wrong,row\n", "wrong number of fields"),
            (SAMPLE.replace(b",No,,", b",Maybe,,"), "Returned must be"),
            (SAMPLE.replace(b"240,200", b"240,300"), "cannot exceed"),
            (SAMPLE.replace(b",200,", b",inf,"), "invalid values"),
            (SAMPLE.replace(b"2025-01-02", b"2025-01-32"), "YYYY-MM-DD"),
            (SAMPLE + RETURNED.replace("Damaged", "Other").encode(), "conflicting records"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                load_orders(content)
        deduped, notes = load_orders(SAMPLE + RETURNED.encode())
        self.assertEqual(len(deduped), 2)
        self.assertIn("Removed 1 repeated", notes[0])


class StreamlitTests(unittest.TestCase):
    def test_upload_filters_scenarios_and_session_isolation(self):
        first = AppTest.from_file("app.py", default_timeout=20).run()
        self.assertIn("Upload a compatible", first.info[0].value)
        first.file_uploader[0].upload("alternative-name.csv", SAMPLE, "text/csv").run()
        self.assertFalse(first.exception)
        self.assertIn("Management Insights", [heading.value for heading in first.header])
        self.assertEqual(first.metric[2].value, "₹82")
        self.assertEqual(first.metric[6].value, "3.00 / 5")
        self.assertEqual(first.metric[7].value, "50.00%")
        self.assertEqual(first.table[1].value["Historical"].tolist(), first.table[1].value["Scenario"].tolist())
        first.slider(key="selection_scenario_1").set_value(50).run()
        self.assertEqual(first.table[1].value.loc[7, "Scenario"], "₹136.00")
        first.number_input(key="selection_goal_margin").set_value(99.0).run()
        self.assertIn("Unattainable", first.warning[-1].value)
        first.number_input(key="selection_goal_margin").set_value(47.0).run()
        self.assertIn("Feasible", first.success[-1].value)
        first.radio(key="selection_target_measure").set_value("Contribution profit").run()
        first.number_input(key="selection_goal_profit").set_value(110.0).run()
        self.assertIn("Feasible", first.success[-1].value)

        second = AppTest.from_file("app.py", default_timeout=20).run()
        self.assertFalse(second.metric)
        second.file_uploader[0].upload("alternative-name.csv", MODIFIED, "text/csv").run()
        self.assertFalse(second.exception)
        self.assertEqual(second.metric[2].value, "₹62")
        self.assertTrue(any("Wrong item" in item.value for item in second.text))
        self.assertEqual(second.slider(key="selection_scenario_1").value, 0)
        first.run()
        self.assertEqual(first.metric[2].value, "₹82")
        self.assertEqual(first.slider(key="selection_scenario_1").value, 50)

        first.multiselect(key="selection_Category").set_value(["Audio"]).run()
        self.assertEqual(first.metric[2].value, "₹130")
        first.multiselect(key="selection_City").set_value(["South"]).run()
        self.assertIn("No orders match", first.info[0].value)
        first.file_uploader[0].set_value(("alternative-name.csv", MODIFIED, "text/csv")).run()
        self.assertFalse(first.exception)
        self.assertEqual(first.metric[2].value, "₹62")
        self.assertEqual(first.multiselect(key="selection_Category").value, [])
        self.assertEqual(first.slider(key="selection_scenario_1").value, 0)
        first.checkbox(key="selection_use_date").check().run()
        start, end = first.date_input(key="selection_dates").value
        self.assertLess(start, end)
        first.date_input(key="selection_dates").set_value((end, end)).run()
        self.assertEqual(first.metric[2].value, "−₹48")
        first.file_uploader[0].clear().run()
        self.assertIn("Upload a compatible", first.info[0].value)
        self.assertFalse(first.metric)
        first.file_uploader[0].upload("invalid.csv", b"Units\n1\n", "text/csv").run()
        self.assertIn("Missing required columns", first.error[0].value)
        self.assertFalse(first.exception)


if __name__ == "__main__":
    unittest.main()
