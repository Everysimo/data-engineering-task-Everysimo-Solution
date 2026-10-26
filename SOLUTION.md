# Solution

[![Contract Tests](https://github.com/Everysimo/data-engineering-task-Everysimo-Solution/actions/workflows/ci.yml/badge.svg)](https://github.com/Everysimo/data-engineering-task-Everysimo-Solution/actions/workflows/ci.yml)

HTTP service (FastAPI) that converts a flat CSV hierarchy into a nested JSON tree.

- Endpoint: `POST /` (raw CSV body, `Content-Type: text/csv`) → `200` with JSON tree, or `400` with an error detail.
- Core logic: [`service.py`](src/converter/core/service.py). Data model: [`models.py`](src/converter/core/models.py). HTTP layer: [`routes/converter.py`](src/converter/api/routes/converter.py).

## Design

## Project Structure

```
src/
  converter/
    api/
      main.py       # FastAPI application and route registration
      routes/       # Endpoint route handlers (/ and /health)
    core/
      service.py    # CSV validation and tree conversion logic
      models.py     # Tree node data models
scripts/
  run_io_test.py    # Automated Go contract test runner & pre-push verification
io_test.go          # Go integration tests (HTTP contract tests)
Dockerfile          # Container image definition
docker-compose.yml  # Docker Compose orchestration
.github/
  workflows/ci.yml  # GitHub Actions CI for io_test.go
```

### Running the Application

#### Option 1: Docker (Zero-Setup, Recommended)

```bash
docker compose up --build
```
*Or using the Docker CLI directly:*
```bash
docker build -t converter-api .
docker run -p 8080:8080 converter-api
```

#### Option 2: Local Python Environment

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate       # Linux / macOS
.\.venv\Scripts\Activate.ps1    # Windows (PowerShell)

# 2. Install project & dependencies in editable mode
pip install -e .

# 3. Start the server (port 8080)
python -m converter.api
# Or explicitly with uvicorn:
uvicorn converter.api.main:app --app-dir src --host 0.0.0.0 --port 8080 --reload
```

## Interactive API Documentation

| URL | Description |
|-----|-------------|
| http://localhost:8080/ | Redirects directly to `/docs` (Swagger UI) |
| http://localhost:8080/docs | **Swagger UI** — interactive browser testing |
| http://localhost:8080/redoc | **ReDoc** — structured API reference |
| http://localhost:8080/health | Health check probe |

---

## Contract Testing (`io_test.go`)

The HTTP contract tests defined in [`io_test.go`](io_test.go) validate the end-to-end integration against the running service:

- **Automated Verification (Pre-Push):** Executed automatically before every `git push`. To enable local hooks in any new clone:
  ```bash
  git config core.hooksPath .githooks
  ```
- **Continuous Integration (CI):** Run on GitHub Actions on every push/PR via [`.github/workflows/ci.yml`](.github/workflows/ci.yml) (100% cloud-based, zero local setup required).
- **Manual Execution (with Go):**
  ```bash
  python scripts/run_io_test.py
  # Or directly:
  go test -v .
  ```
- **Zero-Go Execution (via Docker Compose):** If Go is not installed locally:
  ```bash
  docker compose run --rm test
  ```
  *(Runs `io_test.go` inside the official `golang:alpine` container connected directly to the FastAPI container's network)*
- **Execution Log:** Latest test run and pass/fail summary are stored in [`test_results.log`](test_results.log).

---

### Data model

`Node` is a dataclass with:

- `children: dict[str, Node]` – child nodes keyed by the CSV value.
- `is_item: bool` – marks a leaf item.
- `to_dict()` – recursively serializes the tree. The structure mirrors the expected JSON, so no extra mapping is needed.

### Processing pipeline

1. **Header validation** (`validate_header`), before any row is read:
   - `item_id` and `level_1` are required; `level_2` is required if `level_3` is present.
   - Unknown, empty or duplicate columns are rejected.
   - An empty body is rejected (no header) with `400`.
   - A valid header with no rows is accepted and returns `{"children": {}}`.
2. **Row validation**, one row at a time:
   - Column count must match the header exactly (no more, no less).
   - `item_id` and `level_1` must be non-empty.
   - If level *n* is empty, level *n+1* must be empty (`extract_valid_levels`).
3. **Tree construction**: starting from the root, one node is created per non-empty level (reused if it already exists); the item is attached as a leaf of the last level specified in the row.
4. **Response**: after the last row is processed, the root is serialized with `to_dict()` and returned.

Any violation raises `InvalidHierarchyError`, mapped to `400 Bad Request`. The endpoint is a plain `def`, so FastAPI runs the CPU-bound parsing in its threadpool and the event loop (e.g. `/health`) is not blocked.

## Constraints and trade-offs

### Constraints

- **Lazy row validation.** A malformed row is detected only when it is reached. An error in the last row is reported only after all previous rows are processed (O(n) before failing). A pre-validation pass would require reading the input twice.
- **Fail-fast, single error.** Only the first error is reported, not the full list.
- **In-memory processing.** The whole body and the whole tree are held in memory; there is no streaming and no payload size limit.
- **Fixed depth.** The schema defines exactly `level_1`..`level_3`; a `level_4` column is rejected with `400` rather than extending the tree.

### Trade-offs

- **Duplicate values across levels are allowed.** `1,10,200,x` and `1,1,239,y` produce the key `1` under different parents. Keys are unique only among siblings.
- **Duplicate `item_id` across categories is allowed.** The spec does not require `item_id` to be globally unique, and enforcing it would need a global set of seen ids (O(n) extra memory) and could reject inputs the spec considers valid. If `item_id` is meant to be a unique identifier, i should add a global uniqueness check.
- **Identical rows are idempotent.** A repeated row (same path and `item_id`) is merged without error, since no data is lost.
- **Key collisions are rejected.** The JSON `children` map has a single namespace, so a key cannot be both an item and a category. If an `item_id` equals a sibling category name (e.g. `a,,b` and `a,b,y`), the request fails with `400`, regardless of row order. The trade-off is that the whole request is rejected instead of silently dropping data.
- **Number of elements in row must be as the header**: If the number of columns in a row does not match the number of columns in the header, the request will fail with `400 Bad Request`.
- **At least one level is required.** An item cannot be attached directly to the root (`level_1` is mandatory).
- **Header-only CSV is accepted** and returns an empty tree rather than an error.
- **Empty lines are skipped** by `csv.DictReader` (and trailing whitespace-only lines are trimmed), so row numbers in error messages refer to data records, not physical file lines. A whitespace-only line *between* records is not empty for the CSV parser and is rejected with `400` (too few columns).
- **Whitespace is trimmed** from headers and values; whitespace-only values count as empty.
- **Matching is case-sensitive** for headers and values (`Cat` ≠ `cat`).
- **Column order is free** in the header, since rows are read by name.
- **Key order in the output** follows the first appearance in the CSV, not alphabetical order.
