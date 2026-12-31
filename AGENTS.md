# DataLabeling

请先阅读 [AGENT.md](AGENT.md)。默认执行 `bash deploy.sh`，会校验并还原仓库发布的模型，根据显卡自动选择 GPU 或 CPU。验证可用 `bash deploy.sh test` 和 `bash deploy.sh full --check-models`。仅使用用户指定的真实录制，保持源文件只读。请勿提交本地模型缓存、训练中间产物、账号、数据库、导出物或密钥。
