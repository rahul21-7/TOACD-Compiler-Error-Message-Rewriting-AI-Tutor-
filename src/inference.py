import os
import re
import torch

MODEL_PATH = "./fine_tuned_t5_compiler_tutor"

MODEL = None
TOKENIZER = None
DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")


def _configure_cpu_runtime() -> None:
    """Tune PyTorch CPU intra-op threads for responsive offline inference."""
    if DEVICE.type == "cpu":
        cpu_count = os.cpu_count() or 2
        torch.set_num_threads(max(1, cpu_count // 2))


def load_model(model_path: str = MODEL_PATH, quantize_cpu: bool = True):
    """
    Load the local CodeT5 model and tokenizer offline (once per process).
    Applies dynamic INT8 linear quantization on CPU for faster local inference.
    """
    global MODEL, TOKENIZER

    if MODEL is not None and TOKENIZER is not None:
        return MODEL, TOKENIZER

    _configure_cpu_runtime()
    from transformers import AutoTokenizer, T5ForConditionalGeneration

    local_only = os.path.isdir(model_path)
    print(f"Loading model from '{model_path}' (local_only={local_only})...")
    TOKENIZER = AutoTokenizer.from_pretrained(model_path, local_files_only=local_only)
    model = T5ForConditionalGeneration.from_pretrained(model_path, local_files_only=local_only)
    model.eval()

    if DEVICE.type == "cpu" and quantize_cpu:
        try:
            model = torch.ao.quantization.quantize_dynamic(
                model, {torch.nn.Linear}, dtype=torch.qint8
            )
            print("Applied dynamic INT8 CPU quantization for local inference.")
        except Exception as exc:
            print(f"Skipping dynamic INT8 quantization ({exc}); using FP32 CPU.")

    model.to(DEVICE)
    MODEL = model
    print(f"Model loaded successfully to device: {DEVICE}")
    return MODEL, TOKENIZER


def extract_code_patch(generated_text: str) -> str:
    """Extract a fenced C++ code patch from generated model output, if present."""
    matches = re.findall(r"```(?:cpp|c\+\+)?\s*(.*?)```", generated_text or "", re.DOTALL)
    return matches[0].strip() if matches else ""


def explain_error(error_message: str, num_beams: int = 4) -> str:
    """Translate a sanitized C++ compiler diagnostic into explanation + patch via Beam Search."""
    global MODEL, TOKENIZER
    if MODEL is None or TOKENIZER is None:
        load_model(MODEL_PATH)

    prefix = "explain this C++ compiler error, detailing the specific cause and a solution: "
    input_text = prefix + (error_message or "")

    inputs = TOKENIZER(
        input_text,
        max_length=512,
        padding="max_length",
        truncation=True,
        return_tensors="pt",
    )

    input_ids = inputs.input_ids.to(DEVICE)
    attention_mask = inputs.attention_mask.to(DEVICE)

    with torch.inference_mode():
        output_sequences = MODEL.generate(
            input_ids=input_ids,
            attention_mask=attention_mask,
            max_length=512,
            num_beams=num_beams,
            early_stopping=True,
        )

    return TOKENIZER.decode(output_sequences[0], skip_special_tokens=True)


def main():
    test_error = (
        "main.cpp: In function 'int main()': main.cpp:4:5: error: 'cout' was not declared "
        "in this scope\n4 | cout << \"Hello, World!\";"
    )
    explanation = explain_error(test_error)
    print("\n" + "=" * 30)
    print("Compiler error:\n" + test_error)
    print("\nAI Explanation:\n" + explanation)
    print("=" * 30)


if __name__ == "__main__":
    main()
