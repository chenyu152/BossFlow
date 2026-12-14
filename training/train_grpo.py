"""Stage 2: Verifiable-Reward GRPO Reinforcement Training tuned for RTX 3070 Ti Laptop (8GB VRAM).

Key 8GB VRAM safeguards:
- `use_vllm=False`: reuses 4-bit training weights for generation instead of allocating a separate vLLM KV pool
- `num_generations=4` (group size G=4 for 3B; use G=6 for 1.7B)
- `use_gradient_checkpointing="unsloth"` + `optim="adamw_8bit"` + `bf16=True`

Run inside WSL2 Ubuntu-24.04 (close GPU-heavy Windows apps like Steam/browsers first to free ~900MB WDDM VRAM):
  source ~/.venvs/bossflow-train/bin/activate
  python -m training.train_grpo --sft-adapter training/outputs/sft-lora
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from training.rewards import trl_total_reward_func


def main() -> None:
    parser = argparse.ArgumentParser(description="BossFlow Stage-2 QLoRA GRPO (RTX 3070 Ti 8GB tuned)")
    parser.add_argument("--sft-adapter", default="training/outputs/sft-lora", help="Path to Stage-1 SFT LoRA checkpoint")
    parser.add_argument("--dataset", default="training/datasets/grpo_train.jsonl")
    parser.add_argument("--output-dir", default="training/outputs/grpo-lora")
    parser.add_argument("--num-generations", type=int, default=4, help="Group size G (4 for 3B on 8GB VRAM; 6 for 1.7B)")
    parser.add_argument("--max-prompt-length", type=int, default=2048)
    parser.add_argument("--max-completion-length", type=int, default=1024)
    parser.add_argument("--max-steps", type=int, default=600)
    parser.add_argument("--lr", type=float, default=5e-6)
    parser.add_argument("--beta", type=float, default=0.04, help="KL penalty coefficient")
    args = parser.parse_args()

    from unsloth import FastLanguageModel
    try:
        from unsloth import PatchFastRL
        PatchFastRL("GRPO", FastLanguageModel)
    except Exception:
        pass
    import inspect
    from datasets import load_dataset
    from trl import GRPOConfig, GRPOTrainer

    max_seq_len = args.max_prompt_length + args.max_completion_length
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.sft_adapter,
        max_seq_length=max_seq_len,
        dtype=None,
        load_in_4bit=True,
    )

    dataset = load_dataset("json", data_files=args.dataset, split="train")

    grpo_cfg_params = inspect.signature(GRPOConfig.__init__).parameters
    candidate_cfg = {
        "output_dir": args.output_dir,
        "use_vllm": False,
        "learning_rate": args.lr,
        "lr_scheduler_type": "cosine",
        "warmup_steps": 5,
        "optim": "adamw_8bit",
        "bf16": True,
        "fp16": False,
        "per_device_train_batch_size": 1,
        "gradient_accumulation_steps": 4,
        "num_generations": args.num_generations,
        "max_prompt_length": args.max_prompt_length,
        "max_completion_length": args.max_completion_length,
        "max_steps": args.max_steps,
        "beta": args.beta,
        "temperature": 0.7,
        "mask_truncated_completions": True,
        "logging_steps": 5,
        "save_steps": 40,
        "seed": 42,
        "report_to": "none",
    }
    filtered_cfg = {k: v for k, v in candidate_cfg.items() if k in grpo_cfg_params}
    grpo_args = GRPOConfig(**filtered_cfg)

    trainer_params = inspect.signature(GRPOTrainer.__init__).parameters
    tok_kw = {"processing_class": tokenizer} if "processing_class" in trainer_params else {"tokenizer": tokenizer}

    trainer = GRPOTrainer(
        model=model,
        reward_funcs=[trl_total_reward_func],
        args=grpo_args,
        train_dataset=dataset,
        **tok_kw,
    )

    trainer.train()
    Path(args.output_dir).mkdir(parents=True, exist_ok=True)
    model.save_pretrained(args.output_dir)
    tokenizer.save_pretrained(args.output_dir)
    print(f"[OK] GRPO LoRA adapter saved to {args.output_dir}")


if __name__ == "__main__":
    main()
