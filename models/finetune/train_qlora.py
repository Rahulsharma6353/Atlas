"""Full 4-bit QLoRA weight fine-tuning script for Atlas (RTX 5060 Ti 16 GB VRAM).

Prerequisites (install inside a CUDA Python env):
    pip install "unsloth[cu124-torch250]" trl datasets peft bitsandbytes

Run:
    python "D:\Atlas\models\finetune\train_qlora.py"

After training finishes, attach the resulting LoRA adapter in Ollama:
    FROM glm5:9b
    ADAPTER ./atlas-lora-out
"""
from pathlib import Path
import json

DATASET = Path(r"D:\Atlas\models\finetune\datasets\atlas_sft_train.jsonl")
OUTPUT_DIR = Path(r"D:\Atlas\models\finetune\atlas-lora-out")
BASE_MODEL = "Jackrong/Qwen3.5-9B-GLM5.1-Distill-v1"


def main():
    if not DATASET.is_file():
        raise SystemExit(f"Dataset not found: {DATASET}")
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) < 20:
        print(f"Note: only {len(rows)} examples collected so far; 100+ examples recommended for strong LoRA weights.")

    from datasets import Dataset
    from unsloth import FastLanguageModel
    from trl import SFTConfig, SFTTrainer

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=BASE_MODEL,
        max_seq_length=4096,
        dtype=None,
        load_in_4bit=True,
    )
    model = FastLanguageModel.get_peft_model(
        model,
        r=16,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        use_gradient_checkpointing="unsloth",
    )

    def fmt(example):
        return {"text": tokenizer.apply_chat_template(example["messages"], tokenize=False, add_generation_prompt=False)}

    ds = Dataset.from_list(rows).map(fmt)
    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=ds,
        dataset_text_field="text",
        args=SFTConfig(
            output_dir=str(OUTPUT_DIR),
            per_device_train_batch_size=2,
            gradient_accumulation_steps=4,
            num_train_epochs=2,
            learning_rate=2e-4,
            bf16=True,
            logging_steps=5,
            save_strategy="epoch",
            optim="adamw_8bit",
        ),
    )
    trainer.train()
    model.save_pretrained(str(OUTPUT_DIR))
    tokenizer.save_pretrained(str(OUTPUT_DIR))
    print(f"Saved QLoRA adapter to {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
