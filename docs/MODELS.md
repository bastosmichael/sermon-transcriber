# Models & hardware

## Model sizes (faster-whisper)

| Model | Relative speed | Quality | Notes |
|-------|----------------|---------|-------|
| `tiny` / `tiny.en` | fastest | low | quick previews |
| `base` / `base.en` | fast | good | default for large libraries |
| `small` | medium | better | recommended when time allows |
| `medium` | slow | high | GPU preferred |
| `large-v3` | slowest | best | GPU strongly recommended |

English-only variants (`.en`) are slightly better for English-only corpora.

## Compute types

| Type | When |
|------|------|
| `int8` | Default CPU throughput |
| `int8_float32` | CPU accuracy compromise |
| `float16` | CUDA GPUs |
| `float32` | max quality / debug |

## Parallelism tips

- Prefer **multiple workers** with moderate `--cpu-threads` over one worker with all cores.
- Set `OMP_NUM_THREADS` / `MKL_NUM_THREADS` equal to `--cpu-threads` to avoid oversubscription.
- First run downloads model weights (cached under Hugging Face home).

```bash
export HF_HOME=$PWD/.sermon_transcriber/hf_cache
export WHISPER_MODEL=base
export WHISPER_CPU_THREADS=3
export OMP_NUM_THREADS=3
sermon-tx run --dir ./library --workers 4 --detach
```
