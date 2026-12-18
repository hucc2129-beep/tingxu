# 本地启动与不买域名的 ECS 部署

可以先用公网 IP 部署。本方案对应现有杭州 ECS：Ubuntu 22.04、2 核 / 2 GB、`121.43.139.62`。用于课程临时演示，暂不需要域名或证书；公网 HTTP 不加密账号和会话，请只使用演示账号。正式使用可切回已有 HTTPS 配置。

## 本地现在怎么开

在项目文件夹中双击 `start-local.cmd`，保持终端窗口开启，然后访问：

**<http://127.0.0.1:5173/>**

也可以在项目根目录的 PowerShell 输入：

```powershell
.\.venv\Scripts\python.exe deploy/run_local.py
```

该启动器同时启动前端 5173 和后端 8000，仅绑定本机；Ctrl+C 停止它启动的两个进程。端口已被占用时会提示，不会杀掉其他应用。当前电脑已有 `.venv`、Node 依赖和本地 `.env`。以后换电脑时先按 README 安装依赖。`ffprobe` 用于音频格式和时长校验；这台电脑的实际可执行路径配置在 `.env` 的 `FFPROBE_PATH`，不要把它复制给 Linux 原生运行环境。Docker 部署会自动覆盖为容器自带的 `ffprobe`。

首页可直接查看，登录后可上传音频；实际直传前还要按本文最后一节配置 OSS CORS。示例结果页 <http://127.0.0.1:5173/tasks/example> 可直接体验校对与导出，不需要模型调用。当前文件识别单次上限 5 分钟；本机实时模型已配置并完成公开音频实测，默认每次最多 30 分钟。翻译尚未配置；实体麦克风仍需自行允许权限并试用。

## 1. 准备发布包和本地配置

最新 `release/tingxu-release.zip` 含源码、构建后的前端、IP 部署配置和安装脚本。没有密钥、数据库或证书。

如果以后修改前端，重新生成：

```powershell
npm run build
.\.venv\Scripts\python.exe deploy/package_release.py --with-dist
```

需要上传两个文件：`release/tingxu-release.zip`，以及项目根目录的隐藏配置文件 `.env`。`.env` 有你之前提供的真实密钥，单独通过 Workbench / SFTP 上传到 ECS，不发送到公开位置。只传源码包而不传 `.env` 时，必须在服务器手动填写密钥。

## 2. 在阿里云进入服务器并上传

在 ECS 页面点击「远程连接」，选择 Workbench 并登录。先执行：

```bash
sudo mkdir -p /opt/tingxu
sudo chown "$USER:$USER" /opt/tingxu
```

通过 Workbench 文件管理或 SFTP，将上述两个文件上传到 `/opt/tingxu/`。也可从有 OpenSSH 的本机终端运行：

```powershell
# ECS登录用户名按实际填写；不要把示例用户名当作已确认信息。
scp .\release\tingxu-release.zip .\.env 你的登录用户名@121.43.139.62:/opt/tingxu/
```

服务器登录用户名 / 密码 / SSH 私钥在你自己的 Workbench 或终端中使用，不需要贴到聊天。

单独上传 `.env`：在本机项目文件夹空白处右键打开终端，运行下方命令，将「你的登录用户名」替换成实际 ECS 登录用户名。密码在终端提示时输入，不会显示；使用密钥登录时另按自己的 SSH 配置指定私钥。

```powershell
scp .\.env 你的登录用户名@121.43.139.62:/opt/tingxu/.env
```

也可在 Workbench 文件管理中打开 `/opt/tingxu`，点击上传并选择本机项目里的 `.env`。文件选择器中看不到它时，在「文件名」输入框粘贴完整本机路径，选中后上传。服务器用 `ls -la /opt/tingxu/.env` 检查存在，再执行 `chmod 600 /opt/tingxu/.env`；无需输出文件内容。

## 3. 解压并安装 Docker

在服务器终端执行：

```bash
cd /opt/tingxu
sudo apt-get update
sudo apt-get install -y unzip
unzip -o tingxu-release.zip
chmod 600 .env
sudo bash deploy/setup-ubuntu.sh
```

安装脚本使用 Ubuntu 的 `docker.io` 和 `docker-compose-v2` 包，启动 Docker 服务，不修改安全组或系统防火墙。若已有正常工作的 Docker / Compose，可跳过安装脚本。构建需要服务器能访问镜像仓库、Debian 软件源和 PyPI；网络不可达时会明确失败，不等于代码已部署成功。

### Docker Hub 下载超时怎么办

如果出现 `load metadata for docker.io/library/python:3.12-slim` 和 `registry-1.docker.io ... i/o timeout`，说明基础镜像下载失败，应用容器尚未创建。`buildx isn't installed` 是另一条构建加速警告，本次首先解决镜像下载网络问题。

进入阿里云「容器镜像服务 ACR → 镜像工具 → 镜像加速器」（部分布局直接显示「镜像加速器」），复制自己账号显示的 HTTPS 加速地址：<https://cr.console.aliyun.com/cn-hangzhou/instances/mirrors>。该地址的实际可用性和支持的镜像，以控制台提示和下方拉取验证为准。

在服务器终端执行以下整段命令；提示时粘贴实际加速地址，不要输入示例占位符。脚本会保留 Docker 原配置的其他字段、备份并验证新配置，然后才替换配置文件。

```bash
read -r -p '粘贴阿里云镜像加速器的 HTTPS 地址: ' TINGXU_MIRROR_URL
sudo python3 - "$TINGXU_MIRROR_URL" <<'PY'
import json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import urlsplit
mirror = sys.argv[1].strip().rstrip('/')
url = urlsplit(mirror)
if (url.scheme != 'https' or not url.hostname or not url.hostname.isascii()
        or url.username or url.password or url.path or url.query or url.fragment):
    raise SystemExit('请提供控制台中实际的 HTTPS 镜像加速地址。')
path = Path('/etc/docker/daemon.json')
path.parent.mkdir(parents=True, exist_ok=True)
config = json.loads(path.read_text()) if path.exists() else {}
config['registry-mirrors'] = [mirror]
fd, candidate = tempfile.mkstemp(prefix='daemon-tingxu-', suffix='.json', dir=path.parent)
try:
    with os.fdopen(fd, 'w') as output:
        json.dump(config, output, indent=2)
        output.write('\n')
    subprocess.run(['dockerd', '--validate', '--config-file=' + candidate], check=True)
    if path.exists():
        backup = str(path) + '.tingxu-' + time.strftime('%Y%m%d-%H%M%S') + '.bak'
        shutil.copy2(path, backup)
        print('已备份原配置:', backup)
    os.replace(candidate, path)
    print('配置已验证并写入。')
finally:
    if os.path.exists(candidate):
        os.unlink(candidate)
PY
```

上段成功后重启 Docker 并验证两种基础镜像都能下载。重启 Docker 会影响该服务器上其他正在运行的容器；本次日志显示本项目尚无容器。

```bash
sudo systemctl restart docker
sudo docker pull python:3.12-slim
sudo docker pull nginx:1.28-alpine
```

两次拉取都成功后继续下一节的 Compose 启动命令。若仍失败，记录这两条拉取命令的错误，确认控制台加速服务对账号可用；可改用自己 ACR 仓库中的镜像或在可联网机器构建后导入。若错误后来变成 `apt-get` 或 `pip install` 超时，则需要继续处理相应软件源的网络。无需因镜像下载超时删除数据库、重新上传密钥或重装 Docker。

### 加速器返回 not found 时

加速器对某个标签返回 `not found`，不证明官方仓库中没有该标签。可以显式使用 Amazon ECR Public 分发的 Docker Official Images，绕过 Docker Hub 镜像加速配置。2026-10-31 在开发机验证以下两种标签的 manifest 均返回 HTTP 200，包含 `linux/amd64`；这不代表目标 ECS 已完成镜像层下载。

先在服务器执行：

```bash
sudo docker pull public.ecr.aws/docker/library/python:3.12-slim
sudo docker pull public.ecr.aws/docker/library/nginx:1.28-alpine
```

两次成功后，使用最新发布包，在 `/opt/tingxu` 执行下面命令构建。两个环境变量仅在构建时选择镜像，不影响百炼和 OSS 配置。

```bash
sudo env PYTHON_IMAGE=public.ecr.aws/docker/library/python:3.12-slim \
  NGINX_IMAGE=public.ecr.aws/docker/library/nginx:1.28-alpine \
  docker compose -f compose.ip.yaml up -d --build
```

后续需要重新构建时继续使用这条命令，也可以把 `PYTHON_IMAGE`、`NGINX_IMAGE` 这两个值添加到服务器 `.env`，以后使用普通 Compose 命令。只执行 `restart` 或 `ps` 无需这些构建变量。

若服务器仍在使用早期发布包，不必重新上传，可先备份并直接修改两个 Dockerfile 的基础镜像地址：

```bash
cd /opt/tingxu
cp -n backend/Dockerfile backend/Dockerfile.before-ecr
cp -n deploy/Dockerfile.prebuilt deploy/Dockerfile.prebuilt.before-ecr
sed -i 's|^FROM python:3.12-slim$|FROM public.ecr.aws/docker/library/python:3.12-slim|' backend/Dockerfile
sed -i 's|^FROM nginx:1.28-alpine$|FROM public.ecr.aws/docker/library/nginx:1.28-alpine|' deploy/Dockerfile.prebuilt
sudo docker compose -f compose.ip.yaml up -d --build
```

上述替换针对早期包的固定 `FROM` 行；新版包使用构建参数，应采用上一条 `sudo env ...` 命令。若 ECR 也连接超时，说明该服务器还需要其他可达的镜像分发方式；不要将基础镜像下载失败当作应用启动故障。

### 镜像已下载，但 apt 安装依赖耗时很长

Docker 拉取基础镜像、构建时 apt 下载 Debian 软件包、pip 下载 Python 依赖是不同的网络请求。`6/11` 是已完成的构建步骤数；一条 `RUN apt-get ...` 会下载并安装许多软件包，步骤数在它完成前不会增加。只有时间增加不证明构建失败；观察是否仍有下载、安装或重试日志。

若长时间只下载了很少的软件包，可在构建终端按 Ctrl+C，切换容器内的 Debian 和 PyPI 下载源；这不会修改 Ubuntu 宿主机的 apt 源。下面的修改适用于当前 Python 3.12 slim 镜像的 `debian.sources` 布局，脚本可重复执行。

```bash
cd /opt/tingxu
cp -n backend/Dockerfile backend/Dockerfile.before-mirrors
python3 - <<'PY'
from pathlib import Path
path = Path('backend/Dockerfile')
text = path.read_text()
text = text.replace('RUN apt-get update', "RUN sed -i 's|http://deb.debian.org|https://mirrors.aliyun.com|g; s|https://deb.debian.org|https://mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources && apt-get update")
text = text.replace('pip install --no-cache-dir -r', 'pip install --no-cache-dir --index-url https://mirrors.aliyun.com/pypi/simple/ -r')
path.write_text(text)
print('已切换 Docker 构建中的 Debian 和 PyPI 下载源。')
PY
sudo env PYTHON_IMAGE=public.ecr.aws/docker/library/python:3.12-slim \
  NGINX_IMAGE=public.ecr.aws/docker/library/nginx:1.28-alpine \
  docker compose -f compose.ip.yaml up -d --build
```

2026-10-31 开发机查询阿里云 Debian trixie、trixie-updates、trixie-security 发布元数据和 PyPI fastapi 索引均返回 200；ECS 构建速度与完整安装结果需在目标服务器验证。中断时未完成的 apt 层会重新下载，已完成的基础镜像仍可复用，不必加 `--no-cache`。

## 4. 启动 IP 版本

确认 `/opt/tingxu/.env` 含：

```dotenv
SERVER_IP=121.43.139.62
```

然后执行：

```bash
cd /opt/tingxu
sudo docker compose -f compose.ip.yaml config --quiet
sudo docker compose -f compose.ip.yaml up -d --build
sudo docker compose -f compose.ip.yaml ps
curl http://127.0.0.1/api/health
```

预期健康检查返回 `{"status":"ok"}`。IP 配置自动设置 `APP_ENV=ip-demo`、公网来源和 HTTP Cookie，不需要手动修改本地开发用的 `PUBLIC_ORIGIN`，也不会降低 `APP_ENV=production` 的 HTTPS 要求。前端直接使用发布包的 `dist/`，ECS 不需要安装 Node 或重新编译 Vue。仅发布 80 端口，后端 8000 保持容器内部访问。

## 5. 放行端口并打开网站

阿里云 ECS → 该实例 →「网络与安全组」→ 安全组入方向规则，允许 TCP **80**。SSH **22** 保留为自己的来源地址。若服务器已启用 UFW，还需执行 `sudo ufw allow 80/tcp`；不要因为本步骤而额外启用或重置防火墙。

浏览器打开 **<http://121.43.139.62/>**。

查看日志、重启、停止：

```bash
sudo docker compose -f compose.ip.yaml logs --tail=100 backend web
sudo docker compose -f compose.ip.yaml restart
sudo docker compose -f compose.ip.yaml stop
```

后续管理始终带 `-f compose.ip.yaml`。不带该参数会选中另一套 HTTPS 配置。不要用 `down -v`，它会删除数据库卷。没有登录并操作 ECS 前，不能把“配置已准备好”当作“服务器已上线”。

## 6. 配置 OSS 跨域，才能实际上传

当前 Bucket `tingxu-audio-23312` 的只读检查结果为尚无 CORS。进入 OSS 控制台 → 该 Bucket →「数据安全」→「跨域设置」→ 创建规则，填写。新版控制台中「数据安全」位于 Bucket 内侧菜单的「权限控制」下方，需点击右侧箭头展开；也可以在该菜单顶部搜索「跨域」。此入口与「Bucket 授权策略」不同。

| 字段 | 值 |
| --- | --- |
| 来源 | `http://121.43.139.62`、`http://127.0.0.1:5173`、`http://localhost:5173`，每行一个；需要 SSH 隧道时再加 `http://127.0.0.1:8080` 和 `http://localhost:8080` |
| 允许 Methods | `PUT`、`GET`、`HEAD` |
| 允许 Headers | `Content-Type`、`x-oss-forbid-overwrite`、`Range` |
| 暴露 Headers | `ETag`、`Content-Length`、`Content-Range`、`Accept-Ranges` |
| 缓存时间 | `600` 秒 |
| 返回 Vary: Origin | 开启，多来源时避免缓存混用 |

Bucket 继续保持私有。模板见 `deploy/oss-cors-ip.xml`。规则中的来源不带末尾 `/`。保存后可用一段不超过 5 分钟的清晰录音测试；实际识别会按百炼账户规则计费。

## 不用域名时怎样测试服务器上的麦克风

浏览器通常禁止普通公网 HTTP 地址使用麦克风；本地 `localhost` / `127.0.0.1` 属于例外的安全上下文。可以在电脑终端建立 SSH 隧道：

```powershell
ssh -N -L 127.0.0.1:8080:127.0.0.1:80 你的登录用户名@121.43.139.62
```

保持该终端开启，浏览器访问 **<http://127.0.0.1:8080/>**。页面和 API 实际来自服务器，浏览器可在本地来源请求麦克风；这不需要域名，也无需忽略 HTTPS 证书错误。IP 演示后端已允许此精确来源，使用它的登录 Cookie 与公网 IP 登录分别保存。服务器 `.env` 还需填写 `REALTIME_URL`、`REALTIME_MODEL` 和 `REALTIME_API_KEY`，见 [实时配置](DEPLOY_ALIYUN.md#实时与翻译)，并重启后端。本机密钥不随发布包上传。不要通过更改浏览器全局安全设置绕过限制。
