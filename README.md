# Order Profitability

A Streamlit dashboard for reviewing historical contribution, comparing interventions and testing a contribution target. Upload an order CSV to begin.

## Run locally

The project was developed and tested with **Python 3.12**. Create the isolated `.venv` once using an installed Python 3.12 interpreter. Use the environment's interpreter for dependency installation and app execution.

On Windows, in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
```

If the launcher does not list your Python 3.12 installation, use its full executable path for the first command.

On macOS or Linux:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1
```

Open [the local dashboard](http://127.0.0.1:8501) and upload a CSV in the sidebar. Run the automated checks with the same interpreter and `-m unittest -v`. The tests use synthetic CSVs generated in memory.

## CSV format

Use a UTF-8, comma-delimited file of up to 10 MB with one row per order and case-sensitive column names. Any filename ending in `.csv` is accepted.

| Required column | Meaning |
| --- | --- |
| `Units` | Positive whole number of units on the order |
| `Gross_Sales_INR` | Order amount before discounts |
| `Net_Sales_INR` | Order amount charged after discounts and before any refund, at or below gross sales |
| `Unit_Cost_INR` | Product cost per unit |
| `Delivery_Cost_INR` | Outbound delivery expense for the whole order |
| `Return_Handling_Cost_INR` | Recorded return-handling expense for the whole order |
| `Returned` | Yes/No, True/False or 1/0 |

Financial inputs are nonnegative numeric INR amounts without thousands separators or currency symbols. Optional fields:

- `Category`, `Campaign`, `City`, `Product`, and `Sales_Channel` enable grouping and filtering.
- `Order_Date` in `YYYY-MM-DD` format enables date filtering. Applying a date filter excludes orders without dates.
- `Customer_Rating` on a 1–5 scale, `Promised_Delivery_Hours`, and `Actual_Delivery_Hours` enable service metrics. Only rated or timed orders enter the respective denominators.
- `Return_Reason` adds context on recorded returns. `List_Price_INR` and `Contribution_Profit_INR` allow consistency checks. `Discount_Pct`, if present, is validated on a 0–100 scale. Recorded sales determine the discount amount.
- `Order_ID` enables duplicate detection. Repeated records with the same ID and supported fields are counted once. Conflicting records with the same ID must be corrected before upload.

Extra columns are ignored. Blank optional group labels appear as Unspecified. Required invalid values and malformed rows produce an error so that financial totals are not silently understated.

## Financial and scenario model

The dashboard subtracts recorded discounts and full refunds from gross sales to get **retained revenue**. It then subtracts product cost (`Units × Unit_Cost_INR`), outbound delivery and return handling to get **contribution profit**. Product cost stays incurred on returns. **Contribution margin** divides contribution profit by retained revenue and is undefined if retained revenue is zero. Return rate is the share of orders marked returned. Figures exclude overhead, taxes and expenses outside the supplied fields.

The scenario assumes a fixed order mix and quantity. Discount recovery increases charged prices toward list price. Return prevention acts proportionally on observed returns, reduces refunds and eligible handling expense, and retains the new charged price on prevented returns. Outbound savings reduce the delivery expense across the selected orders. This accounts for the interaction between prices and returns. There is no modeled demand response, inventory recovery, or implementation expense.

Goal seeking finds the smallest common fraction of the three intervention limits that reaches the target, then rounds up within the limits. The upper corner of the intervention limits gives the maximum modeled result because revenue is nondecreasing and remaining costs are nonnegative and nonincreasing. A target above this maximum is unattainable under the specified assumptions and limits. A feasible result is a candidate for evaluation. The model does not optimize cost or infer causal effects.

## Privacy and deployment

Uploads and calculations are handled in memory for the connected browser session. The app has no shared upload cache, external API calls or upload storage. Changing or removing an upload resets its filters and scenario settings. Streamlit usage statistics are disabled in `.streamlit/config.toml`. Do not upload confidential or personal data to a public deployment.

When ready to deploy, publish the application files and configuration to GitHub while keeping input CSVs, `.venv` and secrets ignored. In Streamlit Community Cloud, choose the repository and branch, set the entry point to `app.py`, and select **Python 3.12** in Advanced settings. Community Cloud installs the dependencies from `requirements.txt`. The app opens with an upload prompt and runs without secrets. [Streamlit Community Cloud deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)
