#! /bin/bash
source env/secrets.env
docker run --runtime nvidia --gpus all -v ~/.cache/huggingface:/root/.cache/huggingface --env HUGGING_FACE_HUB_TOKEN="${HF_TOKEN}" -p 8000:8000 --name junctura-vllm --ipc=host -dit junctura-vllm --model google/gemma-3-1b-it
