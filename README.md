# DataLabeling V2 模型文件

这里保存 [主程序](https://github.com/AlanDerp/DataLabeling/tree/main) 所需的推理权重。请在 main 分支运行 `bash deploy.sh full`，程序会自动获取模型、核对 SHA-256 并在本机构建 TensorRT 引擎。手动下载本分支 ZIP 时，请先解压后将 `CARGO_MODEL_SOURCE` 指向包含本文件的目录。

- [SAM 3](https://huggingface.co/facebook/sam3) 的权重来自修订 `3c879f39826c281e95690f02c7821c4de09afae7`。使用及再分发遵循 [SAM License](models/sam3/LICENSE)。分片按编号顺序拼接可逐字节还原原始 safetensors 文件。
- `models/dust/dust.onnx` 是本项目训练的距离图网络，`models/dust/fusion.pt` 是双帧融合模型。配套的归一化参数保留在 [主程序](https://github.com/AlanDerp/DataLabeling/blob/main/dust_elevation/local_config.json)。
- `reference/rtx4070ti-super-trt10.13.3.9/dust_fp16.engine` 仅供相同环境复核。同目录下的 `original.engine` 是生成历史结果的原始引擎。匹配 RTX 4070 Ti SUPER 和 TensorRT 10.13.3.9 时优先使用该文件，其他设备在本机从 ONNX 构建。
