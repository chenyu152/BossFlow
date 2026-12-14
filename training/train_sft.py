"""Stage 1: 4-bit QLoRA Supervised Fine-Tuning (SFT) tuned for RTX 3070 Ti Laptop (8GB VRAM + 32GB RAM).

Run inside WSL2 Ubuntu-24.04:
  source ~/.venvs/bossflow-train/bin/activate
  python -m training.train_sft --use-modelscope
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path


def resolve_base_model(model_id: str, use_modelscope: bool) -> str:
    if not use_modelscope or Path(model_id).exists():
        return model_id
    os.environ["UNSLOTH_USE_MODELSCOPE"] = "1"
    from modelscope import snapshot_download

    return snapshot_download(model_id)


def main() -> None:
    parser = argparse.ArgumentParser(description="BossFlow Stage-1 4-bit QLoRA SFT (8GB VRAM tuned)")
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-3B-Instruct", help="Base model ID (or Qwen/Qwen3-1.7B)")
    parser.add_argument("--dataset", default="training/datasets/sft_train.jsonl")
    parser.add_argument("--output-dir", default="training/outputs/sft-lora")
    parser.add_argument("--max-seq-length", type=int, default=3072)
    parser.add_argument("--lora-rank", type=int, default=16)
    parser.add_argument("--epochs", type=float, default=2.5)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--grad-accum", type=int, default=16)
    parser.add_argument("--use-modelscope", action="store_true", help="Download base weights via ModelScope mirror")
    args = parser.parse_args()

    from unsloth import FastLanguageModel
    import inspect
    from datasets import load_dataset
    from trl import SFTConfig, SFTTrainer

    model_path = resolve_base_model(args.base_model, args.use_modelscope)
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=model_path,
        max_seq_length=args.max_seq_length,
        dtype=None,  # Auto-selects bfloat16 on Ampere RTX 3070 Ti
        load_in_4bit=True,
    )

    model = FastLanguageModel.get_peft_model(
        model,
        r=args.lora_rank,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        lora_alpha=args.lora_rank * 2,
        lora_dropout=0.0,
        bias="none",
        # Offloads activations to your 32GB system RAM with <1% speed overhead
        use_gradient_checkpointing="unsloth",
        random_state=42,
    )

    dataset = load_dataset("json", data_files=args.dataset, split="train")

    def format_chat(batch):
        texts = [
            tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=False)
            for msgs in batch["messages"]
        ]
        return {"text": texts}

    dataset = dataset.map(format_chat, batched=True, remove_columns=dataset.column_names)

    sft_cfg_params = inspect.signature(SFTConfig.__init__).parameters
    candidate_cfg = {
        "output_dir": args.output_dir,
        "per_device_train_batch_size": 1,
        "gradient_accumulation_steps": args.grad_accum,
        "num_train_epochs": args.epochs,
        "learning_rate": args.lr,
        "lr_scheduler_type": "cosine",
        "warmup_steps": 6,
        "optim": "adamw_8bit",
        "bf16": True,
        "fp16": False,
        "logging_steps": 5,
        "save_strategy": "epoch",
        "seed": 42,
        "report_to": "none",
        "dataset_text_field": "text",
    }
    if "max_length" in sft_cfg_params:
        candidate_cfg["max_length"] = args.max_seq_length
    elif "max_seq_length" in sft_cfg_params:
        candidate_cfg["max_seq_length"] = args.max_seq_length
    filtered_cfg = {k: v for k, v in candidate_cfg.items() if k in sft_cfg_params}
    sft_config = SFTConfig(**filtered_cfg)

    trainer_params = inspect.signature(SFTTrainer.__init__).parameters
    tok_kw = {"processing_class": tokenizer} if "processing_class" in trainer_params else {"tokenizer": tokenizer}

    trainer = SFTTrainer(
        model=model,
        train_dataset=dataset,
        args=sft_config,
        **tok_kw,
    )

    trainer.train()
    Path(args.output_dir).mkdir(parents=True, exist_ok=True)
    model.save_pretrained(args.output_dir)
    tokenizer.save_pretrained(args.output_dir)
    print(f"[OK] SFT LoRA adapter saved to {args.output_dir}")


if __name__ == "__main__":
    main()
