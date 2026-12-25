# AutoLabel Web

> 半自动目标检测标注系统（Web 版） · 自动预标注 / 人工校正 / 三角色审核 / 多格式导出

基于 Python 标准库 HTTP 服务的轻量级半自动图像标注系统，支持模型预标注、人工校正、三角色审核工作流、多格式导入导出、设置中心与视频抽帧。无桌面端依赖，开箱即用。

- 当前版本：**v1.0.0**
- 技术栈：Python ≥ 3.10、标准库 `ThreadingHTTPServer`、原生 HTML/CSS/JS、OpenCV、NumPy、PyYAML；可选 Ultralytics YOLO 权重推理
- 离线默认检测器：`geometric-v1`（HSV 颜色分割 + 轮廓特征 + NMS），无需 GPU 与模型权重即可运行

## 快速开始

```bash
pip install -r requirements.txt
python app/server.py 8765
```

打开 <http://127.0.0.1:8765/>（若端口被占用可换端口，如 `python app/server.py 8767`）。

默认账号（PBKDF2 加盐哈希存于 `workflow/users.json`）：

| 账号 | 密码 | 角色 |
|:---|:---|:---|
| `admin` | `admin123` | 管理员 |
| `initial` | `initial123` | 初审员 |
| `reviewer` | `reviewer123` | 复核员 |

## 页面与功能

| 页面 | 路径 | 功能 |
|:---|:---|:---|
| 标注工作台 | `/` | 图片列表（按名称/置信度排序、分数角标）、画框/移动/缩放/改类、单图与批量自动标注、高置信直确、全部确认 |
| 审阅中心 | `/admin.html` | 三角色权限、7 阶段工作流、哈希链审计、版本快照与回退、用户管理 |
| 设置中心 | `/settings.html` | 模型上传/注册/结构查看/设为当前、自动标注阈值、训练模板、导出配置、项目配置、修改密码 |

**其他能力**：YOLO/COCO/labelme/ImageFolder 标注导入（skip/overwrite/merge）、6 格式导出并打包 zip、置信度旁车与 `approved` 阶段过滤、视频抽帧导入（interval/target_fps/max_frames）、示例项目切换与图片上传。

## 目录结构

```
app/            Web 服务与后端（server / auth / detector / settings / store / workflow / projects / safepath）
web/            原生前端页面与脚本（index / admin / settings）
core/           Web 所需纯领域核心（标注模型、格式导入导出、视频抽帧、模型结构解析）
utils/          原子写与文件系统辅助
.github/workflows/ci.yml   GitHub Actions 持续集成
images/ labels/ project.json   示例项目数据
workflow/       用户、审计事件哈希链、版本快照与导入导出临时目录
projects/       用户自建项目目录（运行时数据，不入库）
test_*.py       四个仅用标准库的端到端测试脚本
```

## 测试

先启动服务，再分别执行（默认访问 `http://127.0.0.1:8765`；其他端口通过 `AL_BASE` 指定，`AL_ROOT` 可指定工程根目录）：

```bash
export AL_BASE=http://127.0.0.1:8765
python test_api.py        # 11 项：接口/自动标注/去重
python test_security.py   # 16 项：路径穿越与上传边界
python test_features.py   # 35 项：设置中心/导入导出/视频抽帧/改密
python test_workflow.py   # 19 项：角色权限/工作流/哈希链/版本快照
```

共 81 项检查。GitHub Actions 会在每次 `push` / `pull_request` 到 `main` 时自动执行编译检查与上述测试。

## 版本管理与迭代约定

1. 主分支 `main` 只接受可发布版本；功能开发从 `main` 切 `feature/xxx` 分支，验收后合并。
2. 每次发布更新 `CHANGELOG.md`，提交后打语义化标签：`git tag v1.1.0`（新增功能）、`v1.0.1`（修复）。
3. 运行时数据（`projects/`、`settings.json`、`workflow/tmp_import/`、`workflow/exports/`、`images/` 中用户新增图片）不入库，见 `.gitignore`。
4. 推送到 GitHub：`git remote add origin <仓库地址> && git push -u origin main --tags`。
