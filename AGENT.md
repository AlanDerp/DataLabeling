# DataLabeling 部署与复现

## 一键运行

使用 Linux x86_64、Bash、CPython 3.11 和带 pip 的 venv。基础脚本接受 Python 3.10 至 3.12。首次运行会从 Python 包源安装四个固定版本依赖。已有仓库或解压目录时，直接在根目录运行 `bash deploy.sh`。

```bash
git clone https://github.com/AlanDerp/DataLabeling.git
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

## 验收

```bash
bash deploy.sh test
```

测试使用自己的临时数据库和随机回环端口，结束时自动关闭。预期结果是 30 项 V2 测试、5 项 RC3 测试均显示 OK，最后一行以 `PASS  HTTP` 开头。缺失 SAM 解释器的负向测试会主动打印一次启动失败信息。只做快速验收可用 `bash deploy.sh check`。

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

## GPU 完整模式

权重由获授权的部署方提供。准备 NVIDIA 驱动、支持 CUDA 的 GPU、足够的磁盘空间及包源。推荐复用已验证的环境。公开仓库没有下载令牌，也不会自动获取受限权重。

1. 获取配套的私有文件 `DataLabeling-v2-models-private.tar`，将其保存在仓库外。它包含 SAM 3 Transformers 格式文件及许可、扬尘网络 ONNX 和融合权重。可在根目录执行以下命令。新机器首次运行会为本机 GPU 构建 TensorRT 引擎。

```bash
tar -xf /secure/DataLabeling-v2-models-private.tar models
sha256sum -c models.sha256
bash deploy.sh full
```

2. 手动提供模型时，把 `dust.onnx`、`fusion.pt` 放入 `models/dust/`。将已获授权的 SAM 3 模型目录放入 `models/sam3/`，含 `model.safetensors`、配置、预处理器、分词器文件与许可。验证的修订为 `3c879f39826c281e95690f02c7821c4de09afae7`。也可通过 `CARGO_DUST_MODELS` 和 `CARGO_SAM3_CHECKPOINT` 指定外部目录。引擎构建时扬尘模型目录需可写。
3. `full` 会在独立环境中安装 GPU 和 SAM 依赖，先对合成帧运行扬尘、文本和点选推理，成功才会启动服务。已备好环境时用下列配置跳过大型依赖安装。所有解释器路径应为绝对路径。

```bash
export CARGO_GPU_PYTHON=/opt/datalabeling/gpu/bin/python
export CARGO_SAM3_PYTHON=/opt/datalabeling/sam/bin/python
bash deploy.sh full
```

GPU 解释器需装基础依赖、PyTorch 2.7.0+cu128、cuda-bindings 12.9.11 和 TensorRT 10.13.3.9，单独安装 TensorRT 到目录时设置 `CARGO_TRT_LIBS`。SAM 工作进程验证环境为 Python 3.10、[requirements-sam.txt](requirements-sam.txt) 所列核心包，可用 `SAM_PYTHON` 指定创建其虚拟环境的基础解释器。GPU 或 TensorRT 版本变化时用 `CARGO_REBUILD_ENGINE=1 bash deploy.sh full`。只加载可信引擎和模型。

实测使用 RTX 4070 Ti SUPER 和已有独立 Python 环境，在目标机从 ONNX 重新构建引擎。原始录制 20261119_144849 的 6419 帧共有 92,977 个有效非自车点，检出 3,118 个扬尘点，与冻结结果逐点一致。SAM 3 文本及点选均返回有效掩膜。此结果用于接入核对。更换硬件或软件版本需重新验收。全新 GPU 环境的软件包下载与安装未做端到端验证。

## 运行边界与排查

- 默认只开放回环。共享时间轴允许本机使用者修改草稿。禁止将该端口直接暴露到公网。演示模式不启用外部入口。对外部录制，可在可信私网显式执行 `bash deploy.sh run --wifi "$LAN_CIDR"`，其中 `LAN_CIDR` 为本机私网 IPv4 和前缀。配置 `CARGO_WIFI_CERT`、`CARGO_WIFI_KEY` 启用局域网 HTTPS。Tailscale 专项复核用 `bash deploy.sh run --tailscale-review`，需本机已登录 Tailscale。访问码始终单独保管。
- 找不到 venv 时安装对应 Python 的 venv 组件，或设置 `PYTHON=/path/to/python3.11` 后在新目录运行。离线机器可预置 wheel 并设置 `PIP_NO_INDEX=1`、`PIP_FIND_LINKS=/srv/wheels`。设置 `CARGO_PYTHON` 会直接使用已有基础环境并跳过安装。
- 未找到工作区时检查输入根目录和完整文件名。投影偏移时核查实际相机标定和时间同步。默认试投影及地面高度假设来自原采集设备，不能直接作为新传感器的真实标定。
- SAM 或扬尘返回 503 时检查进程日志、模型目录、驱动和显存。可分别用 GPU 解释器运行 `cargo_glass_v2/check_models.py dust` 或 `cargo_glass_v2/check_models.py sam`。缺少模型时用基础模式继续手工标注。
