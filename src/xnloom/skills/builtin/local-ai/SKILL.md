---
name: local-ai
description: "Choose, run and speed up language models on your own hardware: memory, quantisation, context, GPU use."
license: Apache-2.0
compatibility: "Any agent that reads the Agent Skills format. Written for xnloom 0.1 and later."
metadata:
  version: "1.0.1"
  author: Xnett
  category: Local AI
  permissions: "read, run"
  triggers: ["local model", "ollama", "llama.cpp", "vllm", "gguf", "quantization", "quantisation", "vram", "mlx", "tokens per second"]
---
# Models on your own hardware

Facts first: GPU and free memory (`nvidia-smi`, `rocm-smi`, or unified memory on Apple), main memory, the model's exact name and file, the context asked for.

- **Will it fit?** Weights take about parameters x bits / 8: 8 billion at 4 bits is 4 to 5 GB. Add the context's memory, which grows with its length and
  with each parallel request, and leave one or two GB free. A mixture-of-experts model needs memory for all experts but is as fast as its active part.
- **Quantisation:** 4 bits (Q4_K_M or similar) is the usual choice; 5 or 6 when there is room. Below 4, quality falls quickly, first in code and tools.
  A larger model at 4 bits usually beats a smaller one at 8.
- **Slow?** Check where the layers are: partly on the CPU costs most. Then too much context, another program on the GPU, or no prompt cache. Measure reading
  the prompt and writing the answer separately; they have different limits.
- **Forgets or ignores instructions?** The context may be cut: some servers default to a few thousand tokens without saying so.
- **Tools are not called, or answers have odd markers:** the chat template is wrong or missing. Use the model's own.

Compare models on the user's own ten to twenty tasks, with the same settings, more than once. Public rankings say little about one person's use.
Do not expose a model server to the network without authentication.
