#!/usr/bin/env python3
"""Optional QLoRA fine-tuning helper for PACT V2 local Ollama SLM (Qwen2.5-3B/7B-Instruct)."""

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Fine-tune a compact Qwen2.5 model on exported PACT traces.")
    parser.add_argument("--dataset", default="data/pact_training_traces.jsonl")
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-7B-Instruct")
    parser.add_argument("--output-dir", default="artifacts/pact-agent-v1-lora")
    parser.add_argument("--epochs", type=int, default=3)
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    if not dataset_path.is_file():
        raise SystemExit(f"Dataset not found: {dataset_path}. Run scripts/export_training_traces.py first.")

    try:
        import torch
        from datasets import load_dataset
        from peft import LoraConfig, get_peft_model
        from transformers import AutoModelForCausalLM, AutoTokenizer, TrainingArguments, Trainer
    except ImportError as exc:
        raise SystemExit(
            f"Missing ML fine-tuning dependency ({exc}). Install transformers, peft, datasets, and torch in a GPU env."
        ) from exc

    ds = load_dataset("json", data_files=str(dataset_path), split="train")
    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    def tokenize_row(row):
        text = tokenizer.apply_chat_template(row["messages"], tokenize=False, add_generation_prompt=False)
        enc = tokenizer(text, truncation=True, max_length=2048)
        enc["labels"] = enc["input_ids"].copy()
        return enc

    tokenized = ds.map(tokenize_row, remove_columns=ds.column_names)
    model = AutoModelForCausalLM.from_pretrained(args.base_model, torch_dtype=torch.bfloat16)
    lora_cfg = LoraConfig(r=16, lora_alpha=32, target_modules=["q_proj", "v_proj", "k_proj", "o_proj"], lora_dropout=0.05)
    model = get_peft_model(model, lora_cfg)

    trainer = Trainer(
        model=model,
        args=TrainingArguments(
            output_dir=args.output_dir,
            num_train_epochs=args.epochs,
            per_device_train_batch_size=2,
            gradient_accumulation_steps=4,
            learning_rate=2e-4,
            logging_steps=10,
            save_strategy="epoch",
        ),
        train_dataset=tokenized,
    )
    trainer.train()
    model.save_pretrained(args.output_dir)
    tokenizer.save_pretrained(args.output_dir)
    print(f"Saved PACT LoRA adapter to {args.output_dir}. Export GGUF and run: ollama create pact-agent-v1 -f Modelfile")


if __name__ == "__main__":
    main()
