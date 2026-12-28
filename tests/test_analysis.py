"""Tests for the Docker sandbox.

The first group fakes `docker`, so it runs anywhere. The second group runs
real containers and is skipped until Docker is running and the image is built:
    docker build -t data-agent-sandbox sandbox/
"""

import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from data_agent import analysis, workspace

# ---- Without Docker: check the command and how results are handled ----------


def test_docker_command_locks_the_container_down(tmp_path):
    cmd = " ".join(analysis.docker_command("sandbox-x", tmp_path))
    for flag in [
        "--rm",
        "--network none",
        f"-v {tmp_path}:/workspace:rw",
        f"-v {tmp_path / 'uploads'}:/workspace/uploads:ro",
        "--read-only",
        "--cap-drop ALL",
        "--memory 1g --memory-swap 1g",
        "--pids-limit 128",
        "--pull never",
        f"-v {analysis.GEO_DIR}:/geo:ro",
        f"-v {analysis.SKILLS_DIR}:/skills:ro",
    ]:
        assert flag in cmd
    # The only environment variables passed in are these three: no secrets.
    cmd_list = analysis.docker_command("sandbox-x", tmp_path)
    env = [cmd_list[i + 1] for i, arg in enumerate(cmd_list) if arg == "-e"]
    assert env == ["HOME=/tmp", "MPLBACKEND=Agg", "MPLCONFIGDIR=/tmp"]


def test_missing_docker_gives_a_clear_error(monkeypatch, work):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="Install and start OrbStack"):
        analysis.run_python("print(1)", work)


def fake_docker(monkeypatch, behaviour):
    """Pretend docker exists; `behaviour(cmd, **kwargs)` plays the subprocess."""
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return behaviour(cmd, **kwargs)

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/local/bin/docker")
    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_new_outputs_are_reported(monkeypatch, work):
    def behaviour(cmd, **kwargs):
        (work / "outputs" / "chart.png").write_bytes(b"png")
        return subprocess.CompletedProcess(cmd, 0, stdout="done\n", stderr="")

    fake_docker(monkeypatch, behaviour)
    output = analysis.run_python("...", work)
    assert output.startswith("done")
    assert "Artifacts saved:" in output and "chart.png" in output


def test_timeout_kills_the_container(monkeypatch, work):
    def behaviour(cmd, **kwargs):
        if cmd[1] == "run":
            raise subprocess.TimeoutExpired(cmd, 60)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    calls = fake_docker(monkeypatch, behaviour)
    with pytest.raises(RuntimeError, match="longer than 60 seconds"):
        analysis.run_python("while True: pass", work)
    name = calls[0][calls[0].index("--name") + 1]
    assert calls[1] == ["docker", "kill", name]


@pytest.mark.parametrize(
    "returncode, stderr, message",
    [
        (125, "Cannot connect to the Docker daemon at unix://...", "Start OrbStack"),
        (125, "Error: No such image: data-agent-sandbox", "docker build"),
        (137, "", "ran out of memory"),
        (1, "Traceback ...\nKeyError: 'X'", "KeyError"),
    ],
)
def test_failures_are_explained(monkeypatch, returncode, stderr, message, work):
    fake_docker(
        monkeypatch, lambda cmd, **k: subprocess.CompletedProcess(cmd, returncode, "", stderr)
    )
    with pytest.raises(RuntimeError, match=message):
        analysis.run_python("...", work)


# ---- With Docker: real containers -------------------------------------------


def sandbox_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    check = subprocess.run(["docker", "image", "inspect", analysis.IMAGE], capture_output=True)
    return check.returncode == 0


docker = pytest.mark.skipif(not sandbox_ready(), reason="Docker or the sandbox image is missing")


@docker
def test_datasets_and_intermediate_results_persist(work):
    pd.DataFrame({"k": [1, 2], "a": [10, 20]}).to_parquet(workspace.dataset_path(work, "left"))
    pd.DataFrame({"k": [1, 2], "b": [5, 6]}).to_parquet(workspace.dataset_path(work, "right"))

    analysis.run_python(
        "import pandas as pd\n"
        "df = pd.read_parquet('data/left.parquet').merge(pd.read_parquet('data/right.parquet'))\n"
        "df.to_parquet('data/joined.parquet')",
        work,
    )
    # A second, separate container sees the first one's result.
    output = analysis.run_python(
        "import pandas as pd\n"
        "print(pd.read_parquet('data/joined.parquet')[['a', 'b']].sum().sum())",
        work,
    )
    assert output.strip() == "41"


@docker
def test_chart_lands_in_outputs(work):
    output = analysis.run_python(
        "import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])\nplt.savefig('outputs/line.png')",
        work,
    )
    assert (work / "outputs" / "line.png").read_bytes().startswith(b"\x89PNG")
    assert "line.png" in output


@docker
def test_no_network(work):
    with pytest.raises(RuntimeError, match="URLError|gaierror|Network is unreachable"):
        analysis.run_python(
            "import urllib.request\nurllib.request.urlopen('https://example.com')", work
        )


@docker
def test_host_files_are_invisible(work):
    output = analysis.run_python(
        "import os\nprint(os.path.exists('/Users'), sorted(os.listdir('/workspace')))",
        work,
    )
    assert output.strip() == "False ['data', 'outputs', 'uploads']"


@docker
def test_container_filesystem_is_read_only(work):
    with pytest.raises(RuntimeError, match="Read-only file system"):
        analysis.run_python("open('/etc/evil', 'w')", work)


@docker
def test_timeout_leaves_no_container_running(monkeypatch, work):
    monkeypatch.setattr(analysis, "TIMEOUT_SECONDS", 5)
    with pytest.raises(RuntimeError, match="longer than 5 seconds"):
        analysis.run_python("while True: pass", work)
    running = subprocess.run(
        ["docker", "ps", "-q", "--filter", "name=sandbox-"], capture_output=True, text=True
    )
    assert running.stdout.strip() == ""


@docker
def test_memory_limit(work):
    with pytest.raises(RuntimeError, match="ran out of memory"):
        analysis.run_python("x = bytearray(2_000_000_000)\nx[::4096] = b'1' * len(x[::4096])", work)


@docker
def test_process_limit(work):
    with pytest.raises(RuntimeError, match="Resource temporarily unavailable|BlockingIOError"):
        analysis.run_python(
            "import subprocess\nprocs = [subprocess.Popen(['sleep', '30']) for _ in range(500)]",
            work,
        )


@docker
def test_uploads_are_read_only_but_readable(work):
    (work / "uploads" / "sales.csv").write_text("region,amount\nwest,5\n")
    output = analysis.run_python(
        "import pandas as pd\nprint(pd.read_csv('uploads/sales.csv').amount.sum())", work
    )
    assert output.strip() == "5"
    with pytest.raises(RuntimeError, match="Read-only file system"):
        analysis.run_python("open('uploads/sales.csv', 'w')", work)


@docker
def test_sandbox_can_read_excel(work):
    code = (
        "import pandas as pd\n"
        "pd.DataFrame({'amount': [2, 3]}).to_excel('data/book.xlsx', index=False)\n"
        "print(pd.read_excel('data/book.xlsx').amount.sum())"
    )
    assert analysis.run_python(code, work).strip() == "5"


# ---- Interactive charts (sandbox/chartkit.py) --------------------------------

STATE_MAP = """
import json, altair as alt, pandas as pd
from chartkit import save_chart
df = pd.DataFrame({"geo_id": ["geoId/06", "geoId/48"], "value": [1.0, 2.0]})
states = alt.topo_feature("geo/us-states.json", "states")
chart = alt.Chart(states).mark_geoshape().encode(color="value:Q").transform_lookup(
    lookup="id", from_=alt.LookupData(df, "geo_id", ["value"])
).project("albersUsa")
save_chart(chart, "state_map")
"""


@docker
def test_save_chart_writes_spec_and_picture(work):
    output = analysis.run_python(
        "import altair as alt, pandas as pd\n"
        "from chartkit import save_chart\n"
        "df = pd.DataFrame({'year': ['2024', '2025'], 'n': [3, 5]})\n"
        "save_chart(alt.Chart(df).mark_bar().encode(x='year', y='n'), 'bars')",
        work,
    )
    assert "outputs/bars.vl.json" in output and "outputs/bars.png" in output
    spec = json.loads((work / "outputs" / "bars.vl.json").read_text())
    assert "vega-lite" in spec["$schema"]
    assert (work / "outputs" / "bars.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


@docker
def test_save_chart_applies_the_shared_theme(work):
    analysis.run_python(
        "import altair as alt, pandas as pd\n"
        "from chartkit import save_chart\n"
        "df = pd.DataFrame({'year': ['2024', '2025'], 'n': [3, 5]})\n"
        "chart = alt.Chart(df).mark_bar().encode(x='year', y='n')\n"
        "save_chart(chart.configure_axis(labelFontSize=15), 'bars')",
        work,
    )
    config = json.loads((work / "outputs" / "bars.vl.json").read_text())["config"]
    theme = json.loads((Path(__file__).parents[1] / "sandbox" / "chart_theme.json").read_text())
    assert config["range"]["category"] == theme["range"]["category"]
    assert config["bar"]["cornerRadiusEnd"] == 4
    assert config["axis"]["labelFontSize"] == 15  # the chart's own setting wins
    assert config["axis"]["gridColor"] == theme["axis"]["gridColor"]  # the rest is kept


@docker
def test_save_chart_draws_maps_offline(work):
    analysis.run_python(STATE_MAP, work)
    spec = (work / "outputs" / "state_map.vl.json").read_text()
    # The spec keeps the short URL (the browser loads /geo/...); the picture had it inlined.
    assert '"url":"geo/us-states.json"' in spec
    assert (work / "outputs" / "state_map.png").stat().st_size > 10_000


@docker
@pytest.mark.parametrize(
    "code, message",
    [
        (
            "save_chart({'$schema': SCHEMA, 'data': {'url': 'https://evil.example/x.json'}, "
            "'mark': 'point'}, 'x')",
            "Only the map shapes",
        ),
        (
            "save_chart({'$schema': SCHEMA, 'data': {'values': [{'a': 'x' * 100}] * 60000}, "
            "'mark': 'point'}, 'x')",
            "limit is 5 MB",
        ),
        ("save_chart({'mark': 'point'}, 'x')", "vega-lite"),
        ("save_chart({'$schema': SCHEMA}, '../x')", "Bad chart name"),
    ],
)
def test_save_chart_refusals(work, code, message):
    with pytest.raises(RuntimeError, match=message):
        prelude = "from chartkit import save_chart\nSCHEMA = 'https://vega.github.io/schema/vega-lite/v6.json'\n"
        analysis.run_python(prelude + code, work)
    assert not list((work / "outputs").glob("x*"))
