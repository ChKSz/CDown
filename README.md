# CDown - QQ / 网易云多平台音乐下载器

一个基于 PyQt6 的多平台音乐下载器。支持导入网易云和 QQ 音乐歌单，
也可以通过 ChKSz 搜索网易云或 QQ 单曲；下载完成后自动向 FLAC、MP3 等音频
文件嵌入歌曲信息、封面和歌词。

## 功能特点

- 支持网易云与 QQ 音乐歌单批量下载
- 支持 ChKSz 网易云与 QQ 单曲搜索和下载
- 两个平台分别使用原生音质参数
- 📝 自动嵌入歌词（含翻译）和封面
- ⚡ 多线程并发下载（可配置）
- 💾 断点续传支持
- 🎨 美观的深色主题界面

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 运行应用

```bash
python main.py
```

首次运行前，请访问 `https://api.chksz.com/login` 获取以 `chksz_` 开头的个人
API Key，并在应用顶部的 `API_KEY` 输入框中填写。Key 会保存到已被 Git 忽略的
`data/secrets.json`；打包后的程序保存到 `%LOCALAPPDATA%\CDown\secrets.json`。
也可以通过 `CHKSZ_API_KEY` 环境变量提供。

## 打包成 EXE

### 方法一：使用 PyInstaller（推荐）

```bash
# 安装 PyInstaller（如果还没安装）
pip install pyinstaller

# 使用配置文件打包
pyinstaller CDown.spec

# 打包完成后，exe 文件位于 dist 目录下
```

### 方法二：手动打包命令

```bash
pyinstaller --name=CDown --onefile --windowed --noconfirm main.py
```

参数说明：
- `--name=CDown`: 生成的 exe 文件名
- `--onefile`: 打包成单个 exe 文件
- `--windowed`: 不显示控制台窗口
- `--noconfirm`: 覆盖已存在的输出文件

### 打包后的文件位置

打包完成后，可执行文件位于 `dist` 目录：
- `dist/CDown.exe` - 可执行文件

## 项目结构

```
CDown/
├── src/                    # 源代码目录
│   ├── __init__.py
│   ├── chksz_api.py       # API 客户端
│   ├── credentials.py     # API Key 本地读取与保存
│   ├── downloader.py      # 下载管理器
│   ├── metadata.py        # 元数据嵌入
│   ├── progress_db.py     # 进度数据库
│   └── qq_music_api.py    # QQ 音乐歌单读取与规范化
├── data/                   # 数据目录
│   ├── settings.json      # 用户设置
│   └── cdown_progress.db  # 下载进度数据库
├── docs/                   # 文档目录
│   ├── CLAUDE.md          # 项目架构文档
│   └── chksz_api_doc.md   # API 参考文档
├── tests/                  # unittest 自动化测试
├── main.py                 # 主程序入口
├── requirements.txt        # 依赖列表
├── CDown.spec             # PyInstaller 配置
└── README.md              # 本文件
```

## 使用说明

1. 选择“网易云音乐”或“QQ 音乐”。
2. 输入对应平台的歌单 ID。网易云示例为 `5202687076`，QQ 示例为
   `7799808010`。
3. 选择保存路径和当前平台的音质，点击“初始化链路”加载歌单。
4. 也可在“单曲”输入歌名或歌手，搜索会严格跟随当前平台。
5. 点击单曲操作或“全部执行”开始下载。FLAC、MP3 下载完成后会自动
   嵌入标题、歌手、专辑、封面和歌词。

## 音质说明

- **jymaster (超清母带)**: FLAC 格式，最高音质，需要 SVIP 会员
- **hires (Hi-Res)**: FLAC 24-bit 高解析度
- **lossless (无损)**: FLAC 无损格式
- **exhigh (极高)**: MP3 320kbps
- **standard (标准)**: MP3 128kbps

QQ 音乐使用 ChKSz `qq_music` 接口的原生 `size` 值：

- `master`、`hires`、`flac`：默认保存为 FLAC
- `320k`、`128k`：默认保存为 MP3

实际扩展名优先采用 ChKSz 响应中的 `format`。QQ 歌单读取本身不消耗
ChKSz 额度，但每首歌曲的音频解析至少需要一次 ChKSz 请求。超过 20 首的
QQ 批量任务会在开始前显示预计请求数和最低限流耗时。

> 注意：如果账号权限不足，API 会自动降级到可用的最高音质。

## 配置说明

所有配置保存在 `data/settings.json`：

```json
{
  "save_path": "下载保存路径",
  "level": "音质等级",
  "threads": 5,
  "platform": "netease",
  "last_playlist": "上次输入的歌单ID",
  "window_width": 1000,
  "window_height": 700
}
```

`platform` 可取 `netease` 或 `qq`。进度数据库会保存任务的来源平台和原始
歌曲 ID；QQ 歌曲使用 `qq:<songmid>` 作为持久化 ID，避免与网易云数字 ID
冲突。

## QQ 歌单接口说明

QQ 歌单元数据来自 QQ 音乐公开网页接口，不需要 Cookie；音频地址、歌词和
最终格式仍统一通过 ChKSz 解析。该网页接口不是稳定的开放 API，QQ 音乐调整
服务后可能需要同步更新客户端。QQ 单曲搜索使用 ChKSz `qq_music` 的搜索
模式；当前不支持 QQ 登录 Cookie 或 QQ 分享页解析。

## 技术栈

- **GUI**: PyQt6
- **HTTP 请求**: requests
- **音频元数据**: mutagen
- **数据库**: SQLite3
- **打包工具**: PyInstaller

## 常见问题

**Q: 打包后的 exe 文件很大怎么办？**
A: 这是正常的，因为包含了 Python 运行环境和所有依赖库。如果需要减小体积，可以使用 `--onedir` 模式打包成文件夹形式。

**Q: 下载失败或无法获取音质？**
A: 可能是账号权限不足或歌曲版权限制，尝试降低音质或更换歌曲。

**Q: 断点续传如何使用？**
A: 程序会自动识别未完成的下载（`.downloading` 文件），重新点击下载即可从断点继续。

## 许可证

本项目仅供学习交流使用，请勿用于商业用途。

## 鸣谢

- API 提供：[ChKSz API](https://api.chksz.com)
- UI 框架：PyQt6
- 元数据处理：mutagen
- [LINUX.DO](https://linux.do)
