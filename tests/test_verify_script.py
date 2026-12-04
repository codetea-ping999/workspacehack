import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "verify_real_machine", Path(__file__).resolve().parent.parent / "scripts" / "verify_real_machine.py")
verify = importlib.util.module_from_spec(_spec)
sys.modules["verify_real_machine"] = verify
_spec.loader.exec_module(verify)


def test_leak_detector_is_case_insensitive_and_exact_about_what_it_reports():
    out = "| [Me/Secret-Repo](https://github.com/me/secret-repo) | 1 |\n| me/public | 2 |"
    assert verify.leaked_names(out, ["me/secret-repo", "me/other-private"]) == ["me/secret-repo"]
    assert verify.leaked_names("| _2 private repos (anonymized)_ | 3 |", ["me/secret-repo"]) == []


def test_report_counts_and_escapes():
    rs = [verify.Result("a|b", "PASS"), verify.Result("c", "FAIL", "x\ny"), verify.Result("d", "HUMAN", "ask")]
    text = verify.format_report(rs, "# h")
    assert "a\\|b" in text and "PASS=1 FAIL=1 SKIP=0 HUMAN=1" in text and "x y" in text


def test_main_requires_owner_or_repos(capsys):
    import pytest
    with pytest.raises(SystemExit) as e:
        verify.main([])
    assert e.value.code == 2
