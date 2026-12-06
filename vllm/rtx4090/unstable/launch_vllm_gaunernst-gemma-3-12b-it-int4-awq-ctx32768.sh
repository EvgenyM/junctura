#! /bin/bash
source env/secrets.env
docker run --runtime nvidia --gpus all -v ~/.cache/huggingface:/root/.cache/huggingface --env HUGGING_FACE_HUB_TOKEN="${HF_TOKEN}" -p 8000:8000 --name junctura-vllm --ipc=host -dit junctura-vllm --model gaunernst/gemma-3-12b-it-int4-awq --dtype float16 --tensor-parallel-size 1 --max-model-len 32768 --max_num_seqs 1 --gpu_memory_utilization 0.95

