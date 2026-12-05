import os
import re
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from inference import explain_error, load_model

MODEL_PATH = "./fine_tuned_t5_compiler_tutor"
COMPILER_TO_USE = "g++"
SOURCE_EXTENSIONS = (".cpp", ".cc", ".cxx", ".c", ".hpp", ".h")

_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n]+\\)*")
_POSIX_SYS_PATH_RE = re.compile(r"(?:/usr/include|/usr/local/include|/opt/[^/\s:]+|/tmp)/[^\s:]*")
_POSIX_DIR_RE = re.compile(r"(?:/[^/\s:]+)+/")


def sanitize_compiler_error(raw_stderr: str, source_files: list[str] | None = None) -> str:
    """
    Sanitize g++ stderr using regex path stripping and noise filtering while preserving
    linker errors and diagnostic context.
    """
    if not raw_stderr or not raw_stderr.strip():
        return ""

    sanitized_lines: list[str] = []
    for line in raw_stderr.splitlines():
        cleaned = _WIN_PATH_RE.sub("", line)
        cleaned = _POSIX_SYS_PATH_RE.sub("<sys_header>", cleaned)
        cleaned = _POSIX_DIR_RE.sub("", cleaned)
        sanitized_lines.append(cleaned)

    if source_files:
        focused = [
            line for line in sanitized_lines
            if any(src in line for src in source_files)
            or "error:" in line
            or "undefined reference" in line
            or "ld returned" in line
        ]
        if focused:
            return "\n".join(focused).strip()

    return "\n".join(sanitized_lines).strip()


def extract_source_filenames(args: list[str]) -> list[str]:
    """Extract base source filenames from g++ CLI arguments."""
    files: list[str] = []
    for arg in args:
        if not arg.startswith("-") and arg.lower().endswith(SOURCE_EXTENSIONS):
            files.append(os.path.basename(arg))
    return files


def run_wrapped_compiler(args: list[str], compiler: str = COMPILER_TO_USE) -> int:
    """
    Execute g++ with real-time stdout/stderr interception, returning g++'s exit code
    and triggering local AI diagnostics only on non-empty stderr / failure.
    """
    command = [compiler] + args
    print(f"--- Running compiler : {' '.join(command)} ---")

    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []

    if proc.stdout is not None:
        for line in proc.stdout:
            stdout_lines.append(line)
            sys.stdout.write(line)
            sys.stdout.flush()

    if proc.stderr is not None:
        for line in proc.stderr:
            stderr_lines.append(line)
            sys.stderr.write(line)
            sys.stderr.flush()

    returncode = proc.wait()
    compile_error_message = "".join(stderr_lines)

    if returncode == 0 and not compile_error_message.strip():
        print("--- Compile successful ---")
        return 0

    if compile_error_message.strip():
        source_files = extract_source_filenames(args)
        clean_error = sanitize_compiler_error(compile_error_message, source_files)
        try:
            load_model(MODEL_PATH)
            print("\n--- Friendly AI explanation ---")
            friendly_explanation = explain_error(clean_error)
            print(friendly_explanation)
        except Exception as exc:
            print(f"Error calling the model: {exc}")

    return returncode


def main():
    args = sys.argv[1:]
    if not args:
        print("Usage: python tutor.py <arguments_for_compiler>")
        print("Example : python tutor.py main.cpp -o main")
        sys.exit(1)

    exit_code = run_wrapped_compiler(args)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
