# LLM Router

CPS3740 数据库课程项目。Django 管理台、MySQL 8.4 和兼容 Responses API 的 ASGI 中转服务共用六张业务表。上游可在管理台切换，计费金额仅作课程演示，统一以 USD 表示。

## 东京 Ubuntu 部署

在服务器的独立项目目录放置本仓库，并安装 Docker Engine 和 Compose 插件。将域名指向该机，确保 80/443 可达且由项目使用。复制配置并在服务器上填写。数据库密码、根密码和 Django 密钥分别使用随机值。真实 OpenAI 项目密钥填入服务器的 `OPENAI_API_KEY`。

```bash
cp .env.example .env
chmod 600 .env
```

按顺序启动 MySQL、迁移和导入 SQL。数据库容器在内部网络运行，Caddy 负责 HTTPS，应用容器由 ASGI 服务器提供流式响应。

```bash
docker compose up -d --wait db
docker compose build app
docker compose run --rm app python manage.py migrate

router_mysql() {
  docker compose exec -T db sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot --default-character-set=utf8mb4 "$@" "$MYSQL_DATABASE"' sh "$@"
}
router_mysql < sql/00_config.sql
router_mysql < sql/20_objects.sql

# 可选的课堂样例，用于预置查询与报告重现
router_mysql < sql/10_seed.sql
router_mysql --table --verbose < sql/30_queries.sql

docker compose run --rm app python manage.py createsuperuser
docker compose up -d
```

修改真实上游凭证后用 `docker compose up -d app` 更新容器。内置真实上游读取 `OPENAI_API_KEY`。若在控制台创建额外账号，凭证引用使用 `OPENAI_<项目>_API_KEY` 格式，并在 Compose 的 app 环境中显式传入该变量。实际可调用模型以 OpenAI 项目的访问权限和额度为准。示例费率可以在「模型」修改。

## 东京实例的原生服务

演示部署也支持 Ubuntu 原生 MySQL、systemd 和 Nginx。东京实例的项目目录为 `/opt/llm-router-course`，维护文件为 `/etc/llm-router-course.env`。Nginx 使用端口 80 验证证书并把访客重定向到 HTTPS 8443。原有 443 服务继续使用原端口。MySQL 应用连接使用本机 Unix socket。初始管理员为 `routeradmin`，其密码保存在服务器登录用户可读的 `~/.llm-router-course-admin`。

```bash
sudo systemctl status llm-router-course.service
sudo mysql --protocol=socket --table --verbose llm_router < sql/30_queries.sql
```

## 用个人 ChatGPT 订阅演示

个人订阅上游采用 OpenAI 的 [Sign in with ChatGPT 自托管授权](https://developers.openai.com/siwc/token-sharing-open-source/self-hosted-vms)。东京实例绑定到管理员 `routeradmin` 的内部用户 ID。只有绑定账号自己签发的中转站密钥可以使用其订阅授权。选用个人订阅上游期间，其他用户自动使用启用的模拟上游。需要单独切换到 API 项目用量时，可以使用 OpenAI 上游。

在本机开 SSH 转发，然后按终端提示用浏览器登录并授权订阅。OAuth 回调通过 SSH 到达服务器的临时回调监听器。终端成功提示后关闭 SSH 会话即可。

```bash
ssh -o ExitOnForwardFailure=yes -L 1455:127.0.0.1:1455 ubuntu@foxtrot.priestamiya.xyz \
  'sudo -u llm-router-course env DJANGO_DEBUG=1 ROUTER_SQLITE=1 /opt/llm-router-course/.venv/bin/python /opt/llm-router-course/manage.py authorize_chatgpt --output /var/lib/llm-router-course/chatgpt-plan.json'
```

在控制台启用「个人 ChatGPT 订阅」并设为当前上游，用管理员自己签发的 API 密钥调用。先在「模型」新增或启用订阅实际支持的模型，例如 `gpt-6.2-sol`，并在 CLI 用 `-m` 选择同一标识。订阅演示支持 Responses 文本 SSE。控制台记录的费用仍为课程模拟金额。演示结束，在 [ChatGPT 用量设置](https://chatgpt.com/settings/usage) 中撤回授权，再清理服务器会话文件。

## Codex CLI 与演示

1. 打开演示站点 HTTPS 地址，用【注册账号】创建普通用户，在「API 密钥」签发并复制密钥。
2. 将 [Codex 配置](deploy/codex-provider.toml) 保存为本机 `~/.codex/llm-router.config.toml`，核对 `base_url` 为部署的 HTTPS 地址加 `/v1`。在当前 shell 设置 `ROUTER_API_KEY`，然后运行下方命令。新部署默认启用模拟上游，可用 `-m gpt-5.2` 联调。东京演示站的订阅配置使用 `gpt-6.2-sol`。
3. 管理员登录直接进入「访问日志」查询主页。在「上游账号」确认个人 ChatGPT 订阅或 OpenAI API 项目上游已配置并设为当前上游，再用对应的模型运行 CLI。根据请求时间和状态找出记录，打开详情查看完整请求编号、来源、Token 和对应账单。普通用户登录可查看自己的日志和账单。
4. 选回「本地模拟」，通过行内编辑切换到超时、上游报错、慢速流。慢速流发出首段文本后停顿约 8 秒，其间按 Ctrl+C。用日志核对四种结果。恢复成功场景后，可以切回已授权的个人订阅上游。
5. 展示实体列表、详情和行内操作。在侧栏「用量分析」下打开「用户用量」和「模型用量」。以上面的 SQL 命令演示预置查询、两个视图、游标过程和触发器。

```bash
codex exec --profile llm-router --ephemeral --skip-git-repo-check 'Reply with a one-line greeting.'
```

也可以直接验证 JSON 和 SSE。把 `ROUTER_URL` 设为站点地址（例如 `https://router.example.com`）。

```bash
curl -sS -i "$ROUTER_URL/v1/responses" \
  -H "Authorization: Bearer $ROUTER_API_KEY" -H 'Content-Type: application/json' \
  --data '{"model":"gpt-5.2","input":"Say hello.","stream":false}'

curl -sS -i -N "$ROUTER_URL/v1/responses" \
  -H "Authorization: Bearer $ROUTER_API_KEY" -H 'Content-Type: application/json' \
  --data '{"model":"gpt-5.2","input":"Say hello.","stream":true}'
```

`X-Request-ID` 对应管理台记录的请求编号。应用保存请求时间、状态、耗时和上游用量等元数据。仅在同时收到输入和输出 Token 用量时生成账单。缓存 Token 作为用量明细，输入计费采用总输入 Token。真实调用在 OpenAI API 项目独立结算。

## 本地开发

使用 Python 3.13 和 MySQL 客户端开发库。创建 MySQL 8.4 数据库后，将对应的 `MYSQL_DATABASE`、`MYSQL_USER`、`MYSQL_PASSWORD`、`MYSQL_HOST` 和 `MYSQL_PORT` 导出到 shell。Unix socket 可以直接填入 `MYSQL_HOST`。SQL 按部署章节的同一顺序用 MySQL 命令行执行。

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export DJANGO_DEBUG=1
python manage.py migrate
python manage.py createsuperuser
python manage.py collectstatic --noinput
uvicorn config.asgi:application --host 127.0.0.1 --port 8000
```

界面和网关可用 `ROUTER_SQLITE=1` 做快速开发。该模式需要 `DJANGO_DEBUG=1`，使用控制台添加模型和模拟上游，选择该上游后即可发请求。课程 SQL 和验收报告使用 MySQL 8.4。

课程结束后先保留所需的报告和截图，再运行 `docker compose down` 下线。确认数据库和证书数据可删除时才加 `--volumes`。

可用 `DJANGO_DEBUG=1 ROUTER_SQLITE=1 python manage.py test router` 运行网关回归测试。

### 原生部署下线

结束演示后，运行 `sudo systemctl disable --now llm-router-course`。从 `/etc/nginx/sites-enabled/` 移除项目专用的 `llm-router-course-acme` 和 `llm-router-course-https` 链接，执行 `sudo nginx -t && sudo systemctl reload nginx`。如果 80 和 8443 仍专用于本项目，可以删除这两个项目 UFW 规则。确认已归档课程材料后再清理 `llm_router` 数据库、应用目录和管理员凭证文件。
