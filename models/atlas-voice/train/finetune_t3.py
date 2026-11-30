"""Fine-tune Chatterbox Multilingual T3 (LoRA) on the Atlas voice dataset, then merge into a full checkpoint.

Inputs : ../dataset/metadata.csv + ../dataset/segments/*.wav  (id|text|lang)
Output : out/t3_mtl23ls_v2.atlas.safetensors  (drop-in replacement for the base T3 weights)
         out/train_log.json
Always trains from the original base weights (base/t3_mtl23ls_v2.base.safetensors once backed up).
"""
import csv
import json
import math
import random
import re
import shutil
import sys
import time
from pathlib import Path

import librosa
import numpy as np
import perth
import torch

if perth.PerthImplicitWatermarker is None:  # optional dependency missing; watermark not needed for training
    perth.PerthImplicitWatermarker = perth.DummyWatermarker
import torch.nn.functional as F
from peft import LoraConfig, get_peft_model
from safetensors import safe_open
from safetensors.torch import load_file, save_file

from chatterbox.mtl_tts import ChatterboxMultilingualTTS, punc_norm
from chatterbox.models.t3.modules.cond_enc import T3Cond

HERE = Path(__file__).resolve().parent
VOICE = HERE.parent
DS = VOICE / "dataset"
CKPT = next((VOICE / "hf_cache" / "hub" / "models--ResembleAI--chatterbox" / "snapshots").glob("*/t3_mtl23ls_v2.safetensors")).parent
BASE = HERE / "base" / "t3_mtl23ls_v2.base.safetensors"
OUT = HERE / "out"
SR16 = 16000
FOCUS_PREFIX = "atlas_batch3_"  # the 4 clips the user asked to train on get 2x weight

SEED = 1234
EPOCHS = int(sys.argv[1]) if len(sys.argv) > 1 else 10
ACCUM = 8
LR = 1e-4
PATIENCE = 2


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def main():
    random.seed(SEED)
    np.random.seed(SEED)
    torch.manual_seed(SEED)
    OUT.mkdir(exist_ok=True)
    BASE.parent.mkdir(exist_ok=True)
    if not BASE.exists():
        shutil.copy2(CKPT / "t3_mtl23ls_v2.safetensors", BASE)
        log("backed up base T3 ->", BASE)

    model = ChatterboxMultilingualTTS.from_local(CKPT, "cuda")
    model.t3.load_state_dict(load_file(str(BASE)))  # always start from base, even after deployment
    tok, s3tok, ve, t3 = model.tokenizer, model.s3gen.tokenizer, model.ve, model.t3
    hp = t3.hp

    # ---------- data ----------
    rows = list(csv.reader(open(DS / "metadata.csv", encoding="utf-8"), delimiter="|"))
    items, unk_id = [], tok.tokenizer.token_to_id("[UNK]")
    for seg_id, text, _ in rows:
        lang = "hi" if re.search(r"[\u0900-\u097f]", text) else "en"
        wav, _ = librosa.load(DS / "segments" / f"{seg_id}.wav", sr=SR16)
        with torch.inference_mode():
            st, sl = s3tok.forward([wav])
        speech = st[0, : int(sl[0])].cpu().tolist()
        ids = tok.encode(punc_norm(text), language_id=lang)
        if not speech or len(speech) > 600 or not ids:
            continue
        if unk_id is not None and ids.count(unk_id) > 2:
            continue
        items.append(dict(id=seg_id, clip=seg_id.rsplit("_", 1)[0], lang=lang, text=text, wav=wav, speech=speech, ids=ids))
    log(f"usable segments: {len(items)} / {len(rows)}")

    by_clip = {}
    for it in items:
        by_clip.setdefault(it["clip"], []).append(it)

    def make_ref(it):
        pool = [o for o in by_clip[it["clip"]] if o is not it] or [it]
        random.shuffle(pool)
        parts, total = [], 0
        for o in pool:
            parts.append(o["wav"])
            total += len(o["wav"])
            if total >= 6.6 * SR16:
                break
        while total < 6.6 * SR16:  # very short clips: repeat
            parts += parts
            total *= 2
        ref = np.concatenate(parts).astype(np.float32)
        with torch.inference_mode():
            emb = torch.from_numpy(ve.embeds_from_wavs([ref], sample_rate=SR16)).mean(0, keepdim=True)
            pt, _ = s3tok.forward([ref[: 6 * SR16]], max_len=hp.speech_cond_prompt_len)
        return emb.float().cpu(), torch.atleast_2d(pt).long().cpu()

    for it in items:
        it["refs"] = [make_ref(it) for _ in range(2)]
    for it in items:
        del it["wav"]
    log("conditioning refs ready")

    random.shuffle(items)
    val = items[:16]
    train = items[16:]
    train_epoch = train + [it for it in train if it["clip"].startswith(FOCUS_PREFIX)]  # 2x weight for new clips
    log(f"train={len(train)} (weighted epoch={len(train_epoch)}) val={len(val)}")

    # free GPU memory not needed for T3 training
    model.s3gen.to("cpu")
    model.ve.to("cpu")
    torch.cuda.empty_cache()

    # ---------- LoRA ----------
    for p in t3.parameters():
        p.requires_grad = False
    lcfg = LoraConfig(r=32, lora_alpha=32, lora_dropout=0.05,
                      target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])
    t3.tfmr = get_peft_model(t3.tfmr, lcfg)
    trainable = [p for p in t3.parameters() if p.requires_grad]
    log(f"trainable params: {sum(p.numel() for p in trainable)/1e6:.1f}M")
    opt = torch.optim.AdamW(trainable, lr=LR, weight_decay=0.0)
    total_steps = EPOCHS * math.ceil(len(train_epoch) / ACCUM)
    warm = 20
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / warm) * 0.5 * (1 + math.cos(math.pi * min(1.0, s / max(1, total_steps)))))

    def step_loss(it, ref_idx=None):
        emb, pt = it["refs"][random.randrange(2) if ref_idx is None else ref_idx]
        cond = T3Cond(speaker_emb=emb.cuda(), cond_prompt_speech_tokens=pt.cuda(),
                      emotion_adv=0.5 * torch.ones(1, 1, 1, device="cuda"))
        tt = torch.tensor([[hp.start_text_token] + it["ids"] + [hp.stop_text_token]], device="cuda")
        ss = torch.tensor([[hp.start_speech_token] + it["speech"] + [hp.stop_speech_token]], device="cuda")
        with torch.autocast("cuda", dtype=torch.bfloat16):
            out = t3.forward(t3_cond=cond, text_tokens=tt, text_token_lens=torch.tensor([tt.size(1)]),
                             speech_tokens=ss, speech_token_lens=torch.tensor([ss.size(1)]), training=True)
        logits = out.speech_logits[:, :-1].float()  # position j predicts token j+1 (autoregressive)
        return F.cross_entropy(logits.reshape(-1, logits.size(-1)), ss[:, 1:].reshape(-1))

    def evaluate():
        t3.eval()
        with torch.no_grad():
            v = float(np.mean([step_loss(it, 0).item() for it in val]))
        t3.train()
        return v

    lora_state = lambda: {k: v.detach().cpu().clone() for k, v in t3.tfmr.state_dict().items() if "lora_" in k}
    base_val = evaluate()
    log(f"epoch 0 (base) val_loss={base_val:.4f}")
    history = [dict(epoch=0, val_loss=base_val)]
    best_val, best_state, bad = base_val, None, 0
    t3.train()
    step = 0
    for ep in range(1, EPOCHS + 1):
        random.shuffle(train_epoch)
        tr_losses = []
        t0 = time.time()
        for i, it in enumerate(train_epoch):
            loss = step_loss(it) / ACCUM
            loss.backward()
            tr_losses.append(loss.item() * ACCUM)
            if (i + 1) % ACCUM == 0 or i + 1 == len(train_epoch):
                torch.nn.utils.clip_grad_norm_(trainable, 1.0)
                opt.step()
                sched.step()
                opt.zero_grad(set_to_none=True)
                step += 1
        v = evaluate()
        history.append(dict(epoch=ep, train_loss=float(np.mean(tr_losses)), val_loss=v, secs=round(time.time() - t0, 1)))
        log(f"epoch {ep} train_loss={np.mean(tr_losses):.4f} val_loss={v:.4f} ({time.time()-t0:.0f}s)")
        if v < best_val - 1e-4:
            best_val, best_state, bad = v, lora_state(), 0
        else:
            bad += 1
            if bad >= PATIENCE:
                log("early stop")
                break

    result = dict(base_val_loss=base_val, best_val_loss=best_val, history=history,
                  train_segments=len(train), val_segments=len(val), focus_prefix=FOCUS_PREFIX)
    if best_state is None:
        log("no improvement over base; nothing saved")
        (OUT / "train_log.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        return

    t3.tfmr.load_state_dict(best_state, strict=False)
    t3.tfmr = t3.tfmr.merge_and_unload()
    with safe_open(str(BASE), "pt") as f:
        base_keys = set(f.keys())
        base_dtype = f.get_tensor(next(iter(base_keys))).dtype
    state = {k: v.detach().to("cpu", base_dtype).contiguous() for k, v in t3.state_dict().items()}
    missing, extra = base_keys - set(state), set(state) - base_keys
    assert not missing and not extra, f"key mismatch: missing={list(missing)[:5]} extra={list(extra)[:5]}"
    save_file(state, str(OUT / "t3_mtl23ls_v2.atlas.safetensors"))
    result["saved"] = str(OUT / "t3_mtl23ls_v2.atlas.safetensors")
    (OUT / "train_log.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    log(f"saved merged checkpoint (best val {best_val:.4f} vs base {base_val:.4f})")


if __name__ == "__main__":
    main()
