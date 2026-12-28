"""Run Python code that Claude writes inside a locked-down Docker container.

Model-written code is untrusted, so it runs in a container that has:
  - no network        (--network none: no Snowflake, no internet)
  - no secrets        (no environment variables from us, no home folder)
  - one folder only   (the conversation's workspace, mounted at /workspace;
                       plus read-only map shapes at /geo and skills at /skills)
  - hard limits       (time, memory, CPU, number of processes)

Each call starts a fresh container and removes it afterwards (--rm). State
carries over between calls only through files in the workspace.

The image is built once from sandbox/Dockerfile:
    docker build -t data-agent-sandbox sandbox/
"""

import os
import shutil
import subprocess
import uuid
from pathlib import Path

from data_agent import workspace

IMAGE = "data-agent-sandbox"
# Map shapes for charts (built by scripts/build_geo.py), shown read-only at /geo.
GEO_DIR = Path(__file__).resolve().parents[2] / "web" / "public" / "geo"
# Skills' files (e.g. an Excel template), shown read-only at /skills. No secrets there.
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
TIMEOUT_SECONDS = 60
MEMORY = "1g"
CPUS = "1"
MAX_PROCESSES = 128
WORKSPACE_MAX_BYTES = 500_000_000  # a bind mount has no size limit, so we check
OUTPUT_MAX_CHARS = 4000  # printed output sent back to Claude


def docker_command(name: str, work: Path, project_files: Path | None = None) -> list[str]:
    """The `docker run` arguments. A plain function, so tests can inspect it.

    `project_files`: in a project chat, the project's files/ folder. It is
    mounted read-only at /workspace/project: code can read the project's
    documents and saved artifacts, but never change them. (Saving into a
    project goes through the save_to_project tool, on the host.)
    """
    project_mount = ["-v", f"{project_files}:/workspace/project:ro"] if project_files else []
    return [
        "docker", "run",
        "--rm",                     # delete the container when it exits
        "-i",                       # keep stdin open: the code arrives on stdin
        "--name", name,             # so we can `docker kill` it on timeout
        "--pull", "never",          # only use our local image
        "--network", "none",        # no network at all
        "-v", f"{work}:/workspace:rw",  # the ONLY folder it can see
        # ...with the user's uploads read-only, so code can't change or replace them.
        "-v", f"{work / 'uploads'}:/workspace/uploads:ro",
        *project_mount,
        "-v", f"{GEO_DIR}:/geo:ro",  # map shapes for chartkit.save_chart
        "-v", f"{SKILLS_DIR}:/skills:ro",  # skills' templates (ownershipkit.TEMPLATE)
        "-w", "/workspace",
        "--read-only",              # the container's own files can't be changed...
        "--tmpfs", "/tmp:size=64m",  # ...except a small scratch /tmp
        "--user", f"{os.getuid()}:{os.getgid()}",  # not root; you own the files it writes
        "--cap-drop", "ALL",        # no special Linux privileges
        "--security-opt", "no-new-privileges",
        "--memory", MEMORY, "--memory-swap", MEMORY,  # RAM cap, no swap beyond it
        "--cpus", CPUS,
        "--pids-limit", str(MAX_PROCESSES),  # stops fork bombs
        "-e", "HOME=/tmp",
        "-e", "MPLBACKEND=Agg",     # matplotlib draws to files, never a window
        "-e", "MPLCONFIGDIR=/tmp",
        IMAGE, "python", "-",
    ]  # fmt: skip


def run_python(code: str, work: Path, project_files: Path | None = None) -> str:
    """Run `code` in the sandbox with the workspace folder `work` mounted
    (and a project's files read-only at project/, if given).

    Returns its printed output and the new artifacts (as relative paths).

    Raises RuntimeError on failure, so the agent loop sends the error to Claude.
    """
    if shutil.which("docker") is None:
        raise RuntimeError("Docker is not installed. Install and start OrbStack.")

    outputs_before = workspace.snapshot_outputs(work)
    name = f"sandbox-{uuid.uuid4().hex[:12]}"

    try:
        proc = subprocess.run(
            docker_command(name, work, project_files),
            input=code,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        # The timeout only stopped the docker CLI. The container may still be
        # running, so kill it by name.
        subprocess.run(["docker", "kill", name], capture_output=True)
        message = f"Code ran longer than {TIMEOUT_SECONDS} seconds and was stopped."
        raise RuntimeError(message) from None

    if proc.returncode != 0:
        raise RuntimeError(explain_failure(proc))

    if folder_size(work) > WORKSPACE_MAX_BYTES:
        raise RuntimeError(
            f"The workspace is over {WORKSPACE_MAX_BYTES // 1_000_000} MB. "
            "Delete large files in data/ or outputs/ before continuing."
        )

    output = proc.stdout[-OUTPUT_MAX_CHARS:] or "(the code printed nothing)"
    changed = workspace.changed_outputs(work, outputs_before)  # e.g. ["outputs/chart.png"]
    if changed:
        output += "\n\nArtifacts saved:\n" + "\n".join(f"- {p}" for p in changed)
    return output


def explain_failure(proc: subprocess.CompletedProcess) -> str:
    """Turn a failed `docker run` into a message Claude (and you) can act on."""
    stderr = proc.stderr
    if "Cannot connect to the Docker daemon" in stderr:
        return "Docker is not running. Start OrbStack and try again."
    if "No such image" in stderr or "pull access denied" in stderr:
        return f"The sandbox image is missing. Build it: docker build -t {IMAGE} sandbox/"
    if proc.returncode == 137:  # killed by the kernel, almost always out of memory
        return (
            f"The code ran out of memory (limit {MEMORY}). Use less data or process it in chunks."
        )
    return stderr[-OUTPUT_MAX_CHARS:]


def folder_size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
