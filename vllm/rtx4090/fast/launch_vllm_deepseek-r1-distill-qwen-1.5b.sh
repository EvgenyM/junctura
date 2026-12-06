#! /bin/bash
source env/secrets.env
docker run --runtime nvidia --gpus all -v ~/.cache/huggingface:/root/.cache/huggingface --env HUGGING_FACE_HUB_TOKEN="${HF_TOKEN}" -p 8000:8000 --name junctura-vllm --ipc=host -dit junctura-vllm --model deepseek-ai/DeepSeek-R1-Distill-Qwen-1.5B --max_model_len 131072

