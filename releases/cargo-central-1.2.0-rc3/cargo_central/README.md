# Cargo Studio 中心标注工作台

标注员登录浏览器后，打开已指派的任务即可使用 Cargo Studio 1.1.0。服务器在独立的虚拟显示上运行旧版 Qt 窗口，接收鼠标、滚轮和键盘事件，把工作台画面发回浏览器。PCD、原始照片、逐点标签、候选掩膜、模型权重及导出文件保存在服务端。画面可以被截屏。

## 标注和提交

| 操作 | 行为 |
| --- | --- |
| 三维浏览 | 左拖旋转，右拖或中拖平移，滚轮缩放。可调点径，切换俯视、正视、侧视、按高度或强度着色。浏览器上方的全屏按钮可放大整个工作台。 |
| 修改点类 | 点击“画刷”后，在三维视图上方拖动滑块或输入 1–100 px 半径；Ctrl 加滚轮可按 1 px 微调。也可使用多边形、可见点自由套索或带旋转角的立方体。套索拖完先预览，选择类别后点击“应用到选区”。局部裁剪约束可操作点。 |
| 二维和模型 | 切换机位，绘制正负提示框、增减掩膜或运行单路、双路 SAM 3。橙色为可写候选，粉色为类别冲突。已标点保护、候选接受、撤销和重做沿用旧版。模型设置可调整掩膜阈值。 |
| 参考标注 | 在浏览器上方选择当前机位、当前帧对应的 Appen JSON 或单类二值 PNG，按旧版校验后载入。 |
| 保存 | Ctrl+S 保存标签、提示框和待确认掩膜，修改也会自动保存。不同登录会话同时改动时检查修订号；遇到写入冲突，可用“重新载入草稿”读取中心版本。撤销历史只在当前编辑会话内保留。 |
| 导出 | 当前帧全部归类后可点击“导出 PCD”。服务端写入数据目录下的 exports/小包编号/帧号-r修订号.pcd，保留原始点序、已有字段和逐点 label_id。 |
| 送审 | 点击“提交当前帧”。多帧新任务会把已完成的当前帧单独送审，其余帧留在草稿。也可从“审核”菜单提交已完成的整包。曾按整包送审的多帧任务被驳回后沿用原包重提，保留版本对照。 |
| 处理驳回 | 在“操作与验收反馈”定位原提交版本的批注，查看文字和区域，再点“返回标注草稿”修正。 |

## 部署

发布目录已包含配套的 cargo_central 和 cargo_studio 1.1.0，请从发布目录运行。在 Linux 服务器安装支持 OpenGL 的 Xvfb、Mesa、Qt XCB 系统依赖（含 libxcb-cursor0）、中文字体，以及 1.1.0 的 NumPy、Pillow、PyQt6、PyYAML 运行依赖和 python-xlib 0.33。旧版离线 SAM 运行器、权重和 CUDA 驱动也部署在服务器。沿用旧版环境配置 CARGO_SAM3_PYTHON 和 CARGO_SAM3_CHECKPOINT。工作站使用支持 Pointer Events 的桌面浏览器。

使用系统安装的依赖时，Xvfb 应在 PATH 上。也可用 CARGO_DISPLAY_RUNTIME 指定私有运行目录，其中的 Xvfb、qt-runtime/ 和 qt-libs/ 分别用于虚拟显示程序、Python 包和系统库。默认到数据目录上一级查找。

```bash
python -m cargo_central --data /srv/cargo-central user admin admin
python -m cargo_central --data /srv/cargo-central user alice annotator
python -m cargo_central --data /srv/cargo-central user qa@example.org reviewer
python -m cargo_central --data /srv/cargo-central import /srv/incoming/package-a A包 alice qa@example.org
python -m cargo_central --data /srv/cargo-central serve --host 0.0.0.0 --cert server.pem --key server.key
```

在工作站打开证书对应的 HTTPS 地址，默认端口 8767。单机试用可省略 serve 后的参数，经 http://127.0.0.1:8767 登录。首位管理员由服务器运维开通。管理员登录浏览器后可在“账号与权限”开通、停用、重新启用或调整角色。运维也可用 `disable 用户名` 停用账号。

## 数据和权限

中心导入沿用旧版任务读取器，支持文件夹、任务 ZIP、ASCII / binary / binary_compressed PCD、内嵌 label_id 和 .label 初始标签。类别配置须包含未标注 0 和正式类别 1 至 6。照片按帧匹配。无标定机位可作照片参考，有标定机位使用对应的内外参进行投影。采集 ZIP 含多个会话时，可在导入命令末尾加 `--session 会话清单路径`。数据导入、账号、指派和标定由中心管理。变更标定时导入修订包以供对照。

服务端按账号、任务指派和任务状态核验访问。草稿与候选一起提交到 SQLite，验收使用冻结版本。验收员可通过、挂起、恢复验收、圈选问题或附当前视图截图，并填写问题说明后驳回。管理员可重新指派。文件系统数据目录与备份应仅对服务账号开放，磁盘静态加密由部署环境提供。

## 检查

```bash
python -m unittest cargo_central.test_flow cargo_central.test_permissions
```

中心回归覆盖跨包权限、过期草稿、候选重载、已标注 PCD 导入与导出、部分完成时阻止送审、单帧并行验收、冻结版本以及驳回重提。原版工具和模型回归位于 cargo_studio/tests。
