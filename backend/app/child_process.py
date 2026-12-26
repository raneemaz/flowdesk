"""Runs an untrusted-input worker script in a short-lived, time-limited
child process (security report F4/F16).

Used for the two CPU-heavy jobs that parse tenant-controlled data:
invoice PDF rendering (app/invoices/pdf_render_child.py) and logo image
decoding (app/organizations/logo_process_child.py). An in-process decode
or layout can't be interrupted, so a pathological input could hold a sync
gunicorn worker until it is killed; a child process can be killed on time.

Each child is started as `python -I <script>`: isolated mode ignores
PYTHON* variables, the user site directory and the script's own folder,
and the scripts import only the standard library plus Pillow/WeasyPrint -
never the `app` package, its config or .env. It gets a minimal environment
(`minimal_child_env`), not the parent's: no DATABASE_URL, secret key, API
keys or SMTP credentials. On POSIX it also gets address-space and CPU-time
limits.

Standard library only, so it can be loaded on its own by path.
"""

import os
import subprocess
import sys

# Variables a child may inherit: what the OS, the dynamic loader,
# fontconfig/Pango (WeasyPrint) and the temp-file machinery need, and
# nothing else. Compared case-insensitively (Windows names vary in case).
_ALLOWED_ENV = {
    # OS / process basics
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    # dynamic libraries (GTK/Pango/Cairo for WeasyPrint)
    "LD_LIBRARY_PATH",
    "DYLD_LIBRARY_PATH",
    "DYLD_FALLBACK_LIBRARY_PATH",
    "WEASYPRINT_DLL_DIRECTORIES",
    # fonts
    "FONTCONFIG_FILE",
    "FONTCONFIG_PATH",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_DIRS",
    "XDG_DATA_HOME",
}


def minimal_child_env(environ=None) -> dict:
    environ = os.environ if environ is None else environ
    return {name: value for name, value in environ.items() if name.upper() in _ALLOWED_ENV}


def _posix_limits(memory_bytes: int, cpu_seconds: int):
    def apply():
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))

    return apply


def run_isolated_child(
    script_path: str,
    input_bytes: bytes,
    *,
    args: list[str] | None = None,
    timeout_seconds: float,
    memory_mb: int,
) -> subprocess.CompletedProcess:
    """Runs `python -I script_path *args` with `input_bytes` on stdin and
    returns the CompletedProcess (stdout/stderr captured as bytes).
    Raises subprocess.TimeoutExpired after `timeout_seconds` - by then
    subprocess.run has already killed and reaped the child."""
    preexec = None
    if os.name == "posix":
        preexec = _posix_limits(int(memory_mb) * 1024 * 1024, int(timeout_seconds) + 5)
    return subprocess.run(
        [sys.executable, "-I", script_path, *(args or [])],
        input=input_bytes,
        capture_output=True,
        timeout=timeout_seconds,
        env=minimal_child_env(),
        preexec_fn=preexec,
        check=False,
    )
