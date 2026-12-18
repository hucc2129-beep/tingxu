# 听序 · TINGXU

让声音成文，让表达有序。面向课堂、访谈和会议的语音转写网站，使用 Vue 3 + TypeScript + FastAPI + SQLite，按阿里云 ECS 2 核 2 GB、私有 OSS 的结构编写。

## 当前交付

已提供可运行的前后端代码：注册登录、工作台、文件选择与 OSS 直传、持久化任务调度、历史记录、结果校对、原文保留、翻译适配、TXT / 条件式 SRT 导出、实时麦克风与 WebSocket 适配、删除与后台清理。首页和 `/tasks/example` 有明确标注的交互示例；示例不会伪装成真实识别任务。

**实时转写已接通并完成公开音频实测。** 本机 `.env` 已配置北京地域的 `qwen3-asr-flash-realtime`；公开示例音频经过应用 WebSocket 返回临时文字、确认文字，并成功保存和导出 TXT。停止时会发送剩余音频并等待最后一句，断线保留已确认文字，达到时长上限后自动结束。实体麦克风与浏览器端到端检查仍需手动验收，详见 [实时验证记录](docs/REALTIME_VERIFICATION.md)。模板不包含凭证。

上传默认选择“自动识别”，使用北京地域 `paraformer-v2` 自动区分发言人；结果显示“发言人 1、发言人 2…”和人数，并保留句级时间戳。单人选项使用 `qwen3-asr-flash-filetrans`；两人及多人手动选项暂未开放。本机应用限制每段音频最多 20 分钟。自动分离已用已有录音实测，部署环境的上传和识别质量仍需验收。配置及验证见 [自动发言人识别](docs/DIARIZATION.md)。

**中英译文已接通。** 未填写独立翻译配置时，复用已有 Qwen Plus 内容速览文本接口；支持仅译文、中英双语、缺失译文生成与失败重试，原文始终保留。已有文字的显示方式可以在录音期间切换，新语句也会按新选择生成译文。翻译较慢时继续显示原文，停止录音先保存最后一句，再由后台完成译文。配置与实测见 [中英翻译](docs/TRANSLATION.md)。

**实时发言人默认自动识别。** 现有 Qwen 实时转写配合本地中英 CAMPPlus 声纹模型，按真实声音区分发言人，无需切换标签；同一声音再次出现时沿用编号与颜色。约 28 MB 的模型已在本机准备完成，推理使用 CPU，语音切片仅在内存中暂存，声纹按单次会话管理。短句、噪声或不确定匹配保持“暂未区分”，文字完整保留。结果页及导出保留识别标签；手动区分和单人记录仍可选择。安装与真实样本验证见 [实时自动发言人识别](docs/AUTOMATIC_SPEAKERS.md)。实时与结果页面同时提供文字／发言人搜索、复制和大字阅读。

**上传音频与实时转写均支持内容速览：关键词、全文概要、章节时间线。** 上传速览位于结果页顶部；实时转写结束并保存最后一句后，后台自动整理全文，速览显示在最后一段文字下方。概要支持展开，整块速览可显示／隐藏并记住选择。上传音频可点击章节时间或卡片定位并播放原音频。少于 30 秒，或有效文字不足约 120 个中文字／60 个英文单词时，三个部分保持为空。概要生成与校对后的更新由后台完成，失败保留转写文字并允许重试。配置和验证说明见 [内容速览](docs/INSIGHTS.md)。

| 服务 | 实现的协议适配 | 限制 |
| --- | --- | --- |
| 文件识别 | 自动识别使用 Paraformer-v2，单人使用 Qwen3-ASR-Flash-Filetrans；保留同步 HTTP 和兼容 Chat 适配 | 本机应用上限 20 分钟；人数与标签来自说话人分离，句级时间戳来自真实响应 |
| 内容速览 | 独立文本模型生成关键词、概要和带段落锚点的章节 | 章节时间取自转写段落；旧记录缺少时间戳时不估算跳转时间 |
| 实时识别 | Qwen3-ASR-Flash-Realtime WebSocket，16 kHz 单声道 PCM16 | 已验证临时文字、确认文字及结束事件；默认每次最多 30 分钟，仅保存文字 |
| 翻译 | 独立 OpenAI 兼容文本 Chat Completions，未填写时复用内容速览文本模型 | 生成与稳定段落 ID 对应的中文和英文；原文保留，失败可重试，已完成译文不重复请求 |
| 存储 | 阿里云 OSS 私有对象，限时签名 PUT / GET | Bucket 信息只读查询通过，待设置 CORS 并验证实际上传、播放和删除 |

## 本地启动

**当前电脑直接双击 `start-local.cmd`，再访问 <http://127.0.0.1:5173/>。** 不买域名部署到现有 ECS 的完整步骤见 [本地与 IP 部署快速指南](docs/QUICK_START_IP.md)，使用独立的 `compose.ip.yaml`，不要求证书。

需要 Node.js 22、Python 3.12 或 3.13。接通上传后，后端还需要 PATH 中可调用的 `ffprobe`（FFmpeg 的一部分）；Docker 镜像已包含它。

在项目根目录运行（Windows PowerShell）：

```powershell
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm ci
```

已经存在 `.env` 时请保留它，不要覆盖真实配置。然后分别打开两个终端：

```powershell
# 终端 1：后端，始终使用单进程
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

```powershell
# 终端 2：前端
npm run dev
```

浏览器访问 <http://127.0.0.1:5173>。Vite 将 `/api` 和 WebSocket 转发至本机 8000 端口。无需配置跨域 API，也不要直接用文件协议打开 `index.html`。

使用实时转写：登录后在首页选择语言和显示方式，发言人标记默认“自动识别”；勾选音频授权，点击“开始转写”并允许麦克风，连接成功后进入独立大页面。说完一句话后自动识别发言人，标签与颜色逐步更新。需要自己指定称呼时可在开始前选择“手动区分”。点击“结束转写”后等待最后一句保存，再进入结果页校对和导出；尚未完成的译文与发言人分析继续更新。刷新实时页面会打开本次已保存的记录，重新录音需手动开始。新电脑或服务器请先执行 `python deploy/prepare_speaker_model.py` 准备声纹模型；Docker 会只读挂载项目的 `.models/`。更新 `.env` 后需要重启后端；部署到公网 IP 时，通过 SSH 隧道访问 localhost 才能请求麦克风。

未填写云密钥也可以注册登录、查看空历史、体验 `/tasks/example` 的校对与导出。实际音频上传和识别需要完成云配置。用户名 3–32 位，密码至少 8 位；会话使用 HttpOnly Cookie，服务端只存令牌哈希和 scrypt 密码哈希。

Linux / macOS 对应使用 `.venv/bin/python`。本地数据库默认位于**启动后端时的工作目录**下 `data/tingxu.db`，建议始终在项目根目录执行上述命令。

## 云接口配置

复制 `.env.example` 后只编辑 `.env`，不要把密钥写进前端或 `VITE_*`。

1. 填写 `OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET`，或在 ECS 使用 `OSS_ROLE_NAME`。现有 Bucket 为杭州的 `tingxu-audio-23312`，保持私有；浏览器、外部模型和播放地址使用公网 Endpoint。
2. 按实际供应商文档填写 `ASR_BASE_URL / ASR_MODEL / ASR_API_KEY`，选择匹配的 `ASR_PROTOCOL`。
3. 实时填写 `REALTIME_*`；翻译可完整填写 `TRANSLATION_*`，三项全部为空时复用完整的 `INSIGHTS_*` 文本模型配置。部分填写时保持不可用，避免混用服务地址、模型和凭证。
4. 用真实的中文、英文和混合录音核验后，才启用人数相关配置，并将大小、时长上限调至模型实际范围。

详细参数、服务器准备、证书、OSS CORS、启动和恢复步骤见 [阿里云部署说明](docs/DEPLOY_ALIYUN.md)。

## 验证

```powershell
npm run build
npm run test:audio
npm run test:insights
Push-Location backend
..\.venv\Scripts\python.exe -m pytest tests -q
Pop-Location
```

浏览器测试需要先启动前后端，安装 Python Playwright 和 Chromium：

```powershell
.\.venv\Scripts\python.exe -m pip install -r tests/requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe tests/browser_smoke.py
```

浏览器测试会创建一个独立测试账号，截图保存到被 Git 忽略的 `screenshots/`。可用环境变量 `TEST_BASE_URL` 更改地址，或用 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指定已有 Chromium。后端测试使用临时数据库及模拟供应商响应，不调用付费接口。

## 项目结构

```text
src/                     Vue 页面、登录弹窗、播放器、麦克风采集
public/pcm-worklet.js    音频采集与 16 kHz PCM 转换
backend/app/             FastAPI、认证、数据库、存储、供应商适配和后台任务
backend/tests/           权限、校对、导出、恢复和实时协议测试
deploy/                  Nginx、OSS / RAM 模板、备份与发布脚本
docs/                    阿里云部署与交付验证记录
compose.yaml             两个服务：Nginx 静态前端 + 单进程 FastAPI
```

SQLite 开启 WAL 和锁等待。应用依靠数据库恢复已提交的云端任务；处于“不确定是否提交成功”窗口的任务不会自动重新计费提交。实时默认只保存文字，不保存音频。删除记录会进入清理队列，OSS 删除失败时保留待清理状态重试。

本项目是课程与低并发场景实现，未包含团队共享和完整管理后台。阿里云部署、真实语音质量、模型配额及 2 GB 实例承载能力，需要完成真实环境验收后再确认。
