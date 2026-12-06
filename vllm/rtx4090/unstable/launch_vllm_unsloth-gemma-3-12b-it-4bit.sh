#! /bin/bash
source env/secrets.env
docker run --runtime nvidia --gpus all -v ~/.cache/huggingface:/root/.cache/huggingface --env HUGGING_FACE_HUB_TOKEN="${HF_TOKEN}" -p 8000:8000 --name junctura-vllm --ipc=host -dit junctura-vllm --model unsloth/gemma-3-12b-it-bnb-4bit


# --max-model-len 8192 --tensor-parallel-size 1 --max_num_seqs 1 --dtype auto --gpu_memory_utilization 0.9
