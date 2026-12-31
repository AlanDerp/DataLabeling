# DataLabeling · Cargo Studio V2

浏览器端点云与图像标注平台。支持 SAM 3 图像分割、双帧点云扬尘分割、逐点语义、区间标注、任务派发、冻结送审、逐帧复核与 PCD / ZIP 交付。

## 一键启动

Linux x86_64，推荐 Python 3.11、venv 和 pip。首次需要联网。已下载 [源码包](dist/DataLabeling-v2.zip) 时，解压后在根目录运行最后一行即可。

```bash
git clone --depth 1 https://github.com/AlanDerp/DataLabeling.git
cd DataLabeling
bash deploy.sh
```

启动脚本从同仓库 [models-v2 分支](https://github.com/AlanDerp/DataLabeling/tree/models-v2) 自动获取约 3.45 GB 模型及配置，逐片校验并合并 SAM 3，安装推理依赖。已完成的分片可以在重启后复用。根据 NVIDIA 显卡及空闲显存自动选择 GPU 或 CPU。SAM 3 在显存耗尽时会自动在 CPU 上重试。无需手动找权重、输入模型下载令牌或安装 Git LFS。

打开 [标注工作台](http://127.0.0.1:8789/) 或 [任务中心](http://127.0.0.1:8789/team.html)。首次启动生成 24 帧合成数据，三角色随机密码保存在本机 `.runtime/demo-state/demo-accounts.tsv`。按 Ctrl+C 停止，重新执行同一命令可继续标注。

| 操作 | 命令 |
| --- | --- |
| 启动全部功能 | `bash deploy.sh` |
| 强制使用 CPU 推理 | `CARGO_BACKEND=cpu bash deploy.sh` |
| 只做手工标注，不下载模型 | `bash deploy.sh run` |
| 仅下载并校验权重 | `bash deploy.sh models` |
| 实测扬尘、文本和点选推理后退出 | `bash deploy.sh full --check-models` |
| 测试标注、导出与审核流程 | `bash deploy.sh test` |
| 接入已有录制 | `CARGO_DATA=/srv/recordings bash deploy.sh` |

[部署与复现手册 AGENT.md](AGENT.md) · [标注与验收操作指南](cargo_glass_v2/README.md) · [模型校验清单](models.sha256)

## 模型与版本

SAM 3 使用 [Meta 的 SAM License](https://github.com/AlanDerp/DataLabeling/blob/models-v2/models/sam3/LICENSE)。原始模型修订及许可随权重提供。扬尘网络使用 dust.onnx 和 fusion.pt。原始 RTX 4070 Ti SUPER 引擎通过 285 帧逐点复核。其他 GPU 的重建引擎及 CPU 推理存在少量数值差异，详见 [复验结果](AGENT.md#复验结果)。

工作台基于 2026-12-25 的 Cargo Studio V2 快照，包含省流复核和断点续传。任务中心、几何计算和 PCD 兼容模块来自 `releases/cargo-central-1.2.0-rc3`，保留 [上游许可说明](releases/cargo-central-1.2.0-rc3/cargo_studio/packaging/licenses/上游说明.txt)。真实录制、历史任务、账号和标注成果均保留在原部署环境。
