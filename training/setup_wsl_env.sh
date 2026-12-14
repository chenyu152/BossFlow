#!/usr/bin/env bash
# Setup isolated WSL2 Ubuntu-24.04 training environment for RTX 3070 Ti Laptop (8GB VRAM + 32GB RAM)
set -euo pipefail

VENV_DIR="${HOME}/.venvs/bossflow-train"
PIP_MIRROR="https://pypi.tuna.tsinghua.edu.cn/simple"

echo "[1/4] Creating Python virtual environment at ${VENV_DIR} ..."
mkdir -p "${HOME}/.venvs"
if [ ! -f "${VENV_DIR}/bin/pip" ]; then
    rm -rf "${VENV_DIR}"
    python3 -m venv --without-pip "${VENV_DIR}"
    curl -sSL https://bootstrap.pypa.io/get-pip.py | "${VENV_DIR}/bin/python" - -i "${PIP_MIRROR}"
fi
source "${VENV_DIR}/bin/activate"

echo "[2/3] Installing PyTorch, Unsloth, TRL, ModelScope, and CMake (for GGUF export) ..."
pip install -i "${PIP_MIRROR}" --upgrade pip wheel setuptools cmake
pip install -i "${PIP_MIRROR}" unsloth unsloth_zoo trl peft accelerate bitsandbytes datasets transformers sentencepiece protobuf modelscope requests

echo "[3/4] Verifying CUDA, Unsloth & RTX 3070 Ti BF16 readiness ..."
python -c "import torch, unsloth, trl; assert torch.cuda.is_available(), 'CUDA unavailable'; print('GPU:', torch.cuda.get_device_name(0), '| BF16:', torch.cuda.is_bf16_supported(), '| Torch:', torch.__version__, '| TRL:', trl.__version__)"

echo "[4/4] Pre-downloading Qwen/Qwen2.5-3B-Instruct base weights via ModelScope ..."
python -u -c "from modelscope import snapshot_download; p = snapshot_download('Qwen/Qwen2.5-3B-Instruct'); print('BASE_MODEL_READY:', p)"
echo "[OK] WSL2 training environment and base model ready!"

