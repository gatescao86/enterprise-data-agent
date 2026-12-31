"""Run model-written (untrusted) Python in a locked-down Docker container.

The container has:
  - no network        (--network none)
  - no secrets        (no host environment variables, no home folder)
  - one writable folder: the conversation's workspace at /workspace
    (uploads, project files, /geo and /skills are read-only)
  - limits on time, memory, CPU and process count

Each call uses a fresh container (--rm); state persists only as workspace files.
On the hosted demo it runs under gVisor (SANDBOX_RUNTIME=runsc).
Image: docker build -t data-agent-sandbox sandbox/
"""

import os
import shutil
import subprocess
import uuid
from pathlib import Path

from data_agent import workspace

IMAGE = "data-agent-sandbox"
# Map shapes (scripts/build_geo.py), mounted read-only at /geo.
GEO_DIR = Path(__file__).resolve().parents[2] / "web" / "public" / "geo"
# Mounted read-only at /skills; must contain no secrets.
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
TIMEOUT_SECONDS = 60
MEMORY = "1g"
CPUS = "1"
MAX_PROCESSES = 128
WORKSPACE_MAX_BYTES = 500_000_000  # checked after each run: bind mounts have no size limit
OUTPUT_MAX_CHARS = 4000  # printed output sent back to Claude


def docker_command(name: str, work: Path, project_files: Path | None = None) -> list[str]:
    """The `docker run` arguments.

    `project_files`: a project chat's files/ folder, mounted read-only at
    /workspace/project (writes go through the save_to_project tool).
    """
    project_mount = ["-v", f"{project_files}:/workspace/project:ro"] if project_files else []
    # SANDBOX_RUNTIME=runsc: gVisor, a user-space kernel between the code and the host
    # (deploy/setup_vm.sh installs it). Docker's default runtime otherwise.
    runtime = os.environ.get("SANDBOX_RUNTIME", "")
    return [
        "docker", "run",
        *(["--runtime", runtime] if runtime else []),
        "--rm",                     # delete the container when it exits
        "-i",                       # keep stdin open: the code arrives on stdin
        "--name", name,             # for `docker kill` on timeout
        "--pull", "never",
        "--network", "none",
        "-v", f"{work}:/workspace:rw",  # the only writable mount
        # uploads are read-only
        "-v", f"{work / 'uploads'}:/workspace/uploads:ro",
        *project_mount,
        "-v", f"{GEO_DIR}:/geo:ro",  # map shapes for chartkit.save_chart
        "-v", f"{SKILLS_DIR}:/skills:ro",  # skills' templates (ownershipkit.TEMPLATE)
        "-w", "/workspace",
        "--read-only",
        "--tmpfs", "/tmp:size=64m",
        "--user", f"{os.getuid()}:{os.getgid()}",  # host user: owns the files it writes
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--memory", MEMORY, "--memory-swap", MEMORY,
        "--cpus", CPUS,
        "--pids-limit", str(MAX_PROCESSES),  # stops fork bombs
        "-e", "HOME=/tmp",
        "-e", "MPLBACKEND=Agg",
        "-e", "MPLCONFIGDIR=/tmp",
        IMAGE, "python", "-",
    ]  # fmt: skip


def run_python(code: str, work: Path, project_files: Path | None = None) -> str:
    """Run `code` in the sandbox with workspace `work` mounted (and a project's
    files read-only at project/, if given).

    Returns (printed output, new artifact paths relative to `work`).
    Raises RuntimeError on failure.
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
        # The timeout stops only the docker CLI; the container may still be running.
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
    changed = workspace.changed_outputs(work, outputs_before)
    if changed:
        output += "\n\nArtifacts saved:\n" + "\n".join(f"- {p}" for p in changed)
    return output


def explain_failure(proc: subprocess.CompletedProcess) -> str:
    """An actionable error message for a failed `docker run`."""
    stderr = proc.stderr
    if "Cannot connect to the Docker daemon" in stderr:
        return "Docker is not running. Start OrbStack and try again."
    if "No such image" in stderr or "pull access denied" in stderr:
        return f"The sandbox image is missing. Build it: docker build -t {IMAGE} sandbox/"
    if proc.returncode == 137:  # SIGKILL: usually the memory limit
        return (
            f"The code ran out of memory (limit {MEMORY}). Use less data or process it in chunks."
        )
    return stderr[-OUTPUT_MAX_CHARS:]


def folder_size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
