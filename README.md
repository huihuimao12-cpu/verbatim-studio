# 声稿 · Verbatim Studio

![Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0078D6?style=flat-square)
![Python 3.10-3.12](https://img.shields.io/badge/Python-3.10%20~%203.12-3776AB?style=flat-square)
![License MIT](https://img.shields.io/badge/License-MIT-1F6E4E?style=flat-square)
![Offline Local AI](https://img.shields.io/badge/Engine-Faster--Whisper%20%2B%20PySide6-C4532D?style=flat-square)

**专为数小时超长录音打造的免费本地离线语音转文字桌面工具。**

无需上传云端、无需按小时付费、无需手动折腾 Python 或 FFmpeg。只要把长达数小时的课程讲座、会议记录或深度访谈拖进窗口，即可低内存流式转写不崩溃、自动过滤静音防重复乱码、支持随时暂停与断点续传，并一键导出排版美观的 **Word (`.docx`)、PDF、纯文本 (`.txt`) 或 Markdown (`.md`)** 书稿。

![宣纸暖白主工作台](docs/images/01-paper-light-workspace.png)

---

## 核心亮点

- **零前置折腾，双击自动补全环境**：首次双击 `run.bat` 会自动检测本机 Python 与显卡——**已有兼容 Python 则直接复用**，**没有则自动下载官方便携版 Python 3.12（免管理员权限）**；同时自动识别 NVIDIA 独显或纯 CPU 环境并安装精简依赖，无需手动装 FFmpeg 或 CUDA Toolkit。
- **数小时 GB 级大文件不崩溃**：原生支持拖入 `mp3 / m4a / wav / aac / flac / mp4 / mkv` 零拷贝直读；通过 FFmpeg 子进程按 5 分钟窗口流式解码（音频内存峰值恒定 10～20 MB），并在窗口尾部寻找说话呼吸停顿谷底无损切分，绝不把字词拦腰切断。
- **彻底治好长录音“静音复读幻觉”**：默认开启 Silero VAD 自动跳过茶歇、翻书与长静音段，配合跨段条件解耦、重复惩罚与简体中文标点引导，告别“谢谢观看 / 重复一句话几十遍”的崩溃体验。
- **每 5 分钟自动落盘 + 断点续传**：转写期间定时将已识别内容安全写入 `<原文件名>.part.txt`；支持随时点击暂停或意外断电恢复，下次拖入同一录音毫秒级校验进度，无缝续写不重跑。
- **编辑部纸感阅读 + 四格式书稿直出**：提供**宣纸暖白 / 深邃夜读**双主题与**雅黑现代 / 等线轻盈 / 书稿宋体**三套排版预设；流式听写与上滚改错互不抢夺光标，一键导出 `.txt`、标准 A4 Word `.docx`、矢量分页 `.pdf` 或 `.md`。

---

## 界面与导出效果预览

### 深邃夜读模式 & 断点续传守护
![深邃夜读与断点续传](docs/images/02-obsidian-dark-checkpoint.png)

### 导出的 A4 矢量 PDF 书稿效果
![导出 PDF 书稿预览](docs/images/03-exported-pdf-manuscript.png)

### 系统架构与流式数据管线
![系统架构图](docs/images/04-architecture.png)

---

## 快速开始（Windows 10 / 11 64位）

### 方式一：双击一键启动（最推荐，无需提前安装 Python / FFmpeg）

1. 点击页面右上角 **Code → Download ZIP** 下载并解压到任意**非系统盘可写目录**（例如 `D:\verbatim-studio`），或执行：
   ```powershell
   git clone https://github.com/huihuimao12-cpu/verbatim-studio.git
   cd verbatim-studio
   ```
2. 直接双击目录里的 **`run.bat`**。
3. **首次运行会自动完成环境检测与补装**：
   - **Python 检测**：若电脑已安装 Python `3.10～3.12`，直接跳过下载并创建独立 `.venv`；若未安装，自动下载官方便携版 Python 3.12（约 11 MB）解压到程序内部的 `.runtime\python`，不修改系统环境变量。
   - **硬件检测**：自动探测 NVIDIA 独立显卡与驱动版本——有支持 CUDA 12 的独显（驱动 `>= 525`）默认推荐安装 **CUDA 加速版**（免装 CUDA Toolkit）；无独显或轻薄本自动选择 **CPU 通用轻量版**（免下载 1.25 GB 无用显卡库）。
   - **后续启动**：配置完成后，以后每次双击 `run.bat` 都会直接无黑框秒开桌面窗口。

### 方式二：开发者命令行手动启动

```powershell
# 1. 创建并激活虚拟环境（需 Python 3.10 ~ 3.12）
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. 按显卡情况二选一安装依赖：
# 轻薄本 / 纯 CPU 用户（精简轻量，约 220 MB）
pip install -r requirements-cpu.txt

# NVIDIA 独立显卡用户（含 CUDA 12 动态运行库，免装 CUDA Toolkit）
pip install -r requirements-cuda.txt

# 3. 启动桌面应用
python app.py
```

---

## 模型规格与硬件参考

首次点击 **「开始纯文本转写」** 时会自动下载一次所选模型并永久保存在项目目录下的 `models\hub\`，之后即可**完全离线使用**（默认开启国内镜像加速 `hf-mirror.com`，若遇网络受阻会自动尝试切换 HuggingFace 官方源，海外用户也可取消勾选镜像开关）。

| 模型规格 | 下载体积 | 适用场景与硬件建议 | 参考速度（1 小时录音） |
| :--- | :--- | :--- | :--- |
| `small` | 约 480 MB | 纯 CPU 轻薄本、2GB/4GB 低显存显卡、日常清晰录音 | 独显 ~1–2 分钟 / CPU ~10–20 分钟 |
| `medium` | 约 1.5 GB | 均衡精准，适合中文会议、课程讲座与口音较重录音 | 独显 ~2–4 分钟 / CPU ~25–45 分钟 |
| `large-v3-turbo` | 约 1.6 GB | **6GB+ 显存 NVIDIA 独显首选**，旗舰精度与高速兼得 | 独显（如 RTX 4060）~2–3 分钟 |

---

## 项目目录结构

```text
verbatim-studio/
├── app.py                     # 应用主入口（挂载运行环境与高分屏桌面窗口）
├── run.bat                    # Windows 双击一键启动脚本（无环境自动引导，就绪后无黑框秒开）
├── scripts/
│   └── bootstrap.ps1          # 智能环境探测脚本（检测/自动安装便携 Python 3.12、探测 GPU 与装包）
├── requirements.txt           # 默认轻量依赖入口（指向 CPU 清单）
├── requirements-cpu.txt       # CPU 通用精简版依赖（PySide6-Essentials）
├── requirements-cuda.txt      # NVIDIA 独显 CUDA 12 加速版依赖
├── core/
│   ├── cuda_env.py            # 可写目录兜底、CUDA 动态库自动挂载与显存硬件探测
│   ├── ffmpeg_stream.py       # 容器头毫秒级时长探测、呼吸静音谷对齐与 FFmpeg 流式管道解码
│   ├── paragrapher.py         # 无时间戳自然段编排、全角标点规整与字幕幻觉清洗
│   ├── checkpoint.py          # .part.txt 增量落盘（fsync）与文件指纹断点续传管理
│   ├── transcriber.py         # Faster-Whisper 引擎调度、双源自动重试与推理期显存不足自动降级 CPU
│   └── exporter.py            # 四格式书稿级导出引擎（TXT / DOCX / PDF / Markdown）
├── ui/
│   ├── theme.py               # 宣纸暖白 / 深邃夜读双主题调色板与全局 QSS 样式表
│   ├── widgets.py             # 自绘矢量徽标、动态声波条、零拷贝拖拽音轨卡与纸感文档编辑器
│   └── main_window.py         # 主工作台界面与后台 QThread 异步信号流
├── tests/
│   └── test_core.py           # 核心模块离线单元测试（分段、静音切分、断点续传、四格式导出）
└── docs/images/               # 实机界面、导出效果与系统架构图
```

---

## 常见问题（FAQ）

- **Q：双击 `run.bat` 时 Windows 提示“已保护你的电脑”怎么办？**
  这是 Windows 对网络下载批处理脚本的常规 SmartScreen 提示，点击弹窗中的「更多信息 → 仍要运行」即可。所有源码与 `scripts/bootstrap.ps1` 均完全公开透明，可随时用记事本查阅。
- **Q：所有模型和缓存会占用我的 C 盘空间吗？**
  默认不会。程序会将虚拟环境（`.venv` / `.runtime`）、语音模型权重（`models/hub`）与临时缓存（`.temp`）全部锁定在你放置程序的当前目录下（例如 D 盘）。仅当你把程序放进了无写入权限的只读目录（如 `C:\Program Files`）时，才会自动回退至 `%LOCALAPPDATA%\VerbatimStudio`。
- **Q：需要手动安装 FFmpeg 吗？**
  不需要。依赖中已内置 `imageio-ffmpeg` 静态二进制兜底；如果你电脑里已经安装了系统全局 FFmpeg，程序会自动优先调用系统版。
- **Q：如何运行单元测试验证本地核心逻辑？**
  ```powershell
  .\.venv\Scripts\python.exe -m unittest discover -s tests -v
  ```

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。语音识别底层依托开源项目 [faster-whisper](https://github.com/SYSTRAN/faster-whisper) 与 [OpenAI Whisper](https://github.com/openai/whisper)。
