# DataLabeling · Cargo Studio V2

浏览器端点云与图像标注平台。支持逐点语义、独立扬尘标签、区间标注、任务派发、冻结送审、逐帧复核与 PCD / ZIP 交付。可选 SAM 3 图像分割及双帧点云扬尘推理。

## 启动

在 Linux x86_64 上准备 Python 3.11、venv 和 pip，首次安装需要访问软件源。在仓库根目录执行

```bash
bash deploy.sh
```

打开 [标注工作台](http://127.0.0.1:8789/) 或 [任务中心](http://127.0.0.1:8789/team.html)。首次启动生成 24 帧合成数据，三个角色的随机密码只保存在本机 `.runtime/demo-state/demo-accounts.tsv`。按 Ctrl+C 停止，重新执行同一命令可继续标注。

| 目标 | 命令 |
| --- | --- |
| 仅准备环境和数据 | `bash deploy.sh init` |
| 在临时目录验证 HTTP、导出和三角色流程 | `bash deploy.sh check` |
| 运行平台和任务中心测试，再做 HTTP 验收 | `bash deploy.sh test` |
| 接入已有 DustCloud 录制 | `CARGO_DATA=/srv/recordings bash deploy.sh` |
| 准备好授权模型后启动 GPU 模式 | `bash deploy.sh full` |

[部署与复现手册 AGENT.md](AGENT.md) · [标注与验收操作指南](cargo_glass_v2/README.md)

## 版本与范围

本次发布基于 2026-12-25 的 Cargo Studio V2 工作区快照，包含同日更新的复核页面、省流投影和断点续传。任务中心、几何计算和 PCD 兼容模块来自 `releases/cargo-central-1.2.0-rc3`。保留该发行版自身的校验清单及 [上游许可说明](releases/cargo-central-1.2.0-rc3/cargo_studio/packaging/licenses/上游说明.txt)。默认入口使用 V2 网页服务，无需并行启动 RC3 服务或旧版工作台。

公开包提供源码、推理适配、构建脚本、测试与合成样例生成器。真实录制、历史任务、账号、标注成果、模型权重和设备专用引擎由部署方单独保管。没有模型也能完成手工标注与审核。合成数据仅用于功能验证。
