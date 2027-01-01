import pytest

from app.code.eval import DynamicEvaluator


@pytest.mark.parametrize(
    ("stdout", "stderr", "expected"),
    [
        (
            "FAILED test_demo.py::test_count[42 passed] - AssertionError\n"
            "1 failed in 0.03s",
            "",
            (0, 1, 0),
        ),
        (
            "=== 1 failed, 5 passed, 2 skipped, 3 xfailed, 1 xpassed, "
            "1 warning, 2 errors in 3.21s ===",
            "",
            (5, 1, 2),
        ),
        ("10 passed in 0.30s\n2 passed in 0.04s", "debug: 8 skipped", (2, 0, 0)),
        ("\x1b[32m3 passed\x1b[0m\x1b[32m in 0.02s\x1b[0m", "", (3, 0, 0)),
        ("", "1 skipped in 65.20s (0:01:05)", (0, 0, 1)),
        ("log: 3 passed, 1 failed\n", "aborted", (0, 0, 0)),
    ],
)
def test_parse_pytest_output(stdout, stderr, expected):
    passed, failed, skipped = expected
    assert DynamicEvaluator()._parse_pytest_output(stdout, stderr) == {
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
    }
