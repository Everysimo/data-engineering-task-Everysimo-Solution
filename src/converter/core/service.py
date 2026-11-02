import csv
import io
from collections.abc import AsyncIterable, AsyncIterator, Iterable, Sequence
from typing import Any, Final, NamedTuple

from converter.core.models import ITEM_NODE

ITEM_ID_COLUMN: Final[str] = "item_id"
LEVEL_COLUMNS: Final[tuple[str, ...]] = ("level_1", "level_2", "level_3")
REQUIRED_LEVEL_COLUMN: Final[str] = LEVEL_COLUMNS[0]
ALLOWED_COLUMNS: Final[frozenset[str]] = frozenset((ITEM_ID_COLUMN, *LEVEL_COLUMNS))

STREAM_BLOCK_SIZE: Final[int] = 128 * 1024  # 128 KB


class InvalidHierarchyError(Exception):
    """Raised when the CSV input violates hierarchical structure rules."""


class HeaderLayout(NamedTuple):
    """Column indices and width resolved from a validated CSV header."""

    item_idx: int
    level_indices: tuple[int, ...]
    expected_cols: int


def extract_valid_levels(levels: Iterable[str]) -> list[str]:
    """Validate row levels and return only active (non-empty) levels.

    Raises:
        InvalidHierarchyError: If an empty level is followed by a non-empty level.
    """
    seen_empty = False
    valid_levels: list[str] = []

    for level in levels:
        clean_level = level.strip()

        if clean_level:
            if seen_empty:
                raise InvalidHierarchyError("Non-empty level found after an empty level.")
            valid_levels.append(clean_level)
        else:
            seen_empty = True

    return valid_levels


def _normalize_header_columns(fieldnames: Sequence[str] | None) -> list[str]:
    """Strip and validate non-empty CSV header column names."""
    if not fieldnames:
        raise InvalidHierarchyError("CSV header is missing or empty.")

    columns = [column.strip() for column in fieldnames]

    if not all(columns):
        raise InvalidHierarchyError("CSV header is invalid or contains empty column names.")

    if len(columns) != len(set(columns)):
        raise InvalidHierarchyError("CSV header contains duplicate columns.")

    return columns


def _validate_normalized_columns(columns: Sequence[str]) -> list[str]:
    """Validate normalized column names against hierarchy schema rules."""
    cols_set = set(columns)

    if ITEM_ID_COLUMN not in cols_set:
        raise InvalidHierarchyError(f"Missing required column: '{ITEM_ID_COLUMN}'.")

    if REQUIRED_LEVEL_COLUMN not in cols_set:
        raise InvalidHierarchyError(f"Missing required column: '{REQUIRED_LEVEL_COLUMN}'.")

    for prev_level, next_level in zip(LEVEL_COLUMNS, LEVEL_COLUMNS[1:]):
        if next_level in cols_set and prev_level not in cols_set:
            raise InvalidHierarchyError(
                f"Column '{prev_level}' is required when '{next_level}' is present."
            )

    extra_cols = cols_set - ALLOWED_COLUMNS
    if extra_cols:
        raise InvalidHierarchyError(f"Unexpected or excess columns: {sorted(extra_cols)}.")

    return [level for level in LEVEL_COLUMNS if level in cols_set]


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
    columns = _normalize_header_columns(fieldnames)
    return _validate_normalized_columns(columns)


def _resolve_header_layout(fieldnames: Sequence[str] | None) -> HeaderLayout:
    """Validate header once and return its resolved column layout."""
    columns = _normalize_header_columns(fieldnames)
    level_keys = _validate_normalized_columns(columns)
    return HeaderLayout(
        item_idx=columns.index(ITEM_ID_COLUMN),
        level_indices=tuple(columns.index(key) for key in level_keys),
        expected_cols=len(columns),
    )


def _parse_row(
    row: Sequence[str],
    layout: HeaderLayout,
) -> tuple[list[str], str]:
    """Validate one CSV row against the header layout and return its active levels and item_id."""
    got = len(row)
    if got != layout.expected_cols:
        direction = "many" if got > layout.expected_cols else "few"
        raise InvalidHierarchyError(
            f"too {direction} columns. Expected {layout.expected_cols}, got {got}."
        )

    item_id = row[layout.item_idx].strip()
    if not item_id:
        raise InvalidHierarchyError(f"missing required value for '{ITEM_ID_COLUMN}'.")

    if not row[layout.level_indices[0]].strip():
        raise InvalidHierarchyError(f"missing required value for '{REQUIRED_LEVEL_COLUMN}'.")

    return extract_valid_levels(row[i] for i in layout.level_indices), item_id


def _key_collision_message(key: str) -> str:
    return f"'{key}' is used both as an item_id and as a category."


def _insert_item(
    root_children: dict[str, Any], levels: Sequence[str], item_id: str
) -> None:
    """Attach `item_id` as a leaf under the path described by `levels` directly in the JSON dict tree.

    Missing categories are created as `{"children": {}}`, existing ones are reused.
    Re-inserting the same path and item is a no-op (idempotent).

    Raises:
        InvalidHierarchyError: If a key is used both as an item and as a category.
    """
    children = root_children
    for category in levels:
        child = children.get(category)
        if child is None:
            next_children: dict[str, Any] = {}
            children[category] = {"children": next_children}
            children = next_children
        elif child is ITEM_NODE:
            raise InvalidHierarchyError(_key_collision_message(category))
        else:
            children = child["children"]

    existing = children.get(item_id)
    if existing is None:
        children[item_id] = ITEM_NODE
    elif existing is not ITEM_NODE:
        raise InvalidHierarchyError(_key_collision_message(item_id))


def _decode_utf8(data: bytes | bytearray) -> str:
    """Decode UTF-8 bytes or raise InvalidHierarchyError on malformed encoding."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidHierarchyError("CSV payload is not valid UTF-8.") from exc


async def iter_stream_blocks(
    stream: AsyncIterable[bytes], min_block_size: int = STREAM_BLOCK_SIZE
) -> AsyncIterator[str]:
    """Yield complete multi-line text blocks from an asynchronous UTF-8 byte stream."""
    buffer = bytearray()

    async for chunk in stream:
        if not chunk:
            continue
        buffer.extend(chunk)
        if len(buffer) < min_block_size:
            continue
        last_nl = buffer.rfind(b"\n")
        if last_nl != -1:
            yield _decode_utf8(buffer[: last_nl + 1])
            del buffer[: last_nl + 1]

    if buffer:
        tail = _decode_utf8(buffer)
        if tail.strip():
            yield tail


def _is_whitespace_only_row(row: Sequence[str]) -> bool:
    """Return True if a parsed CSV row consists of a single whitespace-only cell."""
    return len(row) == 1 and not row[0].strip()


async def _iter_csv_rows(stream: AsyncIterable[bytes]) -> AsyncIterator[list[str]]:
    """Yield non-empty CSV records from an asynchronous byte stream."""
    async for block in iter_stream_blocks(stream):
        for row in csv.reader(io.StringIO(block)):
            if row:
                yield row


def _validate_and_insert_row(
    row: Sequence[str],
    row_number: int,
    layout: HeaderLayout,
    root_children: dict[str, Any],
) -> None:
    """Parse a single CSV row and insert its hierarchy path into `root_children`."""
    try:
        levels, item_id = _parse_row(row, layout)
        _insert_item(root_children, levels, item_id)
    except InvalidHierarchyError as exc:
        raise InvalidHierarchyError(f"Row {row_number}: {exc}") from exc


async def parse_csv_stream_to_json_tree(stream: AsyncIterable[bytes]) -> dict[str, Any]:
    """Consume an asynchronous CSV byte stream in 128 KB blocks and build a single global JSON tree.
    """
    rows = _iter_csv_rows(stream)

    raw_header: list[str] | None = None
    async for candidate in rows:
        if not _is_whitespace_only_row(candidate):
            raw_header = candidate
            break

    layout = _resolve_header_layout(raw_header)
    root_children: dict[str, Any] = {}
    pending_blank_row: tuple[list[str], int] | None = None
    row_number = 1

    async for row in rows:
        if _is_whitespace_only_row(row):
            if pending_blank_row is None:
                pending_blank_row = (row, row_number)
            row_number += 1
            continue

        if pending_blank_row is not None:
            blank_row, blank_num = pending_blank_row
            _validate_and_insert_row(blank_row, blank_num, layout, root_children)

        _validate_and_insert_row(row, row_number, layout, root_children)
        row_number += 1

    return {"children": root_children}

