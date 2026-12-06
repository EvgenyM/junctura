#! /bin/bash
source env/secrets.env
docker run --runtime nvidia --gpus all -v ~/.cache/huggingface:/root/.cache/huggingface --env HUGGING_FACE_HUB_TOKEN="${HF_TOKEN}" -p 8000:8000 --name junctura-vllm --ipc=host -dit junctura-vllm --model meta-llama/Llama-3.1-8B-Instruct --max_model_len 16384
