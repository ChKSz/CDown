# QQ 音乐歌单支持设计

## 目标

在不影响网易云音乐现有下载流程的前提下，支持输入 QQ 音乐歌单 ID，读取歌单曲目并通过 ChKSz API 解析和下载音频、歌词与封面。第一版只承诺 QQ 歌单 ID 导入，不加入 QQ 搜索、登录 Cookie 或网页抓取。

## 已验证的外部接口

QQ 歌单接口为 `https://i.y.qq.com/qzone-music/fcg-bin/fcg_ucc_getcdinfo_byids_cp.fcg`，参数 `disstid` 接受歌单 ID。ID `7799808010` 当前返回 666 首歌曲，不需要 Cookie。曲目字段使用 `songmid`、`songname`、`singer`、`albumname`、`albummid` 和 `interval`。

QQ 直接播放 URL 接口对无登录请求返回 `result=104003` 且没有 `purl`，因此不作为下载链路。音频解析统一调用 ChKSz `/api/qq_music`，通过 `mid` 和原生 `size` 值（`128k`、`320k`、`flac`、`hires`、`master`）请求；解析结果中的 `url`、`lrc`、`cover`、`format` 等字段映射到现有下载任务。

## 架构与数据流

新增 `src/qq_music_api.py`，只负责请求 QQ 歌单、校验 `code=0`、提取 `cdlist[0]` 并把 QQ 曲目规范化为应用内部歌曲模型。歌单请求设置 30 秒超时，失败时保留 HTTP 状态和服务消息，不打印请求内容。

扩展 `ChKSzClient` 增加 `get_qq_music(mid, size)`；它复用现有 API Key、20 次/分钟限流、额度头和 `Retry-After` 处理。QQ 歌词由同一个解析响应提供，不再额外调用歌词接口。QQ 专辑封面 URL 由 `albummid` 生成，封面下载仍不携带 API Key。

主窗口增加平台选择：网易云保持原有歌单流程，QQ 选择后调用 QQ 歌单 Worker。内部任务以 `qq:<songmid>` 作为持久化 ID，避免与网易云数字歌曲 ID 冲突；显示名称、歌手、专辑、封面和时长统一进入现有表格与 `DownloadTask`。QQ 音质选项只显示上述原生 `size` 值，扩展名优先使用解析响应的 `format`，缺失时按 `flac/hires/master` 为 FLAC、其余为 MP3。

## 额度与用户体验

歌单读取不消耗 ChKSz 额度，但每首 QQ 歌曲至少消耗一次 `qq_music` 请求。加载歌单后显示平台和曲目数；点击“全部下载”时，对大批量任务提示预计请求数和限流耗时，不强制阻止用户继续。单曲下载按钮始终可用，解析失败只影响该任务并显示 API 返回的错误信息。

## 测试与兼容性

使用 `unittest` 和 mock 覆盖 QQ 歌单响应校验、字段规范化、ChKSz `mid/size` 参数、音质到扩展名映射、API 错误传播和 `qq:<mid>` 持久化 ID。保留现有网易云测试并增加一个离线 fixture，避免测试访问 QQ 或消耗额度。手工验收使用歌单 `7799808010`：应显示 666 首，选择一首后能进入解析和下载流程；没有 Key 时应按现有登录提示阻止解析。

## 明确不在第一版的范围

不复制或运行 `copws/qq-music-api` 的 JavaScript，不实现 QQ 登录/Cookie 管理，不依赖 QQ 直接播放 URL，不支持 QQ 分享页抓取或搜索结果导入。后续若 ChKSz 提供 QQ 歌单接口，可替换歌单来源而不改变下载任务模型。
