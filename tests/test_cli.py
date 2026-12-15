import json
import sys
from pathlib import Path

from mcppreflight.cli import main

HERE = Path(__file__).parent
FIX = HERE / "fixtures"


def test_exit_codes(capsys):
    assert main([str(FIX / "good.json")]) == 0
    assert main([str(FIX / "bad.json")]) == 1
    assert main([str(FIX / "bad.json"), "--fail-on", "never"]) == 0
    assert main(["/does/not/exist.json"]) == 2
    assert main([]) == 2


def test_json_output(capsys):
    main([str(FIX / "bad.json"), "--format", "json"])
    data = json.loads(capsys.readouterr().out)
    assert data["tools"] == 4 and data["summary"]["error"] > 0
    assert all({"rule", "severity", "tool", "message"} <= set(f) for f in data["findings"])


def test_sarif_and_github_output(capsys):
    main([str(FIX / "bad.json"), "--format", "sarif"])
    sarif = json.loads(capsys.readouterr().out)
    assert sarif["version"] == "2.1.0" and sarif["runs"][0]["results"]
    main([str(FIX / "bad.json"), "--format", "github"])
    out = capsys.readouterr().out
    assert "::error file=" in out


def test_text_hides_info_by_default(capsys):
    main([str(FIX / "good.json")])
    assert "0 error(s)" in capsys.readouterr().out


def test_stdio_server_with_pagination_and_noise(capsys):
    code = main(["--format", "json", "--", sys.executable, str(HERE / "fake_server.py")])
    data = json.loads(capsys.readouterr().out)
    assert code == 1  # bad.name breaks OpenAI/Anthropic
    assert data["tools"] == 2
    assert data["source"].startswith("fake")
    rules = {f["rule"] for f in data["findings"]}
    assert {"core/stdout-noise", "openai/name-pattern"} <= rules


def test_stdio_bad_command(capsys):
    assert main(["--", "definitely-not-a-real-binary-xyz"]) == 2
    assert main(["--timeout", "5", "--", sys.executable, "-c", "pass"]) == 2


def test_json_reports_token_estimate(capsys):
    main([str(FIX / "good.json"), "--format", "json"])
    assert json.loads(capsys.readouterr().out)["estimated_tokens"] > 0
