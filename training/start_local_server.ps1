# One-click BossFlow Local Small Model OpenAI-Compatible GPU Server (via WSL2 CUDA llama-server)
# Exposes http://127.0.0.1:11434/v1/chat/completions (model alias: bossflow-local)
param(
    [int]$Port = 11434,
    [int]$CtxSize = 8192,
    [int]$GpuLayers = 99
)

Write-Host "[BossFlow] Starting Qwen2.5-3B SFT+GRPO (Q4_K_M, 1.8GB) GPU server on http://127.0.0.1:$Port/v1 ..." -ForegroundColor Cyan
$WinGguf = Join-Path $PSScriptRoot "models\bossflow-local-3b\bossflow-local-3b-Q4_K_M.gguf"
$WinGgufUnix = ($WinGguf -replace '\\', '/') -replace '^([A-Za-z]):', { '/mnt/' + $_.Groups[1].Value.ToLower() }
wsl -d Ubuntu-24.04 -- bash -lc "MODEL_PATH=`$HOME/bossflow-outputs/gguf_gguf/master.Q4_K_M.gguf; [ -f `"`$MODEL_PATH`" ] || MODEL_PATH='$WinGgufUnix'; LD_LIBRARY_PATH=`$HOME/.unsloth/llama.cpp:`$LD_LIBRARY_PATH `$HOME/.unsloth/llama.cpp/llama-server --model `"`$MODEL_PATH`" --alias bossflow-local --host 0.0.0.0 --port $Port -c $CtxSize -ngl $GpuLayers"
