# BossFlow 本地专属小模型（SFT + GRPO）训练与部署指南

本目录针对你本机实测硬件（**AMD Ryzen 9 6900HX + 32 GB RAM + RTX 3070 Ti Laptop 8 GB VRAM + WSL2 Ubuntu-24.04**）定制，训练聚焦以下核心能力（已按计划跳过 Agent 工具调用）：

1. **任务 A1 (`jd_extract`)**：全行业 JD 职责 / 任职要求 / 加分项原子化抽取、动态目录对齐及简历证据定位；
2. **任务 A2 (`resume_extract`)**：全行业个人简历行级溯源原子能力识别；
3. **任务 C (`job_structured_eval`)**：基于证据链的结构化岗位精评诊断与 2 条 ≤80 字不虚构 Boss 打招呼话术（后端自动渲染为完整 A~G 精评报告）。

---

## 第 1 步：生成多行业蒸馏训练数据集（Windows 或 WSL2 均可）

从你本机 SQLite 岗位库采样真实 JD + 10 类跨行业规范/混写/模糊种子 JD + 多行业合成候选人简历（**不含你的个人真实隐私简历**），并通过当前在 BossFlow 设置页配置的教师大模型生成带拒绝采样（自动剔除任何引文幻觉）的黄金样本：

```powershell
# 1) 离线导出多任务 Prompt 池（0 API 消耗）
python -m training.build_dataset --export-prompts --max-real-per-db 80

# 2) 调用当前已配置的云端教师模型蒸馏并自动过滤脏样本（建议首轮先跑 300~500 条）
python -m training.build_dataset --distill --limit 400 --workers 4
```

生成产物位于 `training/datasets/`（已被 `.gitignore` 忽略）：
- `sft_train.jsonl`：通过零幻觉硬校验的 SFT 样本
- `grpo_train.jsonl`：用于强化训练的 Prompt + 元数据校验集合
- `eval_holdout.jsonl`：10% 独立留出测试集

---

## 第 2 步：初始化 WSL2 `Ubuntu-24.04` 训练环境（仅首次执行一次）

打开终端进入 WSL2：

```bash
wsl -d Ubuntu-24.04
cd /mnt/d/Project/BossSpider/new
bash training/setup_wsl_env.sh
```

---

## 第 3 步：本机 3070 Ti (8GB) 执行 QLoRA SFT 与 GRPO 强化训练

> **显存提示**：启动阶段二 GRPO 前，建议先退出 Windows 后台占用显存的程序（如 Steam、多余浏览器窗口），释放约 800~900 MB WDDM 显存。

```bash
source ~/.venvs/bossflow-train/bin/activate
cd /mnt/d/Project/BossSpider/new

# 阶段一：4-bit QLoRA 监督微调（国内网络推荐加 --use-modelscope 走魔搭高速源）
python -m training.train_sft --base-model Qwen/Qwen2.5-3B-Instruct --use-modelscope

# 阶段二：五维可程序化验证奖励 GRPO 强化训练（已预设 use_vllm=False, G=4 防 8GB OOM）
python -m training.train_grpo --sft-adapter training/outputs/sft-lora

# 合并并导出 4-bit Q4_K_M GGUF 模型与 Ollama Modelfile
python -m training.export_gguf --adapter training/outputs/grpo-lora
```

---

## 第 4 步：一键启动本地 GPU 推理服务并接入 BossFlow

已导出的量化模型位于 `training/models/bossflow-local-3b/bossflow-local-3b-Q4_K_M.gguf`（`1.8 GB`）。

1. **方式 A（推荐，免安装 Ollama，直接复用 WSL2 CUDA 13 `llama-server` 显卡加速）**：
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\training\start_local_server.ps1
   ```
   服务监听在 `http://127.0.0.1:11434/v1`（模型别名 `bossflow-local`，8192 上下文窗口，全层 GPU 卸载，显存占用约 2.6 GB，**请保持 `repeat_penalty=1.0` 以确保简历/JD 原文引文 100% 精确逐字对齐**）。

   **方式 B（如已安装 Windows Ollama）**：
   ```powershell
   ollama create bossflow-local -f training/models/bossflow-local-3b/Modelfile
   ```
2. 跑独立保留测试集基准评测（检验一次 JSON 成功率与零幻觉率）：
   ```powershell
   python -m training.evaluate_local --api-base http://127.0.0.1:11434/v1 --model bossflow-local --api-key ollama
   ```
3. 打开 BossFlow **「系统设置 → LLM 服务 → 新增配置」**，点击 `Ollama (Local)` 预设（`Base URL` 为 `http://127.0.0.1:11434/v1`），模型名填 `bossflow-local`（API Key 填 `ollama` 或任意非空值）：
   - 可仅设为 **「抽取 / 解析模型」**（本地负责 JD 职责/要求抽取、能力目录对齐与简历能力识别，云端负责长文润色）；
   - 或同时设为 **「抽取 / 解析模型」** 与 **「评估 / 写作模型」** 实现 **100% 本地脱云运行**（后端 `llm_evaluation_service.py` 会自动识别 `bossflow-local` 切换至训练同源紧凑协议，并将结构化诊断 JSON 自动渲染为标准 A~G 精评报告与 2 条 ≤80 字 Boss 打招呼草稿）。
