import os
import sys
import torch

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import evaluate as eval_mod
import inference as inf_mod
import train as train_mod
import tutor as tutor_mod


class _DummyTokenizer:
    pad_token_id = 0

    def __call__(self, text, max_length=16, padding="max_length", truncation=True, return_tensors="pt"):
        tokens = [min(len(w) + 1, 99) for w in text.split()][:max_length]
        self.last_texts = getattr(self, "last_texts", [])
        self.last_texts.append(text)
        padded = tokens + [self.pad_token_id] * (max_length - len(tokens))
        mask = [1] * len(tokens) + [0] * (max_length - len(tokens))
        return {
            "input_ids": torch.tensor([padded], dtype=torch.long),
            "attention_mask": torch.tensor([mask], dtype=torch.long),
        }


def test_dataset_includes_code_patch_and_masks_padding():
    tok = _DummyTokenizer()
    sample = [{
        "error_message": "main.cpp:4:5: error: 'cout' was not declared",
        "explanation": "cout requires <iostream>",
        "suggested_fix": {
            "description": "Include <iostream> and qualify std::cout",
            "code": "#include <iostream>\nint main() { std::cout << 1; }",
        },
    }]
    ds = train_mod.CompilerErrorDataset(sample, tok, max_input_len=32, max_target_len=32)
    row = ds[0]

    assert "```cpp" in tok.last_texts[1]
    assert "std::cout" in tok.last_texts[1]
    assert (row["labels"] == -100).any(), "Padding tokens must be masked with -100"
    assert not (row["labels"] == 0).any(), "Pad token ID 0 should not appear unmasked in labels"


def test_regex_path_sanitization_and_linker_errors():
    raw = (
        r"C:\Users\dev\projects\main.cpp:12:5: error: 'x' was not declared in this scope" + "\n"
        "/usr/include/c++/13/iostream:40:1: note: candidate not viable\n"
        "/usr/bin/ld: /tmp/ccXYZ.o: undefined reference to `foo()'"
    )
    cleaned = tutor_mod.sanitize_compiler_error(raw, ["main.cpp"])
    assert "C:\\Users" not in cleaned
    assert "/usr/include" not in cleaned
    assert "<sys_header>" in cleaned
    assert "main.cpp:12:5: error:" in cleaned
    assert "undefined reference to `foo()'" in cleaned

    linker_only = "/usr/bin/ld: /tmp/cc123.o: undefined reference to `bar()'"
    cleaned_linker = tutor_mod.sanitize_compiler_error(linker_only, ["main.cpp"])
    assert "undefined reference to `bar()'" in cleaned_linker


def test_tutor_wrapper_streams_forwards_exit_code_and_lazy_loads(monkeypatch):
    load_calls = []
    explain_calls = []

    class _FakeProc:
        def __init__(self, rc, stdout_lines, stderr_lines):
            self._rc = rc
            self.stdout = iter(stdout_lines)
            self.stderr = iter(stderr_lines)

        def wait(self):
            return self._rc

    # 1. Passing build should NOT load the model and should return 0
    monkeypatch.setattr(tutor_mod, "load_model", lambda *a, **kw: load_calls.append(a))
    monkeypatch.setattr(tutor_mod, "explain_error", lambda msg: explain_calls.append(msg) or "ok")
    monkeypatch.setattr(tutor_mod.subprocess, "Popen", lambda *a, **kw: _FakeProc(0, ["built\n"], []))

    rc_ok = tutor_mod.run_wrapped_compiler(["main.cpp", "-o", "main"])
    assert rc_ok == 0
    assert len(load_calls) == 0
    assert len(explain_calls) == 0

    # 2. Failing build SHOULD lazy-load model, sanitize error, and forward exit code 1
    monkeypatch.setattr(
        tutor_mod.subprocess,
        "Popen",
        lambda *a, **kw: _FakeProc(1, [], [r"C:\proj\main.cpp:5:1: error: expected ';' before '}' token" + "\n"]),
    )
    rc_fail = tutor_mod.run_wrapped_compiler(["main.cpp", "-o", "main"])
    assert rc_fail == 1
    assert len(load_calls) == 1
    assert len(explain_calls) == 1
    assert "C:\\proj" not in explain_calls[0]
    assert "main.cpp:5:1: error:" in explain_calls[0]


def test_inference_extract_code_patch_and_eval_metrics(monkeypatch):
    generated = "Missing semicolon after declaration.\n```cpp\nint main() { int x = 1; return 0; }\n```"
    patch = inf_mod.extract_code_patch(generated)
    assert patch == "int main() { int x = 1; return 0; }"

    monkeypatch.setattr(eval_mod, "test_syntax_compilation", lambda code: "return 0;" in code)
    report = eval_mod.evaluate_predictions([
        {
            "generated_explanation": generated,
            "ground_truth_explanation": "Missing semicolon ';' at end of statement.",
            "generated_code": patch,
        }
    ])
    assert report["pass_at_1_executable_rate"] == 100.0
    assert report["root_cause_accuracy_rca"] == 100.0
