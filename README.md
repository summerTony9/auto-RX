# SME 非定向需求监控

这个服务会定时调用北京市企业融资综合信用服务平台金融机构端的非定向需求列表，一旦发现新的企业，就通过邮件通知。

默认行为：

- 每 5 分钟检查一次。
- 首次成功运行会发送一封基线邮件，列出现有企业和联系人。
- 新企业按 `enterpriseUnid` 去重；缺失时退化为企业名称。
- 邮件正文包含联系人姓名和联系电话。
- 登录态失效、接口超时或网络失败时不更新企业状态，并发送掉线提醒邮件。
- 掉线后恢复成功时，会发送一封恢复正常邮件。

## 配置

复制示例配置：

```bash
cp .env.example .env
```

编辑 `.env`，至少填写：

```text
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_USER=...
SMTP_PASSWORD=...
SMTP_FROM=...
SMTP_TO=receiver@example.com
```

登录 token 建议写入挂载文件，后续更新不用改 `.env`：

```bash
mkdir -p data
printf '%s\n' 'Bearer ...' > data/authorization.txt
```

程序默认读取 `/data/authorization.txt`，对应本地目录 `./data/authorization.txt`。文件内容可以是完整的 `Bearer ...`，也可以只放 token 字符串，程序会自动补 `Bearer `。

也可以配置账号密码，让程序在 token 失效后自动登录并把新 token 写回 `SME_AUTHORIZATION_FILE`：

```text
SME_LOGIN_USERNAME=你的登录账号
SME_LOGIN_PASSWORD=你的登录密码
SME_LOGIN_URL=https://www.smeservice.com/wx-xcx/rxapi/sys/auth/api/login
SME_LOGIN_PASSWORD_ENCODING=rsa
SME_LOGIN_REQUEST_FORMAT=json
```

启用后，接口返回 401/403 或“请先进行登录”时，程序会重新登录、更新 `data/authorization.txt`，并自动重试本次请求一次。当前金融机构端登录页要求密码 RSA 加密后提交，所以默认 `SME_LOGIN_PASSWORD_ENCODING=rsa`；`.env` 里仍填写原始密码，不要手动加密。不要把真实账号密码提交到 git，只放在服务器 `.env`。

本地只想看输出、不发邮件时，可以设置：

```text
SME_NOTIFY_MODE=console
SME_SEND_BASELINE=true
```

这时不需要填写 SMTP 配置，通知内容会打印到终端。

如果接口要求 Cookie，也填写：

```text
SME_COOKIE=...
```

## Docker 部署

```bash
docker compose up -d --build
docker compose logs -f
```

状态文件保存在 `./data/state.json`，不要删除它，除非你想重新建立基线。

首次成功启动默认会发送一封基线邮件；之后只对新增企业发邮件。

## 服务器部署命令

在服务器上执行：

```bash
git clone -b codex/sme-monitor git@github.com:summerTony9/auto-RX.git
cd auto-RX
cp .env.example .env
mkdir -p data
```

编辑 `.env`，填写 SMTP 配置，并二选一配置登录方式：

- 填写 `SME_LOGIN_USERNAME` 和 `SME_LOGIN_PASSWORD`，程序会自动换 token。
- 或手动写入 `data/authorization.txt`。

```bash
nano .env
```

启动：

```bash
docker compose up -d --build
docker compose logs -f monitor
```

更新登录 token：

```bash
cd auto-RX
printf '%s\n' 'Bearer 新token' > data/authorization.txt
docker compose restart monitor
```

如果 `.env` 已填写 `SME_LOGIN_USERNAME` 和 `SME_LOGIN_PASSWORD`，通常不需要手动执行上面的 token 更新命令。

更新代码到最新版本：

```bash
cd auto-RX
git fetch origin
git checkout codex/sme-monitor
git pull --ff-only origin codex/sme-monitor
grep -q '^SME_OFFLINE_FAILURE_THRESHOLD=' .env && sed -i 's/^SME_OFFLINE_FAILURE_THRESHOLD=.*/SME_OFFLINE_FAILURE_THRESHOLD=1/' .env || echo 'SME_OFFLINE_FAILURE_THRESHOLD=1' >> .env
docker compose up -d --build monitor
docker compose logs -f monitor
```

说明：掉线提醒依赖监控进程仍在运行。如果整台服务器关机、Docker 服务停止，程序本身无法发邮件，需要用云厂商监控或外部探活服务兜底。

## 常用命令

测试 SMTP 是否可用：

```bash
docker compose run --rm monitor python -m sme_monitor send-test-email
```

手动检查一次：

```bash
docker compose run --rm monitor python -m sme_monitor run-once
```

## 本地直接运行

不通过 Docker，也可以直接运行：

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
```

本地打印通知内容：

```bash
printf '%s\n' 'Bearer ...' > /tmp/sme-authorization.txt
SME_AUTHORIZATION_FILE=/tmp/sme-authorization.txt \
SME_NOTIFY_MODE=console \
SME_SEND_BASELINE=true \
SME_STATE_PATH=/tmp/sme-monitor-local-state.json \
python -m sme_monitor run-once
```

第二次用同一个 `SME_STATE_PATH` 运行时，如果没有新企业，会输出无新增。

查看日志：

```bash
docker compose logs -f monitor
```

更新登录态后重启：

```bash
printf '%s\n' 'Bearer 新token' > data/authorization.txt
docker compose restart monitor
```

## 目标接口

服务调用：

```text
GET https://www.smeservice.com/wx-xcx/rxapi/buildView
```

固定参数：

```text
key=100
moduleName=credit-demand
viewType=demand_view
queryMap={}
paramsMap={"type":"2","tabKey":"demand_hall_tab"}
```

分页参数由程序控制：

```text
pageSize=20
pageNum=1..SME_MAX_PAGES
```

## 环境变量

必填：

- `SME_AUTHORIZATION`、`SME_AUTHORIZATION_FILE` 或 `SME_LOGIN_USERNAME`/`SME_LOGIN_PASSWORD`
- `SMTP_HOST`
- `SMTP_PORT`
- `SMTP_USER`
- `SMTP_PASSWORD`
- `SMTP_FROM`
- `SMTP_TO`

可选：

- `SME_AUTHORIZATION_FILE`，Docker 默认 `/data/authorization.txt`
- `SME_LOGIN_USERNAME`，登录账号；配置后 token 失效会自动换新
- `SME_LOGIN_PASSWORD`，登录密码；只写在服务器 `.env`
- `SME_LOGIN_URL`，默认 `https://www.smeservice.com/wx-xcx/rxapi/sys/auth/api/login`
- `SME_LOGIN_PASSWORD_ENCODING`，默认 `rsa`，可选 `rsa`、`base64`、`plain`
- `SME_LOGIN_REQUEST_FORMAT`，默认 `json`，可选 `json`、`form`
- `SME_COOKIE`
- `SME_NOTIFY_MODE`，默认 `smtp`，本地调试可设为 `console`
- `SME_POLL_SECONDS`，默认 `300`
- `SME_PAGE_SIZE`，默认 `20`
- `SME_MAX_PAGES`，默认 `5`
- `SME_STATE_PATH`，默认 `/data/state.json`
- `SME_REQUEST_TIMEOUT_SECONDS`，默认 `20`
- `SME_REQUEST_RETRIES`，默认 `3`
- `SME_ERROR_NOTIFY_COOLDOWN_SECONDS`，默认 `3600`
- `SME_OFFLINE_FAILURE_THRESHOLD`，默认 `1`，连续失败几次后发送掉线提醒
- `SME_SEND_BASELINE`，默认 `true`
- `SME_SMTP_MODE`，默认 `starttls`，可选 `starttls`、`ssl`、`plain`

## 本地测试

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
pytest
```
