# Technical Discussion Notes: Time-Based Forecast Validation System

---

## 1. High-Level Data Model & Schema Design

The schema is organized into two primary layers:
1. **Ingestion & Feature Storage (Data Input)**: Products, historic weekly sales, immutable price change event logs, and weekly unit costs.
2. **MLOps & Validation Storage (Model Output)**: Experiment tracking, rolling origin validation rounds, and atomic forecast outputs.

### Entity-Relationship Diagram

```mermaid
erDiagram
    PRODUCT ||--o{ WEEKLY_SALE : has
    PRODUCT ||--o{ UNIT_PRICE_EVENT : logs
    PRODUCT ||--o{ UNIT_COST : incurs
    PRODUCT ||--o{ VALIDATION_PREDICTION : forecasted_in
    
    EXPERIMENT_CONFIG ||--o{ VALIDATION_ROUND : runs
    VALIDATION_ROUND ||--o{ VALIDATION_PREDICTION : generates
    
    PRODUCT {
        varchar product_id PK
        varchar category
        varchar name
    }
    WEEKLY_SALE {
        varchar product_id PK, FK
        date week_start_date PK
        int units_sold
    }
    UNIT_PRICE_EVENT {
        bigint event_id PK
        varchar product_id FK
        timestamp effective_from
        timestamp recorded_at
        decimal unit_price
    }
    UNIT_COST {
        varchar product_id PK, FK
        date week_start_date PK
        decimal unit_cost
    }
    EXPERIMENT_CONFIG {
        int experiment_id PK
        varchar name
        varchar algorithm
        varchar code_version_sha
        jsonb hyperparameters
        jsonb validation_config
        timestamp data_snapshot_ts
        timestamp created_at
    }
    VALIDATION_ROUND {
        int round_id PK
        int experiment_id FK
        int fold_index "UNIQUE (experiment_id, fold_index)"
        date train_start_week
        date train_end_week
        timestamp forecast_origin
        date test_start_week
        date test_end_week
        varchar status
        jsonb summary_metrics
    }
    VALIDATION_PREDICTION {
        int round_id PK, FK
        varchar product_id PK, FK
        date forecast_week_start PK
        int horizon_step
        decimal predicted_units
        decimal actual_units
        decimal gridded_unit_price
        decimal ffilled_unit_cost
        boolean is_cost_imputed
        decimal predicted_revenue
        decimal actual_revenue
        decimal predicted_profit
        decimal actual_profit
    }
```

### Key Schema Design Decisions:
- **One `EXPERIMENT_CONFIG` Row = One Experiment**: A row in `experiment_config` captures everything needed to reproduce an experiment: algorithm, `hyperparameters`, code version, the rolling-origin parameters in `validation_config` (window type, initial window, step size, horizon), and the `data_snapshot_ts` of the input data. Changing any of these creates a new `experiment_id`, so results from different setups never mix.
- **Multi-Round & Multi-Model Traceability**: `validation_prediction` uses a composite key `(round_id, product_id, forecast_week_start)`. Since the same calendar week is predicted multiple times across successive rolling windows (at different `horizon_step` distances), including `round_id` prevents overwrites across folds while linking back to `experiment_id` to compare different model experiments side-by-side.
- **Idempotent Pipeline Runs (No Duplicates)**: `validation_round` has a unique constraint on `(experiment_id, fold_index)` in addition to the surrogate `round_id`. This makes re-runs idempotent: a restarted pipeline finds the existing fold instead of creating a duplicate.
- **Denormalized Actuals for Direct Validation**: `validation_prediction` stores `actual_units`, `actual_revenue`, and `actual_profit` alongside predictions. In rolling-origin backtests, ground-truth actuals are already known; denormalizing them allows computing metrics across products and forecast horizons (`horizon_step`) directly, avoiding expensive joins back to raw sales tables.
- **Flexible Model Metadata**: `hyperparameters` and `validation_config` in `experiment_config`, and `summary_metrics` (across units, revenue, and profit) in `validation_round`, use `JSONB` (or `JSON` in BigQuery) to support diverse model families and validation setups without schema migrations.
- **Zero vs. Missing Sales**: in `weekly_sale`, a week without sales is stored as `0` rather than as a missing row. Otherwise "no sales" and "no data" cannot be distinguished, and both training and error metrics become biased.

## 2. Answers to Specific Design Questions

### Q1 & Q2: Storing Multiple Validation Rounds & Experiments

To isolate experiments and time-series splits without overwrites, we implement a normalized 3-tier hierarchy: `EXPERIMENT_CONFIG` -> `VALIDATION_ROUND` -> `VALIDATION_PREDICTION`.

1. **Model Experiments (`EXPERIMENT_CONFIG`)**: Captures the logical experiment definition. It stores the algorithm name, code version, and flexible `JSONB`/`JSON` payloads for hyperparameters and for the validation strategy (`validation_config`), avoiding schema migrations when testing diverse algorithms (e.g., LightGBM vs. ARIMA) or different window setups. Running the same algorithm with an expanding window and with a sliding window therefore produces two distinct `experiment_id`.
2. **Rolling Validation Rounds (`VALIDATION_ROUND`)**: Represents each execution of a rolling window split (fold). It records the fold position (`fold_index`), the exact temporal boundaries (`train_start_week`, `train_end_week`, `test_start_week`, `test_end_week`), the leakage cutoff (`forecast_origin`), the execution `status`, a link to the `experiment_id`, and aggregated round performance metrics in a flexible JSON structure.
3. **Atomic Forecasts (`VALIDATION_PREDICTION`)**: Stores granular weekly predictions for each product per validation round. The composite primary key `(round_id, product_id, forecast_week_start)` allows the same calendar week to be predicted multiple times across successive rolling windows. Crucially, alongside `predicted_units`, it stores the `horizon_step`, the exact `gridded_unit_price`, `ffilled_unit_cost`, an `is_cost_imputed` flag, and the ground-truth actuals (`actual_units`, `actual_revenue`, `actual_profit`) to enable instant error computation without runtime joins.


### Q3: Designing a Parameterized Validation Pipeline

A robust pipeline uses a declarative configuration layer (e.g., Pydantic models or YAML configuration files) to automate the rolling origin validation loop without manual code modifications. The validated configuration is persisted as-is in `experiment_config.validation_config`, so every stored result can be traced back to the exact parameters that produced it.

- **Input Parameters**:
  - `model_type` & `hyperparameters`
  - `window_type` (`"expanding"` vs. `"sliding"`)
  - `initial_train_window_weeks` (e.g., 104 weeks)
  - `step_size_weeks` (e.g., rolling forward by 1 week per round)
  - `horizon_weeks` (e.g., 4 weeks for the test horizon)
- **Expanding vs. Sliding Window Strategy**:
  - **Expanding Window**: `train_start_week` remains fixed at the beginning of the history. The training set grows larger with every round, maximizing historical data utilization but risking *concept drift* if old patterns no longer apply.
  - **Sliding Window**: `train_start_week` shifts forward alongside the end date, keeping the training window duration fixed (e.g., exactly 2 years). This keeps compute costs constant per round and forces the model to adapt quickly to recent market dynamics while retaining full seasonal cycles (as long as the window is at least 52 weeks).
- **Execution Flow**:
  1. **Window Generation**: The orchestrator (e.g., Airflow, Dagster, or Prefect) calculates the sequence of training and testing date ranges for all folds based on the configuration rules. Only folds with actuals available for the full horizon are generated.
  2. **Idempotent Control Plane Registration**: The experiment is registered in `EXPERIMENT_CONFIG`, and folds are upserted into `VALIDATION_ROUND` on the natural key `(experiment_id, fold_index)` with `status = 'pending'`. If a run fails mid-way, restarting it does not duplicate rounds and only re-executes folds that are not `'done'`.
  3. **In-Database Feature Preparation (SQL Pushdown)**: Parameterized SQL queries (or dbt models) extract ground truth data using `BETWEEN train_start_week AND train_end_week`, while executing price gridding and cost forward-filling directly in the data warehouse, always filtered by the round's `forecast_origin`.
  4. **Parallel Training & Inference**: Folds are independent of each other, so they can be fanned out to stateless training workers in parallel. Each worker fits the model for its fold, predicts `units_sold` (using gridded price as a feature), applies gridded prices and forward-filled costs, and computes financial metrics.
  5. **Idempotent Persistence**: The pipeline writes granular predictions back to `VALIDATION_PREDICTION` linked to the specific `round_id`, using `MERGE` on the primary key (or delete-then-insert for that `round_id`), and marks the round as `'done'`.

### Q4: Gridding Event-Log Features (Unit Price) into Weekly Windows

The `unit_price_event` table is an event log: price changes occur at irregular timestamps (e.g., Thursday at 14:00). In contrast, sales targets are aggregated by **calendar week** (Monday to Sunday). "Gridding" simply means converting irregular price events into a single, representative price for each calendar week.

The gridded price is needed in both parts of each fold: in the training weeks (historic prices, as a model feature) and in the test weeks (planned future prices, as a model feature and as input to revenue/profit).

#### 1. How to Summarize the Weekly Price (Two Approaches)
If the price changes mid-week:
- **Approach 1: Boundary Snapshot (Start or End of Week)**
  - Take the price active at the beginning (Monday) or end (Sunday) of the week.
  - *Pros*: Very simple to compute.
  - *Cons*: Inaccurate if prices change frequently. For example, if an item is discounted for 6 days and the price goes back up on Sunday, taking Sunday's price completely misses the discount.
- **Approach 2: Time-Weighted Average Price (TWAP)**
  - Weight each price by the number of days it was active during that week.
  - *Example*: A product costs €10 for 3 days, then changes to €12 for the remaining 4 days:
    $$\text{Weekly Price} = \frac{(€10 \times 3 \text{ days}) + (€12 \times 4 \text{ days})}{7 \text{ days}} = \frac{30 + 48}{7} = €11.14$$
  - *Pros*: Reflects the real economic price experienced by customers during the week, leading to accurate revenue and profit calculations.

#### 2. Technical Implementation (SQL Pushdown)
Computing gridded prices directly in SQL ensures train/serve parity and offloads heavy joins from Python to the database:
1. **Filter by Cutoff**: Select events with `recorded_at < forecast_origin` to prevent data leakage.
2. **Build Validity Intervals**: Use `LEAD(effective_from)` over chronological price changes to define each price's active window `[valid_from, valid_to)`.
3. **Join & Weight**: Join active intervals with each calendar week and calculate the time-weighted average price (TWAP) for that week.

### Q5: Forward-Filling Unknown Future Features (Unit Cost)

In time-series forecasting, historical unit costs are recorded per calendar week, but true future costs are unknown during the forecast horizon ($t+1 \dots t+H$). Following the task specification: *"the cost in the future is that of the last observation"*.

#### 1. Preventing Data Leakage (Strict Cutoff)
When evaluating past validation rounds (e.g., training up to June 2024 to predict July 2024), real data for 2025 might already exist in the database.
- A naive `ffill()` over the entire table would pull 2025 costs into 2024 test weeks, introducing **lookahead bias (data leakage)** and corrupting validation metrics.
- The cutoff must be strictly anchored to the fold: we only search for historical costs where `week_start_date <= train_end_week` (i.e., weeks that ended before `forecast_origin`).

#### 2. Technical Implementation: SQL Pushdown
Executing forward-fill directly in SQL keeps the logic in one place and ensures the training container only ingests clean tabular data.

**Step-by-Step Logic**:
1. **Fill Historic Gaps**: Within the training range, weeks with a missing cost take the last available cost before them, so the history is complete.
2. **Latest Known Cost Snapshot**: For each product, extract the most recent cost recorded at or before `train_end_week`.
3. **Propagate Across Future Weeks**: Join this single snapshot value to all future weeks in the test horizon (`test_start_week` to `test_end_week`), giving a forward fill without data leakage.

#### 3. Handling Edge Cases: New Products (Cold-Start)
If a newly launched product has no historical cost recorded prior to `train_end_week`:
- **Strict Filtering**: Excluding the product prevents ungrounded predictions, but reduces forecast coverage.
- **Category-Level Fallback**: Impute the product's cost using the average cost of its category (`category_avg_cost`), computed only on costs available before `forecast_origin` to avoid leakage, and set the `is_cost_imputed` flag in `validation_prediction`. This allows end-to-end profit estimation while keeping data lineage transparent.

---

## 3. Further Considerations (Discussion Points)

1. **Separating validation config from the model**: storing `validation_config` as JSON in `EXPERIMENT_CONFIG` is simple and enough at the start. If the same model is often re-run with many different validation setups, a dedicated `VALIDATION_RUN` table between `EXPERIMENT_CONFIG` and `VALIDATION_ROUND` becomes cleaner.
2. **Compute budget**: with `step_size_weeks = 1`, the number of folds grows quickly. A larger step can be used for quick model screening and a step of 1 only for the final candidates.
3. **Taking into account retailers/location**: since the service is offered to several retailers, a `retailer_id` (and possibly store or channel) would be part of every key and a natural partitioning/clustering column.
4. **Stockouts (censored demand)**: when inventory runs out, observed sales drop to zero regardless of actual customer demand. Training on unadjusted sales causes under-forecasting feedback loops, while validating against stockout periods unfairly penalizes accurate models. Tracking inventory via an `is_stockout` flag allows the pipeline to exclude or downweight these weeks during training and evaluation, or impute unconstrained demand.
5. **Demand cold-start**: newly launched items lack historical sales, breaking seasonal lags and autoregressive features. These products require fallback strategies, such as inheriting early launch profiles from analogous items in the same category or brand, or using global models trained on product metadata attributes (Q5.3).