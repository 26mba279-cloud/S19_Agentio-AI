"""Validation, contribution accounting, and scenario calculations."""

import csv
from dataclasses import dataclass
from io import StringIO

import numpy as np
import pandas as pd


MONEY = (
    "Gross_Sales_INR", "Net_Sales_INR", "Unit_Cost_INR", "Delivery_Cost_INR",
    "Return_Handling_Cost_INR",
)
REQUIRED = ("Units", "Returned", *MONEY)
SEGMENTS = {
    "Category": "Category", "Campaign": "Campaign", "City": "City",
    "Product": "Product", "Sales_Channel": "Sales channel",
}
OPTIONAL_NUMBERS = (
    "List_Price_INR", "Discount_Pct", "Contribution_Profit_INR", "Customer_Rating",
    "Promised_Delivery_Hours", "Actual_Delivery_Hours",
)
OPTIONAL = ("Order_ID", "Order_Date", "Return_Reason", *SEGMENTS, *OPTIONAL_NUMBERS)
METRICS = ("gross", "discount", "refund", "revenue", "product_cost", "delivery", "handling", "profit")
LEVERS = ("Recover discounts", "Prevent returns", "Reduce outbound delivery cost")
MAX_BYTES = 10 * 1024 * 1024


def load_orders(content):
    if not content:
        raise ValueError("The CSV is empty.")
    if len(content) > MAX_BYTES:
        raise ValueError("The CSV exceeds the 10 MB upload limit.")
    try:
        reader = csv.reader(StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        header = [column.strip() for column in next(reader, [])]
        if not header:
            raise ValueError("The CSV has no header.")
        if "" in header or len(set(header)) != len(header):
            raise ValueError("Column headers must be nonblank and unique.")
        missing = [column for column in REQUIRED if column not in header]
        if missing:
            raise ValueError("Missing required columns: " + ", ".join(missing))
        selected = [column for column in header if column in (*REQUIRED, *OPTIONAL)]
        locations = [header.index(column) for column in selected]
        records = []
        for row in reader:
            if not row or (len(row) == 1 and not row[0].strip()):
                continue
            if len(row) != len(header):
                raise ValueError(f"CSV line {reader.line_num} has the wrong number of fields.")
            records.append([row[index].strip() for index in locations])
    except UnicodeDecodeError:
        raise ValueError("Save the CSV using UTF-8 encoding and upload it again.") from None
    except csv.Error:
        raise ValueError("The CSV has invalid quoting or a field that is too large.") from None
    if not records:
        raise ValueError("The CSV contains column headers but no orders.")
    orders = pd.DataFrame(records, columns=selected)
    notes = []
    if "Order_ID" in orders:
        if orders["Order_ID"].eq("").any():
            raise ValueError("Order_ID must be present on every row when supplied.")
        before = len(orders)
        orders = orders.drop_duplicates().copy()
        removed = before - len(orders)
        if removed:
            notes.append(f"Removed {removed:,} repeated records with the same order ID and values.")
        if orders["Order_ID"].duplicated().any():
            raise ValueError("Order_ID contains conflicting records. Supply one row per order.")

    for column in ("Units", *MONEY, *OPTIONAL_NUMBERS):
        if column not in orders:
            continue
        source = orders[column]
        values = pd.to_numeric(source, errors="coerce").astype(float)
        invalid = ~np.isfinite(values)
        if column in OPTIONAL_NUMBERS:
            invalid &= source.ne("")
        if column != "Contribution_Profit_INR":
            invalid |= values.lt(0)
        if column == "Units":
            invalid |= values.lt(1) | (values % 1).ne(0)
        if column == "Customer_Rating":
            invalid |= values.lt(1) | values.gt(5)
        if column == "Discount_Pct":
            invalid |= values.gt(100)
        if invalid.any():
            raise ValueError(f"{column} has {int(invalid.sum()):,} invalid values. See the expected CSV format.")
        orders[column] = values

    returned = orders["Returned"].str.lower().map({
        "yes": True, "no": False, "true": True, "false": False, "1": True, "0": False,
    })
    if returned.isna().any():
        raise ValueError("Returned must be Yes/No, True/False, or 1/0 on every row.")
    orders["Returned"] = returned.astype(bool)
    if orders["Net_Sales_INR"].gt(orders["Gross_Sales_INR"]).any():
        raise ValueError("Net_Sales_INR cannot exceed Gross_Sales_INR. Net sales must be before refunds.")

    if "Order_Date" in orders:
        source = orders["Order_Date"]
        dates = pd.to_datetime(source.where(source.str.fullmatch(r"\d{4}-\d{2}-\d{2}")),
                               format="%Y-%m-%d", errors="coerce")
        if (dates.isna() & source.ne("")).any():
            raise ValueError("Order_Date must use YYYY-MM-DD for every nonblank date.")
        orders["Order_Date"] = dates
    for column in (*SEGMENTS, "Return_Reason"):
        if column in orders:
            orders[column] = orders[column].replace("", "Unspecified")

    orders["gross"] = orders["Gross_Sales_INR"]
    orders["discount"] = orders["gross"] - orders["Net_Sales_INR"]
    orders["refund"] = orders["Net_Sales_INR"].where(orders["Returned"], 0.0)
    orders["revenue"] = orders["Net_Sales_INR"] - orders["refund"]
    orders["product_cost"] = orders["Units"] * orders["Unit_Cost_INR"]
    orders["delivery"] = orders["Delivery_Cost_INR"]
    orders["handling"] = orders["Return_Handling_Cost_INR"]
    orders["profit"] = orders["revenue"] - orders["product_cost"] - orders["delivery"] - orders["handling"]
    # Bound the total financial magnitude so arbitrary CSV values cannot overflow the model.
    total_magnitude = orders[list(METRICS)].abs().to_numpy().sum()
    if not np.isfinite(total_magnitude) or total_magnitude > 1e15:
        raise ValueError("The financial amounts exceed the supported aggregate magnitude of INR 10¹⁵.")

    for field, calculated, label in (
        ("Contribution_Profit_INR", orders["profit"], "reported contribution profit"),
        ("List_Price_INR", orders["gross"] / orders["Units"], "reported unit list price"),
    ):
        if field in orders:
            discrepancy = orders[field].notna() & ((orders[field] - calculated).abs() > 0.011)
            if discrepancy.any():
                notes.append(f"{int(discrepancy.sum()):,} orders differ from {label}. The dashboard uses recorded sales and the documented profit formula.")
    return orders, notes


def percent(numerator, denominator):
    return 100 * numerator / denominator if denominator > 0 else None


@dataclass(frozen=True)
class Portfolio:
    orders: int
    returns: int
    gross: float
    discount: float
    refund: float
    revenue: float
    product_cost: float
    delivery: float
    handling: float
    returned_discount: float
    returned_handling: float

    @classmethod
    def from_orders(cls, orders):
        returned = orders.loc[orders["Returned"]]
        totals = orders[list(METRICS[:-1])].sum().to_dict()
        return cls(len(orders), len(returned), **totals,
                   returned_discount=float(returned["discount"].sum()),
                   returned_handling=float(returned["handling"].sum()))

    def scenario(self, interventions=(0, 0, 0)):
        if len(interventions) != 3 or any(not np.isfinite(value) or not 0 <= value <= 1
                                          for value in interventions):
            raise ValueError("Each intervention must be between 0% and 100%.")
        price, prevent, ship = interventions
        discount = self.discount * (1 - price)
        refund = (self.refund + self.returned_discount * price) * (1 - prevent)
        revenue = self.revenue + (self.discount - self.returned_discount) * price + (
            self.refund + self.returned_discount * price
        ) * prevent
        delivery = self.delivery * (1 - ship)
        handling = self.handling - self.returned_handling * prevent
        profit = revenue - self.product_cost - delivery - handling
        return {
            "gross": self.gross, "discount": discount, "refund": refund, "revenue": revenue,
            "product_cost": self.product_cost, "delivery": delivery, "handling": handling,
            "profit": profit, "margin": percent(profit, revenue),
            "return_rate": percent(self.returns * (1 - prevent), self.orders),
        }


def find_target(portfolio, metric, target, limits):
    """Find the smallest common fraction of the limits that reaches the goal."""
    if metric not in {"profit", "margin"} or not np.isfinite(target) or (metric == "margin" and target > 100):
        raise ValueError("Enter a finite profit target or a margin no greater than 100%.")

    def reaches(result):
        return result[metric] is not None and result[metric] >= target

    maximum = portfolio.scenario(limits)
    if reaches(portfolio.scenario()):
        return "baseline", (0, 0, 0), maximum
    if not reaches(maximum):
        return "unattainable", None, maximum
    low, high = 0.0, 1.0
    for _ in range(50):
        fraction = (low + high) / 2
        if reaches(portfolio.scenario(tuple(limit * fraction for limit in limits))):
            high = fraction
        else:
            low = fraction
    # Round intervention rates up to the nearest 0.1 percentage point within each cap.
    solution = tuple(min(limit, float(np.ceil(limit * high * 1000)) / 1000) for limit in limits)
    if not reaches(portfolio.scenario(solution)):
        return "not_found", None, maximum
    return "feasible", solution, maximum


def segment_summary(orders, dimension):
    groups = orders.groupby(dimension, sort=False, observed=True)
    result = groups.agg(orders=("profit", "size"), revenue=("revenue", "sum"),
                        profit=("profit", "sum"), return_rate=("Returned", "mean"),
                        gross=("gross", "sum"), discount=("discount", "sum"))
    result["margin"] = 100 * result["profit"] / result["revenue"].where(result["revenue"].gt(0))
    result["discount_rate"] = 100 * result["discount"] / result["gross"].where(result["gross"].gt(0))
    result["return_rate"] *= 100
    return result.reset_index().sort_values("profit")
