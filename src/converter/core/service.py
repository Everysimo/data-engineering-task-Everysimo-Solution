import csv
import io
from collections.abc import Sequence
from typing import Any

from converter.core.models import Node

ITEM_ID_COLUMN = "item_id"
LEVEL_COLUMNS = ("level_1", "level_2", "level_3")
REQUIRED_LEVEL_COLUMN = LEVEL_COLUMNS[0]
ALLOWED_COLUMNS = frozenset((ITEM_ID_COLUMN, *LEVEL_COLUMNS))


class InvalidHierarchyError(Exception):
    """Raised when the CSV input violates hierarchical structure rules."""


def extract_valid_levels(levels: Sequence[str]) -> list[str]:
    """Validate row levels and return only active (non-empty) levels.

    Raises:
        InvalidHierarchyError: If an empty level is followed by a non-empty level.
    """
    seen_empty = False
    valid_levels = []

    for level in levels:
        clean_level = level.strip()

        if clean_level:
            if seen_empty:
                raise InvalidHierarchyError("Non-empty level found after an empty level.")
            valid_levels.append(clean_level)
        else:
            seen_empty = True

    return valid_levels


def validate_header(fieldnames: Sequence[str] | None) -> list[str]:
    """Validate CSV header columns according to payload rules.

    Validation rules:
        - At least 'level_1' must be present.
        - 'level_2' is required if 'level_3' is present; otherwise optional.
        - 'level_3' is optional.
        - Extra, empty or duplicate columns are not allowed.
        - 'item_id' must always be present.

    Args:
        fieldnames: Column names as read from the first CSV record.

    Returns:
        list[str]: Ordered hierarchy level keys (e.g. ['level_1', 'level_2']).

    Raises:
        InvalidHierarchyError: If headers do not match the expected schema.
    """
    if not fieldnames:
        raise InvalidHierarchyError("CSV header is missing or empty.")

    columns = [column.strip() for column in fieldnames]

    if not all(columns):
        raise InvalidHierarchyError("CSV header is invalid or contains empty column names.")

    if len(columns) != len(set(columns)):
        raise InvalidHierarchyError("CSV header contains duplicate columns.")

    cols_set = set(columns)

    if ITEM_ID_COLUMN not in cols_set:
        raise InvalidHierarchyError(f"Missing required column: '{ITEM_ID_COLUMN}'.")

    if REQUIRED_LEVEL_COLUMN not in cols_set:
        raise InvalidHierarchyError(f"Missing required column: '{REQUIRED_LEVEL_COLUMN}'.")

    if "level_3" in cols_set and "level_2" not in cols_set:
        raise InvalidHierarchyError("Column 'level_2' is required when 'level_3' is present.")

    extra_cols = cols_set - ALLOWED_COLUMNS
    if extra_cols:
        raise InvalidHierarchyError(f"Unexpected or excess columns: {sorted(extra_cols)}.")

    return [level for level in LEVEL_COLUMNS if level in cols_set]


def _parse_row(row: dict[Any, Any], level_keys: Sequence[str]) -> tuple[list[str], str]:
    """Validate one DictReader row and return its active levels and its item_id."""
    expected_columns_count = len(level_keys) + 1

    # When a row has more values than header columns, DictReader does not error
    # automatically; it groups all surplus values into a list under the None key.
    extra_values = row.get(None)
    if extra_values is not None:
        got = expected_columns_count + len(extra_values)
        raise InvalidHierarchyError(
            f"too many columns. Expected {expected_columns_count}, got {got}."
        )

    if any(value is None for value in row.values()):
        got = sum(value is not None for value in row.values())
        raise InvalidHierarchyError(
            f"too few columns. Expected {expected_columns_count}, got {got}."
        )

    item_id = row[ITEM_ID_COLUMN].strip()
    if not item_id:
        raise InvalidHierarchyError(f"missing required value for '{ITEM_ID_COLUMN}'.")

    raw_levels = [row[key] for key in level_keys]
    if not raw_levels[0].strip():
        raise InvalidHierarchyError(f"missing required value for '{REQUIRED_LEVEL_COLUMN}'.")

    return extract_valid_levels(raw_levels), item_id


def _key_collision_message(key: str) -> str:
    return f"'{key}' is used both as an item_id and as a category."


def _insert_item(root: Node, levels: Sequence[str], item_id: str) -> None:
    """Attach `item_id` as a leaf under the path described by `levels`.

    Missing categories are created, existing ones are reused. Re-inserting the same
    path and item is a no-op (idempotent).

    Raises:
        InvalidHierarchyError: If a key is used both as an item and as a category.
    """
    node = root
    for category in levels:
        child = node.children.get(category)
        if child is None:
            child = node.children[category] = Node()
        elif child.is_item:
            raise InvalidHierarchyError(_key_collision_message(category))
        node = child

    existing = node.children.get(item_id)
    if existing is None:
        node.children[item_id] = Node(is_item=True)
    elif not existing.is_item:
        raise InvalidHierarchyError(_key_collision_message(item_id))


def parse_csv_to_json_tree(csv_content: str) -> dict[str, Any]:
    """Convert a raw CSV string into a nested JSON hierarchy tree.

    Args:
        csv_content: Raw CSV formatted text.

    Returns:
        dict[str, Any]: Nested hierarchy dictionary matching JSON output specification.

    Raises:
        InvalidHierarchyError: If header schema or row level constraints are violated.
    """
    reader = csv.DictReader(io.StringIO(csv_content.strip()))

    header = reader.fieldnames
    level_keys = validate_header(header)

    # Row keys must match the trimmed names that were just validated.
    reader.fieldnames = [column.strip() for column in header or ()]

    root = Node()
    for row_number, row in enumerate(reader, start=1):
        try:
            levels, item_id = _parse_row(row, level_keys)
            _insert_item(root, levels, item_id)
        except InvalidHierarchyError as exc:
            raise InvalidHierarchyError(f"Row {row_number}: {exc}") from exc

    return root.to_dict()