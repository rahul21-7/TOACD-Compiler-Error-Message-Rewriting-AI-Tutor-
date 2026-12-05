import os
import sys
import subprocess
import tempfile
import gradio as gr

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from inference import explain_error, load_model
from tutor import sanitize_compiler_error

COMPILER = "g++"


def compile_and_explain(code_string: str):
    """
    Compile submitted C++ code in an isolated temporary directory, sanitize diagnostics
    via regex, and generate an AI explanation + corrective patch.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        src_path = os.path.join(tmpdir, "submission.cpp")
        out_path = os.path.join(tmpdir, "submission.out")
        try:
            with open(src_path, "w", encoding="utf-8") as f:
                f.write(code_string)
        except Exception as exc:
            return f"Error writing temp file: {exc}", ""

        result = subprocess.run(
            [COMPILER, src_path, "-o", out_path],
            capture_output=True,
            text=True,
        )

    full_error = result.stderr
    if result.returncode == 0 and not full_error.strip():
        return "--- Compile Successful! ---", "No errors found."

    clean_error = sanitize_compiler_error(full_error, ["submission.cpp"]) or full_error

    try:
        friendly_explanation = explain_error(clean_error)
        return full_error, friendly_explanation
    except Exception as exc:
        return full_error, f"Error calling AI model: {exc}"


def create_interface() -> gr.Interface:
    return gr.Interface(
        fn=compile_and_explain,
        inputs=gr.Code(language="cpp", lines=15, label="Your C++ Code"),
        outputs=[
            gr.Textbox(label="Original Compiler Error"),
            gr.Markdown(label="Friendly Explanation"),
        ],
        title="C++ AI Tutor (v2.0)",
        description="Write your C++ code, and this will compile it and explain any errors.",
        examples=[
            ["#include <iostream>\n\nint main() {\n    cout << \"Hello\";\n    return 0;\n}"],
            ["int main() {\n    x = 5;\n    return 0\n}"],
        ],
    )


if __name__ == "__main__":
    load_model()
    iface = create_interface()
    iface.launch()
