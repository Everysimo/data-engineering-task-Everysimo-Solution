"""Benchmark test for POST / (Streaming 128 KB CSV Ingestion + Direct-Dict Tree Construction).

Measures RAM allocation (peak heap memory and RSS) and execution duration.
Can be executed as:
  1. pytest suite: pytest tests/test_benchmark.py -v -s
  2. Standalone script: python tests/test_benchmark.py [--rows N] [--file PATH] [--max-rows M]
"""

import argparse
import asyncio
import csv
import gc
import json
import os
import sys
import time
import tracemalloc
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import psutil

from converter.core.service import STREAM_BLOCK_SIZE, parse_csv_stream_to_json_tree

DEFAULT_BENCHMARK_ROWS = 100_000
_encode_json = json.JSONEncoder(separators=(",", ":")).encode


@dataclass
class BenchmarkResult:
    method: str
    rows: int
    file_size_mb: float
    duration_sec: float
    peak_memory_mb: float
    rss_memory_mb: float
    rows_per_sec: float


def generate_heavy_csv(path: Path, num_rows: int = DEFAULT_BENCHMARK_ROWS) -> Path:
    """Generate a realistic large CSV hierarchy file if not already present."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists() and path.stat().st_size > 0:
        return path

    print(f"Generating synthetic heavy CSV at {path} ({num_rows:,} rows)...")
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["level_1", "level_2", "level_3", "item_id"])
        for i in range(num_rows):
            dept = f"department_{i % 50:02d}"
            cat = f"category_{i % 500:03d}"
            sub = f"subcategory_{i % 5000:04d}" if i % 3 != 0 else ""
            item = f"item_{i:07d}"
            writer.writerow([dept, cat, sub, item])

    print(f"Generated {path} ({path.stat().st_size / (1024 * 1024):.2f} MB)")
    return path


async def _async_file_chunks(
    file_path: Path, chunk_size: int = STREAM_BLOCK_SIZE
) -> AsyncIterator[bytes]:
    """Yield file content as asynchronous byte chunks."""
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            yield chunk


def run_in_memory_benchmark(
    file_path: Path, rows: int, max_rows: int | None = None
) -> BenchmarkResult:
    """Measure the POST / global-tree approach (streaming 128 KB CSV input into a direct-dict tree)."""
    file_size_mb = file_path.stat().st_size / (1024 * 1024)
    proc = psutil.Process(os.getpid())

    gc.collect()
    rss_before = proc.memory_info().rss
    tracemalloc.start()
    t_start = time.perf_counter()

    total_bytes = 0
    if max_rows is not None:

        async def _bounded_chunk_stream() -> AsyncIterator[bytes]:
            nonlocal total_bytes
            with open(file_path, "rb") as f:
                buf = bytearray(f.readline())  # header
                for _ in range(max_rows):
                    line = f.readline()
                    if not line:
                        break
                    buf.extend(line)
                    if len(buf) >= STREAM_BLOCK_SIZE:
                        total_bytes += len(buf)
                        yield bytes(buf)
                        buf.clear()
                if buf:
                    total_bytes += len(buf)
                    yield bytes(buf)

        stream = _bounded_chunk_stream()
        actual_rows = max_rows
    else:
        stream = _async_file_chunks(file_path, STREAM_BLOCK_SIZE)
        actual_rows = rows

    tree = asyncio.run(parse_csv_stream_to_json_tree(stream))
    serialized = _encode_json(tree)

    t_end = time.perf_counter()
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss_after = proc.memory_info().rss

    if max_rows is not None:
        file_size_mb = total_bytes / (1024 * 1024)

    duration = t_end - t_start
    del tree
    del serialized
    gc.collect()

    return BenchmarkResult(
        method="POST / (Streaming Input + Direct-Dict Tree)",
        rows=actual_rows,
        file_size_mb=file_size_mb,
        duration_sec=duration,
        peak_memory_mb=peak_bytes / (1024 * 1024),
        rss_memory_mb=max(0.0, (rss_after - rss_before) / (1024 * 1024)),
        rows_per_sec=actual_rows / duration if duration > 0 else 0,
    )


def print_benchmark_report(res: BenchmarkResult) -> str:
    """Format and print a benchmark report."""
    lines = [
        "",
        "=" * 72,
        f"  BENCHMARK REPORT: {res.method} ({res.rows:,} rows)",
        "=" * 72,
        f"  Processed Payload Size      : {res.file_size_mb:.2f} MB",
        f"  Total Data Records          : {res.rows:,}",
        f"  Peak Heap RAM (Tracemalloc) : {res.peak_memory_mb:.2f} MB",
        f"  Process Delta RSS (OS)      : {res.rss_memory_mb:.2f} MB",
        f"  Execution Time              : {res.duration_sec:.3f} s",
        f"  Throughput                  : {res.rows_per_sec:,.0f} rows/s",
        "=" * 72,
    ]
    report = "\n".join(lines)
    print(report)
    return report


def test_benchmark_post_stream_to_json_tree():
    """Pytest benchmark verifying POST / performance and bounded memory on 50,000 rows."""
    test_file = Path("testdata/benchmark_sample.csv")
    num_rows = 50_000

    generate_heavy_csv(test_file, num_rows=num_rows)
    try:
        res = run_in_memory_benchmark(test_file, rows=num_rows)
        print_benchmark_report(res)

        assert res.duration_sec > 0
        assert res.peak_memory_mb < 20.0
    finally:
        if test_file.exists():
            test_file.unlink()


def main():
    parser = argparse.ArgumentParser(
        description="Benchmark POST / (Streaming 128 KB CSV Ingestion + Direct-Dict Tree)"
    )
    parser.add_argument("--file", type=str, default=None, help="Path to existing CSV file")
    parser.add_argument(
        "--rows", type=int, default=10_000_000, help="Number of rows to generate if no file"
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=None,
        help="Optional upper bound on rows to benchmark from existing file",
    )
    args = parser.parse_args()

    if args.file:
        target_file = Path(args.file)
        if not target_file.exists():
            print(f"Error: file not found: {target_file}")
            sys.exit(1)
        total_rows = args.max_rows or 100_000
    else:
        target_file = Path("testdata/benchmark_temp.csv")
        total_rows = args.rows
        generate_heavy_csv(target_file, num_rows=total_rows)

    print(f"Running benchmark on: {target_file} ({total_rows:,} rows)...")
    res = run_in_memory_benchmark(
        target_file, rows=total_rows, max_rows=args.max_rows
    )
    print_benchmark_report(res)

    if not args.file and target_file.exists():
        try:
            target_file.unlink()
        except PermissionError:
            pass


if __name__ == "__main__":
    main()
