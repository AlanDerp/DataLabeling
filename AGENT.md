# DataLabeling 部署与复现

## 一键运行

使用 Linux x86_64、Bash 和 Python 3，推荐 CPython 3.11、venv、pip。脚本支持 3.10 至 3.12。仅有其他 Python 版本时，脚本尝试通过 uv 在项目目录安装 3.11。首次启动自动获取模型并安装推理依赖，请先确认包源、磁盘及网络可用。已有仓库或解压目录时，直接在根目录运行 `bash deploy.sh`。

```bash
git clone --depth 1 https://github.com/AlanDerp/DataLabeling.git
cd DataLabeling
bash deploy.sh
```

等待打印 [工作台地址](http://127.0.0.1:8789/)。默认仅监听本机，启动进程留在前台。需要后台运行时，可用下列命令替代最后一行。先确认端口空闲。

```bash
umask 077
mkdir -p .runtime
nohup bash deploy.sh >.runtime/server.log 2>&1 </dev/null &
echo $! >.runtime/server.pid
tail -f .runtime/server.log
```

在另一终端执行 `curl -fsS http://127.0.0.1:8789/ -o /dev/null` 检查页面。默认录制编号为 `20260101_120000`，共 24 帧。工作台可直接编辑。进入 [任务中心](http://127.0.0.1:8789/team.html) 时用本地文件 `.runtime/demo-state/demo-accounts.tsv` 中的账号。三列依次为用户名、角色、随机密码。该文件权限为 600，重复启动保留账号和草稿。不要在聊天、日志或提交中输出密码、访问码和会话信息。

前台按 Ctrl+C 停止。后台先用 `ps -fp "$(cat .runtime/server.pid)"` 确认仍是本次启动的服务，再运行 `kill "$(cat .runtime/server.pid)"`。端口占用时用 `CARGO_PORT=8799 bash deploy.sh`，不要停止其他服务。

## 校验压缩包

若从仓库的 `dist/` 获取交付包，在该目录运行 `sha256sum -c DataLabeling-v2.zip.sha256`，然后在空目录解压 `DataLabeling-v2.zip`，进入其中的 `DataLabeling/`。维护者可以在已提交的源码仓库根目录执行 `bash tools/package.sh`，它只打包 Git 已跟踪的源码并排除 `dist/`。

如需将源码和模型一起交给另一台机器，可在仓库根目录执行以下命令。生成的 ZIP 可独立解压，包含模型及原始引擎，首次安装 Python 依赖仍需包源。不要把本地环境或工作目录整体压缩。

```bash
bash deploy.sh models
bash deploy.sh models --original-engine
.venv/bin/python tools/bundle_models.py ../DataLabeling-v2-full.zip
```

## 验收

```bash
bash deploy.sh test
```

测试使用自己的临时数据库和随机回环端口，结束时自动关闭。预期结果是 4 项模型还原测试、30 项 V2 测试和 5 项 RC3 测试均显示 OK，最后一行以 `PASS  HTTP` 开头。缺失 SAM 解释器的负向测试会主动打印一次启动失败信息。只做快速验收可用 `bash deploy.sh check`。上述功能测试均使用临时目录且不下载模型。运行 `bash deploy.sh full --check-models` 单独验收真实推理，或运行 `.venv/bin/python tools/smoke.py --models` 联合验收推理接口与三角色流程。

1. 打开时间轴，选择点云，用 L 套索和数字 7 选择扬尘，按 Enter 应用。刷新后确认改动仍在。
2. 按 I 和 O 选择帧区间，标为 clear 或 dust。点击「导出并提交」，选择整包，检查状态目录的 `exports/`。
3. 用演示验收员在独立浏览器会话打开专项复核。可查看冻结快照、标记问题、挂起和驳回。通过前需补齐帧标签并逐帧核对。
4. 验证常规三角色流程时，从工作台打开任务中心，以管理员身份派发小包。标注员完成语义分类后送审，验收员通过后生成交付包。

可选浏览器回归需要 Node.js 和 Playwright。安装后在仓库根目录运行

```bash
npm install --no-save --package-lock=false playwright@1.62.1
npx playwright install chromium
node cargo_glass_v2/check_submission.cjs
CARGO_TEST_REMOTE=1 node cargo_glass_v2/check_submission.cjs
```

已有 Chrome 可用 `CHROME_BIN` 指定可执行文件，省去安装 Chromium。第二次运行在本机模拟远程入口、缩略图失败和三维数据断点续传。旧版 `check_live.py`、`check_ui.cjs`、`check_projection.cjs`、`check_ground.cjs` 属于原始录制及模型环境的专项复验，部分依赖旧版 8788 服务和冻结掩膜，常规部署无需执行。

## 接入自己的录制

用绝对路径设置环境变量。输入目录只读。状态目录须可写，建议放在仓库外。下例中的账号名与邮箱应替换为实际用户。首次建库时逐条创建，终端会交互式读取密码。后续启动只需保留环境变量并执行最后一行。

```bash
export CARGO_DATA=/srv/recordings
export CARGO_STATE=/srv/datalabeling/state
bash deploy.sh center user admin admin
bash deploy.sh center user labeler annotator
bash deploy.sh center user qa@example.org reviewer
bash deploy.sh
```

外部数据模式不自动创建演示账号。只有一位启用的验收员时，录制专项提交自动派给该账号。存在多位时由管理员指定默认验收员。可用 `bash deploy.sh center import /srv/incoming/task.zip 任务名 labeler qa@example.org` 导入旧式小包。启动仍需至少一套可读取的 DustCloud 索引。

- `CARGO_DATA` 指向包含一个或多个 `full_calib_YYYYMMDD_HHMMSS/workspace/` 的父目录。每个 workspace 都有 `index.json`、`segments.json`、点云 NPZ 和可选 JPEG。只挂载可信输入。可对照 [生成器](cargo_glass_v2/demo.py) 和首次运行生成的 `.runtime/demo-data/`。
- 索引包含 `duration_s`、`gaps` 和有序的 `frames`。每帧用 `id`、`message_id`、`timestamp_ns`、`time_s`、`continuity`、`points`、`pose_valid`、`T_fixed_lidar`、`file`、`image_file`、`image_delta_ms`。NPZ 必须含 N×4 的 `xyzi` 及长度 N 的 `usable`、`robot`。无图时将 `image_file` 设为 null。分段文件有 `revision`、`segments`，每段有 `name`、`role`、`start`、`end`。
- 默认演示和外部状态分别在 `.runtime/demo-state`、`.runtime/external-state`。状态目录绑定输入根路径。不同数据源使用独立目录，禁止原地换掉同名录制。停服后备份整个状态目录和它引用的源文件。不要让多个服务同时写入同一库。
- 共享草稿位于 `edits.sqlite3`，任务、账号和复核元数据位于 `center/central.db`。保留整个 `center/` 及复核归档。正式交付在 `center/approved/`。历史迁移仅在有完整备份时单独评估 `migrate.py`，启动脚本不会自动迁移。
- 原批次全量回归可用 `CARGO_TEST_DATA=/srv/original/temp_20261119 bash deploy.sh test`，仅适用于原始 40 段、29,272 帧语料。其他数据请用默认合成测试并抽查本批次标定。

## 自动获取模型与选择设备

默认 `bash deploy.sh` 等价于 `bash deploy.sh full`。脚本校验 [12 个发布文件](models.sha256)，下载时固定使用 [models-v2 的已验证提交](https://github.com/AlanDerp/DataLabeling/tree/6dc96b93160e4a076453b5e39515570f291d3894)。完整克隆中已有对应 Git 对象时直接读取。浅克隆或 ZIP 从 GitHub 下载，不要求 Hugging Face 令牌或其他私有包。手工标注与审核可以直接运行 `bash deploy.sh run`，跳过整个模型安装过程。

| 文件 | 用途 |
| --- | --- |
| `models/sam3/model.safetensors` | SAM 3 文本、点和框提示分割。原文件 3,439,938,512 字节，由 [69 个分片](parts.sha256) 按编号还原。 |
| `models/sam3/` 下的配置、分词器、REVISION 和 LICENSE | 来自 [facebook/sam3](https://huggingface.co/facebook/sam3) 修订 `3c879f39826c281e95690f02c7821c4de09afae7`。使用和再分发遵循 [SAM License](https://github.com/AlanDerp/DataLabeling/blob/models-v2/models/sam3/LICENSE)。 |
| `models/dust/dust.onnx` | 双帧距离图去尘网络，配套参数在 `dust_elevation/local_config.json`。 |
| `models/dust/fusion.pt` | 逐点和鸟瞰特征融合，阈值取自权重。 |
| `models/dust/original.engine` | 匹配 RTX 4070 Ti SUPER 与 TensorRT 10.13.3.9 时自动取用，校验通过后加载。其他 GPU 从 ONNX 在本机生成 `dust_fp16.engine`。 |

**首次安装**需要连接 GitHub、PyPI 等包源，模型和依赖均缓存在本机。建议在安装前为 CPU 模式预留 12 GB，为 GPU 模式预留 40 GB，业务数据另计。CPU 首次推理及 GPU 首次构建引擎需要等待。脚本安装依赖到仓库内的隔离环境。再次启动时会校验模型并跳过已满足的依赖。

- 自动模式下，首张 NVIDIA 显卡报告至少 2 GiB 空闲显存且 CUDA 未被显式禁用时选择 GPU，否则使用 CPU。此门槛是启动策略。SAM 3 若在推理中耗尽显存，会释放自身缓存，在 CPU 上重试当前请求，后续请求继续使用 CPU，重启服务可重新选择 GPU。实测环境为 RTX 4070 Ti SUPER、驱动 620.85.02。GPU 扬尘使用 PyTorch 2.7.0+cu128、cuda-bindings 12.9.11、TensorRT 10.13.3.9。独立 SAM 进程使用 [requirements-sam.txt](requirements-sam.txt) 的版本。更换 GPU 或 TensorRT 后用 `CARGO_REBUILD_ENGINE=1 bash deploy.sh` 强制重建。只加载可信的模型和引擎。
- 无 NVIDIA 显卡或驱动不兼容时运行 `CARGO_BACKEND=cpu bash deploy.sh`。CPU 模式以 ONNX Runtime、SciPy 和 PyTorch FP32 执行同一组权重，支持 SAM 3 和扬尘分割。若需要显式选择 GPU，用 `CARGO_BACKEND=gpu`。
- 模型下载中断时直接重跑同一命令。脚本复核已落盘的完整分片，从第一个不完整分片继续，最终比对整文件 SHA-256。遇到已有文件摘要不匹配会停止，先将该文件移出模型目录再重试。不要覆盖自有权重。
- 无法连接 GitHub 时，可预先完整克隆本仓库，或解压 [模型分支 ZIP](https://github.com/AlanDerp/DataLabeling/archive/refs/heads/models-v2.zip) 后设置 `CARGO_MODEL_SOURCE` 指向包含 `models/` 和 `reference/` 的根目录。已有还原好的权重时可指定 `CARGO_DUST_MODELS`、`CARGO_SAM3_CHECKPOINT` 两个绝对目录。模型目录必须可写或已完整准备。
- 复用已有解释器时，用 `CARGO_CPU_PYTHON` 或 `CARGO_GPU_PYTHON` 指定后端，用 `CARGO_SAM3_PYTHON` 指定 SAM 环境。使用独立 TensorRT 模块目录时设置 `CARGO_TRT_LIBS`。环境变量中的路径均使用绝对路径。

## 复验结果

用 `cargo_glass_v2/compare_masks.py` 对照原批次 285 帧冻结掩膜，合计 26,747,125 个有效非自车点。结果衡量实现一致性，不能据此判断人工标注准确率。

| 推理方式 | 判尘点数 | 与冻结掩膜不同的点数 | 单帧最大差异点数 |
| --- | ---: | ---: | ---: |
| 原始 TensorRT 引擎 | 2,102,481 | 0 | 0 |
| 本机重新编译 TensorRT | 2,102,474 | 167 | 5 |
| CPU FP32 | 2,102,463 | 4,518 | 118 |

需要逐点复现历史结果时请使用原始显卡型号、TensorRT 版本及原始引擎。新建的 GPU 和 CPU 环境都已通过 HTTP 扬尘分割、SAM 3 文本及正点推理、草稿保存、派发、提交和验收测试。SAM 3 在切换点选模式时可能显示 tracker 检查点类型提示，本次两种模式均输出有效掩膜。源数据与冻结掩膜未公开。

## 运行边界与排查

- 默认只开放回环。共享时间轴允许本机使用者修改草稿。禁止将该端口直接暴露到公网。演示模式不启用外部入口。对外部录制，可在可信私网显式执行 `bash deploy.sh full --wifi "$LAN_CIDR"`，其中 `LAN_CIDR` 为本机私网 IPv4 和前缀。配置 `CARGO_WIFI_CERT`、`CARGO_WIFI_KEY` 启用局域网 HTTPS。Tailscale 专项复核用 `bash deploy.sh full --tailscale-review`，需本机已登录 Tailscale。访问码始终单独保管。
- 找不到 venv 时安装对应 Python 的 venv 组件，或设置 `PYTHON=/path/to/python3.11` 后在新目录运行。离线机器可预置 wheel 并设置 `PIP_NO_INDEX=1`、`PIP_FIND_LINKS=/srv/wheels`。设置 `CARGO_PYTHON` 会直接使用已有基础环境并跳过安装。
- 未找到工作区时检查输入根目录和完整文件名。投影偏移时核查实际相机标定和时间同步。默认试投影及地面高度假设来自原采集设备，不能直接作为新传感器的真实标定。
- SAM 或扬尘返回 503 时检查进程日志、模型目录、驱动和显存。可分别用 GPU 解释器运行 `cargo_glass_v2/check_models.py dust` 或 `cargo_glass_v2/check_models.py sam`。缺少模型时用 `bash deploy.sh run` 继续手工标注。
