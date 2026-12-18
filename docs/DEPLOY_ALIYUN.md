# 听序：阿里云 ECS 部署说明

以下命令在 Linux ECS 中运行，项目路径假设为 `/opt/tingxu`。发布包不会携带密钥、数据库或证书。当前尚未登录 ECS、修改 OSS 或部署公网服务。

## 1. 准备资源

- Linux ECS，支持 Ubuntu 22.04 / 24.04，至少 2 核 / 2 GB。用户截图已确认杭州、Ubuntu 22.04、2 核 / 2 GB，公网 IP `121.43.139.62`。安装 Docker Engine 及 Compose v2；`docker version` 和 `docker compose version` 均应正常。
- 将实际域名 A 记录指向 ECS 公网 IP；中国内地实例使用域名提供网站时按实际要求完成备案。
- 安全组仅为网站开放 TCP 80、443，SSH 22 限制为自己的来源 IP。后端 8000 不映射至公网。
- 申请对应域名的 HTTPS 证书：完整证书链保存为 `deploy/certs/fullchain.pem`，私钥保存为 `deploy/certs/privkey.pem`。实时麦克风要求 HTTPS，IP 上的普通 HTTP 无法满足。
- OSS `tingxu-audio-23312` 位于 `cn-hangzhou`。保持私有。ECS 地域尚未指定；可优先选杭州以减少跨地域路径，但不要把其他地域实例误设为可用的杭州内网访问。

官方 Docker 安装入口：<https://docs.docker.com/engine/install/ubuntu/>。若 ECS 无法拉取 Docker Hub、Debian、PyPI 或 npm，应使用账号内可用镜像仓库 / 镜像源，或在本地构建后导入镜像；不要替换为不明来源镜像。

## 2. 上传发布文件

在开发电脑构建前端并生成发布包：

```powershell
npm ci
npm run build
.\.venv\Scripts\python.exe deploy/package_release.py --with-dist
```

将 `release/tingxu-release.zip` 上传至 ECS，在 `/opt/tingxu` 解压。压缩包包含 `dist/`，可使用下面的预构建前端方式，减少 2 GB ECS 上安装 Node 和构建前端的内存压力。不要上传 `.venv`、`node_modules` 或本地测试数据库。

```bash
sudo mkdir -p /opt/tingxu
sudo chown "$USER:$USER" /opt/tingxu
cd /opt/tingxu
unzip /path/to/tingxu-release.zip
cp .env.example .env
chmod 600 .env
mkdir -p deploy/certs
```

如果已有 `.env`、数据库或证书，更新代码时保留它们。首次启动前把证书放入第 1 步的位置。

## 3. 编辑环境变量

```dotenv
APP_ENV=production
PUBLIC_ORIGIN=https://你的域名
COOKIE_SECURE=true
SITE_HOST=你的域名
OSS_BUCKET=tingxu-audio-23312
OSS_REGION=cn-hangzhou
OSS_ENDPOINT=https://oss-cn-hangzhou.aliyuncs.com
TASK_CONCURRENCY=2
```

`PUBLIC_ORIGIN` 只填协议加主机，可含非默认端口，不带路径和末尾 `/`。`SITE_HOST` 只填域名，不能含 `https://`。正式配置不满足 HTTPS 和 Secure Cookie 条件时，后端主动拒绝启动。

### OSS 凭证与跨域

使用单独的 RAM 身份，按 `deploy/ram-policy.json` 授予该 Bucket 下 `users/*` 的 Put / Get / DeleteObject 权限。签名生成不需要把 Bucket 变为公开，也不需要把密钥发到浏览器。

- **RAM AccessKey**：在 `.env` 填写 `OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET`，把 `OSS_ROLE_NAME` 留空。
- **ECS 实例角色**：将角色绑定 ECS，填写 `OSS_ROLE_NAME`，AccessKey 留空。应用通过固定元数据地址以 IMDSv2 获取临时凭证。实例及 Docker 网络需要能访问 `100.100.100.200`，并保证元数据响应跳数允许容器读取。临时签名有效期也受临时凭证剩余有效期限制，需用长音频实测；若不足以覆盖云端读取窗口，调整接入方式或改用专用 RAM 密钥。

在 OSS 控制台为此 Bucket 设置 CORS，模板见 `deploy/oss-cors.xml`。将 `AllowedOrigin` 换成与 `PUBLIC_ORIGIN` 一致的真实站点地址。允许 PUT / GET / HEAD 及模板中的请求头，暴露 ETag、Content-Length、Content-Range、Accept-Ranges。开发调试若需要浏览器直传，再额外添加精确的 `http://127.0.0.1:5173` 来源；不要开放所有来源。

上传签名默认 15 分钟、播放签名 1 小时，文件识别下载签名 3 小时。后端确认对象所属用户、实际大小、音频格式与时长后才排队调用付费模型。未关联上传默认 24 小时后由后台清理。签名 PUT 禁止覆盖，已用凭证不能覆盖任务音频。

### 文件识别

当前本机使用北京地域 `qwen3-asr-flash-filetrans` 的异步文件接口，已用公开欢迎录音验证识别结果与句级时间戳。为支持章节速览定位，新部署建议沿用该模型。原 `qwen-audio-3.1-asr-flash` 专用同步适配仍保留，单次最长 5 分钟。

选择一种已有适配协议：

| `ASR_PROTOCOL` | `ASR_BASE_URL` 格式 | 实际请求 |
| --- | --- | --- |
| `dashscope_multimodal` | 百炼 API 根地址，以 `/api/v1` 结尾 | POST `/services/aigc/multimodal-generation/generation`，音频格式来自已验证上传文件；解析 `output.sentence.text` / `output.text` / `output.sentences`，无需 `choices` |
| `openai_audio_chat` | 供应商兼容地址，以 `/v1` 结尾 | POST `/chat/completions`，content 使用 `input_audio.data=OSS签名URL`，可带 `asr_options.language` |
| `dashscope_file` | 对应地域 DashScope API 根地址，以 `/api/v1` 结尾 | POST `/services/audio/asr/transcription`，`X-DashScope-Async: enable`；GET `/tasks/{id}` 恢复查询 |

上述适配均不同于 multipart `/audio/transcriptions`。北京旧版公共根地址是 `https://dashscope.aliyuncs.com/api/v1`；官方建议使用 `https://WORKSPACE_ID.cn-beijing.maas.aliyuncs.com/api/v1` 的业务空间专属地址。可在百炼模型调用示例中复制完整地址，或确认当前 Workspace ID 后替换。当前用户 Key 对旧版模型列表只读接口鉴权成功，但这不等于所选语音模型的推理权限已经实测。若实际供应商使用另一种请求结构，应修改适配后再测试。

填写 `ASR_BASE_URL / ASR_MODEL / ASR_API_KEY`。模型接受格式、编码、单次大小、时长、签名 URL、语言提示都应逐项确认，再设置 `MAX_FILE_MB / MAX_DURATION_MINUTES`。模板的 100 MB / 20 分钟是应用默认上限，不是模型支持保证。

用户当前本地配置为 `ASR_PROTOCOL=dashscope_file`、`ASR_MODEL=qwen3-asr-flash-filetrans`、`ASR_DIARIZATION_MODEL=paraformer-v2`、`ASR_SUPPORTS_TIMESTAMPS=true`、`MAX_DURATION_MINUTES=20`。自动识别发言人时选用 Paraformer，单人继续使用 Qwen3。Qwen3 使用单个 `input.file_url` 和 `output.result`，Paraformer 使用 `file_urls/results`。支持的音频格式、长音频质量及 OSS 上传仍需在实际部署环境验收。

若本机系统代理不可用，可设置 `CLOUD_TRUST_ENV=false`，让百炼 HTTP、实时 WebSocket 与 OSS 客户端直接连接；这只影响本应用，不修改操作系统代理设置。

时间戳直接来自真实供应商返回，缺失时不合成时间。通用音频 Chat 适配将输出保存为一段文本，通常无法提供字幕时间戳。DashScope 适配按 `sentences[].begin_time/end_time/speaker_id` 解析；需确认实际模型使用这一结构。`ASR_SUPPORTS_TIMESTAMPS` 是能力声明，SRT 导出仍以每段实际时间戳完整性为准。

自动识别仅在 `dashscope_file` 且配置 `ASR_DIARIZATION_MODEL`（或主模型已设置 `ASR_SUPPORTS_DIARIZATION=true`）时开放。自动模式发送 `diarization_enabled=true`，不发送 `speaker_count`，由服务根据音频判断人数。两人、多人手动指定选项暂未开放。单人选项是用户声明，所有段落显示一个标签。配置与验收边界见 [自动发言人识别](DIARIZATION.md)。

### 实时与翻译

上传结果的关键词、概要、章节时间线还需配置独立的 `INSIGHTS_*` 文本模型，完整参数及短对话规则见 [内容速览](INSIGHTS.md)。概要配置不要求启用翻译。

实时适配使用 Qwen / DashScope Realtime 事件协议。填写：

```dotenv
REALTIME_URL=wss://dashscope.aliyuncs.com/api-ws/v1/realtime
REALTIME_MODEL=qwen3-asr-flash-realtime
REALTIME_API_KEY=北京地域的百炼APIKey
REALTIME_MAX_MINUTES=30
REALTIME_MAX_CONNECTIONS=2
```

上述北京地址与模型已完成公开音频实测；同地域可把现有 `ASR_API_KEY` 的值填写到 `REALTIME_API_KEY`。使用新版业务空间地址时，填写对应的 `wss://业务空间ID.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime`，并使用该业务空间密钥。真实凭证只写入服务器 `.env`，发布包不包含本机配置；修改后重启后端容器。

URL 不含 `?model=`，由后端追加模型参数并保留其他查询参数。协议需支持 `session.update`、`session.updated`、`input_audio_buffer.append`、`conversation.item.input_audio_transcription.text/completed`、`session.finish`、`session.finished`。仅收到 `session.created` 时仍等待设置确认。结束时先发送浏览器剩余 PCM，再等云端最后一段；达到时长上限也自动结束并保存尾句。网络中断只保留已确认文字。本适配不伪造实时时间戳，默认不保存实时录音。文件模型 `qwen-audio-3.1-asr-flash` 不能直接用于此实时协议。

翻译填写独立的 `TRANSLATION_BASE_URL / TRANSLATION_MODEL / TRANSLATION_API_KEY`，使用文本 Chat Completions，要求返回 `{"zh":"…","en":"…"}`。按稳定段落 ID 保留映射，混合语句保留原始识别文本。翻译失败可以单独重试，不重新识别音频；校对变化后旧译文会失效，需重新生成。翻译另计费用。

## 4. 构建与启动

推荐使用发布包已构建的前端：

```bash
cd /opt/tingxu
docker compose -f compose.yaml -f compose.prebuilt.yaml config --quiet
docker compose -f compose.yaml -f compose.prebuilt.yaml up -d --build
docker compose -f compose.yaml -f compose.prebuilt.yaml ps
```

只上传源码时可直接 `docker compose up -d --build`，默认 Dockerfile 会在 Node 构建阶段执行 `npm ci` 和 `npm run build`。两个方式最终都是 Nginx + FastAPI 两个运行容器。

必须保持 **1 个后端容器、1 个 Uvicorn worker**；不要用 `--scale backend` 或多 worker，否则当前内置任务循环和实时连接上限不再适用。默认后端限制 768 MB、Nginx 128 MB，给系统留出空间。这是配置预算，未经目标 ECS 实测，不能作为容量保证。

```bash
# 检查网页与健康状态
curl -I https://你的域名
curl https://你的域名/api/health
# 查看最近日志（不打印 .env）
docker compose logs --tail=100 backend web
# 查看资源
docker stats --no-stream
df -h
```

生产关闭 Swagger 文档。健康检查会检查 SQLite 与后台调度循环是否仍运行；Docker 的 `unhealthy` 状态本身不会触发自动重启，监测异常后需检查原因并执行 `docker compose restart backend`。进程退出则按 `restart: unless-stopped` 重启。证书续期后执行 `docker compose exec web nginx -s reload`。

## 5. 上线前实际验收

1. 注册两个用户，确认任务、结果、下载和播放接口相互隔离。
2. 使用 10–30 秒自录中文音频完成直传、排队、真实识别、回听、校对和 TXT 导出；再测试英文、混合语言、三种文件格式。
3. 音频有真实分段时间戳时，测试点击跳转和 SRT。没有时界面应明确禁用对应功能。
4. 启用多说话人前，测试两人和多人录音与语言组合，确认接口真实返回标签。
5. HTTPS 上授权麦克风，测试临时文字、确认文字、主动停止时最后一句、断线和时长限制；实时测试数据来源为麦克风，非电脑内部声音。
6. 翻译失败仍能查看与导出原文；重试翻译后段落顺序与对应关系正确。
7. 文件任务处于处理状态时刷新页面、重启后端，已有 `provider_id` 应继续查询。对提交中的不确定任务，系统提示核对供应商，不自动重新计费。
8. 删除任务后确认 OSS 对象消失；OSS 临时失败时仍显示清理状态并重试。已发放的签名 URL 在对象删除前可能仍有效。
9. 以 1–2 个文件任务、2 路以内实时流量起步，记录 CPU、内存、响应时间、识别耗时和带宽，按配额调整并发。

应用含单用户每日任务数、音频分钟数和未完成任务上限，使用量不因用户删除任务而重置。实时开始预留本次最大分钟数，结束后结算；从未连接的会话过期后释放分钟数但保留任务次数。若在录音中重启，暂保留已预留额度以避免低估用量。还应在云控制台设置账户级预算与用量告警，应用内配额不等于供应商硬性费用上限。

## 6. 数据备份和恢复

SQLite 在 Docker 命名卷 `tingxu-data` 中持久化。**不要使用 `docker compose down -v`，它会删除数据库卷。** 不要仅复制正在使用 WAL 的主数据库文件。

在线备份使用标准 SQLite backup API：

```bash
docker compose cp deploy/backup.py backend:/tmp/tingxu-backup.py
docker compose exec backend python /tmp/tingxu-backup.py
# 将上一条输出的具体文件复制到服务器备份目录，再保存到另一处存储
mkdir -p backups
docker compose cp backend:/app/data/backups/tingxu-替换为实际时间.db ./backups/
```

每天运行并保留多份备份。数据库包含用户哈希、文字和对象索引，仍是敏感数据。OSS 原始音频需要独立备份策略，SQLite 备份不包含音频本身。

恢复时先停止后端，备份当前卷，再用一次性维护容器清空旧 WAL/SHM 并恢复**选定的备份文件**；确保恢复文件归 UID 10001 所有，然后重新启动。执行前核对卷名和路径，不直接覆盖活动数据库。历史备份可能指向已删除的 OSS 对象，应检查文字与音频一致性。

## 7. 常见故障

| 现象 | 检查方向 |
| --- | --- |
| Nginx 无法启动 | 证书是否存在、域名是否正确、端口 80/443 是否被占用；执行 `docker compose logs web` |
| 后端启动报 production 错误 | `APP_ENV=production` 时 `PUBLIC_ORIGIN` 必须 HTTPS，`COOKIE_SECURE=true` |
| 403 请求来源错误 | 浏览器来源必须与 `PUBLIC_ORIGIN` 一致；CLI 写请求需显式发送 `Origin` 头 |
| 上传 CORS / 403 | OSS CORS 的 Origin / PUT / Content-Type / x-oss-forbid-overwrite、签名有效期和服务器时间 |
| 文件校验失败 | 实际大小、音频时长、编码和 ffprobe；云服务与 ECS 能否读取私有对象签名 URL |
| 识别 401/403/429 | API Key、地域、模型权限、余额和配额；不要反复点击付费重试 |
| 实时无法连接 | HTTPS 麦克风权限、实时模型协议、Nginx Upgrade 配置、供应商配额 |
| 没有 SRT / 发言人 | 先确认模型实际返回的结构，不能通过虚构时间戳或标签“补齐” |
| Docker 构建网络错误 | ECS 镜像仓库 / PyPI / Debian 源可达性；与网站代码运行错误分别排查 |
