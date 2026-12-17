"""Compatibility entry point; use python -m tests.test_benchmark for new development."""
from runpy import run_module
if __name__ == "__main__":
    run_module("tests.test_benchmark",run_name="__main__")
