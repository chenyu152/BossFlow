"""Merge trained LoRA adapter and export 4-bit GGUF (`q4_k_m`) + Ollama Modelfile.

Run inside WSL2 Ubuntu-24.04 after SFT/GRPO finishes:
  source ~/.venvs/bossflow-train/bin/activate
  python -m training.export_gguf --adapter training/outputs/grpo-lora
"""
from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Export BossFlow LoRA checkpoint to Q4_K_M GGUF + Ollama Modelfile")
    parser.add_argument("--adapter", default="training/outputs/grpo-lora", help="Trained LoRA directory")
    parser.add_argument("--output-dir", default="training/models/bossflow-local-3b")
    parser.add_argument("--quant", default="q4_k_m", help="GGUF quantization method (default: q4_k_m)")
    args = parser.parse_args()

    from unsloth import FastLanguageModel

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.adapter,
        max_seq_length=3072,
        dtype=None,
        load_in_4bit=True,
    )
    model.save_pretrained_gguf(str(out_dir), tokenizer, quantization_method=args.quant)

    gguf_dir = Path(f"{out_dir}_gguf")
    gguf_candidates = sorted(out_dir.glob("*.gguf")) + (sorted(gguf_dir.glob("*.gguf")) if gguf_dir.exists() else [])
    target_gguf_name = f"bossflow-local-3b-{args.quant.upper()}.gguf"
    target_gguf_path = out_dir / target_gguf_name
    if gguf_candidates:
        src_gguf = gguf_candidates[-1]
        if src_gguf.resolve() != target_gguf_path.resolve():
            src_gguf.replace(target_gguf_path)

    modelfile = out_dir / "Modelfile"
    modelfile.write_text(
        f"FROM ./{target_gguf_name}\n"
        'TEMPLATE """{{- if .System }}<|im_start|>system\n{{ .System }}<|im_end|>\n{{- end }}'
        '{{- range .Messages }}<|im_start|>{{ .Role }}\n{{ .Content }}<|im_end|>\n{{- end }}'
        '<|im_start|>assistant\n"""\n'
        'PARAMETER stop "<|im_start|>"\n'
        'PARAMETER stop "<|im_end|>"\n'
        "PARAMETER temperature 0.1\n"
        "PARAMETER top_p 0.9\n"
        "PARAMETER num_ctx 4096\n",
        encoding="utf-8",
    )
    print(f"[OK] Exported GGUF -> {target_gguf_path}")
    print(f"[OK] Generated Ollama Modelfile -> {modelfile}")
    print(f"To register in Windows Ollama: ollama create bossflow-local -f \"{modelfile}\"")


if __name__ == "__main__":
    main()
