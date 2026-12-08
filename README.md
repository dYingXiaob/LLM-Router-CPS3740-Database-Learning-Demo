# CPS3740 LLM Router

A bilingual Django console and Responses API gateway backed by MySQL 8.4. The console manages users, models, upstreams and router keys, and connects each request to its usage and simulated bill. A local Mock upstream supports both JSON and server-sent events.

[Local demo walkthrough](docs/live-demo.md) · [Regression checks](docs/acceptance.md) · [Crow’s Foot ERD](docs/erd/schema.svg)

## English classroom quick start

Use an isolated MySQL 8.4 database for the local demonstration. The seed creates non-login fixture users and sample requests. A newly registered user and a request through the selected Mock upstream provide the live application evidence. The classroom charges are simulated USD amounts.

### Start a local Docker demo

Run these commands in Bash from the project root with Docker Engine, the Compose plugin and Python 3. The project name below gives this lab its own database volume. The local web server binds to loopback.

```bash
python3 - <<'PY'
import os
from pathlib import Path
from secrets import token_hex

path = Path(".env.classroom")
if not path.exists():
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        print("ROUTER_DOMAIN=localhost\nMYSQL_DATABASE=cps3740_classroom\nMYSQL_USER=llm_router", file=f)
        for name in ("MYSQL_PASSWORD", "MYSQL_ROOT_PASSWORD", "DJANGO_SECRET_KEY"):
            print(f"{name}={token_hex(32)}", file=f)
        print("OPENAI_API_KEY=", file=f)
PY

dc() {
  env -u MYSQL_DATABASE -u MYSQL_USER -u MYSQL_PASSWORD -u MYSQL_ROOT_PASSWORD \
      -u DJANGO_SECRET_KEY -u ROUTER_DOMAIN -u OPENAI_API_KEY \
      docker compose -p cps3740-classroom --env-file .env.classroom "$@"
}
demo_mysql() {
  dc exec -T db sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql -uroot --default-character-set=utf8mb4 "$@" "$MYSQL_DATABASE"' sh "$@"
}

dc up -d --wait db
dc build app
dc run --rm --no-deps app python manage.py migrate
```

On first setup of the **classroom database**, load the configuration, SQL objects and sample data. Create an administrator with a password you choose.

```bash
demo_mysql < sql/00_config.sql
demo_mysql < sql/20_objects.sql
demo_mysql < sql/10_seed.sql
dc run --rm --no-deps app python manage.py createsuperuser

dc run --rm --no-deps -d --name cps3740-classroom-web \
  -p 127.0.0.1:8000:8000 -e DJANGO_DEBUG=1 \
  -e DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1 app
```

Open the [local console](http://127.0.0.1:8000/login/). Choose **English**, then sign in. Administrators land on **Access logs**. Registered ordinary users land on **API keys**. **English** and **简体中文** are available on both authentication pages and in the console header. Django stores the selection in the browser’s `django_language` cookie for one year. A new browser first uses a supported browser language and otherwise falls back to English.

For a later run with the same classroom volume, start the database and web service using the commands above. The existing administrator and database records are available. To stop this local demo, use `docker stop cps3740-classroom-web` followed by `dc down`.

### Native development and translations

The native application runs on Linux, including Ubuntu in WSL2. The existing subscription credential lock uses the Unix `fcntl` module. Use Python 3.13, the MySQL client development headers, a C compiler, pkg-config and GNU gettext. Create a virtual environment and install the project requirements.

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

For MySQL, export `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_HOST` and `MYSQL_PORT` for your isolated schema. A local Unix socket path also works as `MYSQL_HOST`. Leave `ROUTER_SQLITE` unset. Run these commands from the repository root in the activated environment.

```bash
export DJANGO_DEBUG=1
python manage.py compilemessages
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py createsuperuser
uvicorn config.asgi:application --host 127.0.0.1 --port 8000
```

Use the native MySQL client with the same local schema and load the three SQL files in the same order as the Docker demo. The seed accounts are inactive. Register through the console or use the administrator you created to issue a working router key.

The editable English and Simplified Chinese catalogs and their compiled files are in `router/locale/{en,zh_Hans}/LC_MESSAGES/`. The web language code is `zh-hans`. Django supplies the standard authentication, password help and form-validation translations. After changing interface text, update the catalogs and recompile them before starting the native service.

```bash
(cd router && python ../manage.py makemessages -l en -l zh_Hans -i 'migrations/*' -i 'test*.py' --no-wrap)
# Review the msgstr entries in both django.po files.
python manage.py compilemessages
```

The Dockerfile compiles both catalogs from source during its build. Migration `0003_translated_display_metadata` records translated model and choice labels in Django’s migration state. Its database operation list is empty. The MySQL comparison covers the definitions and contents of all six populated tables. [Migration verification](docs/acceptance.md#schema-and-billing)

### Tests and SQL demonstration

```bash
# Fast regression suite in the documented development configuration
DJANGO_DEBUG=1 ROUTER_SQLITE=1 python manage.py test router --verbosity 2

# MySQL regression suite on a dedicated local instance.
# Export your local MYSQL_* values first. The test login needs rights on test_<MYSQL_DATABASE>.
env -u ROUTER_SQLITE DJANGO_DEBUG=1 python manage.py test router --verbosity 2 --noinput

# Run the ORM and template checks
DJANGO_DEBUG=1 ROUTER_SQLITE=1 python manage.py check
DJANGO_DEBUG=1 ROUTER_SQLITE=1 python manage.py makemigrations --check --dry-run

# In the Docker classroom shell that defines demo_mysql
demo_mysql --table --verbose < evidence/mysql/inventory.sql
demo_mysql --table --verbose < sql/30_queries.sql
```

The numbered SQL script runs the three retrieval predicates, three set operations, three joins, three subqueries, two grouped queries, both views, the cursor procedure and the trigger demonstration. Its last transaction displays the fixture key before and after revocation, then rolls back. Execute the script in the classroom database.

## 简体中文

本项目使用 Django 和 MySQL 8.4 管理六张业务表。模拟上游可演示 JSON 响应、流式响应、超时、上游报错和客户端断开。费率以每百万 Token 计，账单为模拟美元金额。

使用上方的 Docker 命令建立独立的本地数据库，导入 SQL，并通过 `createsuperuser` 创建管理员。登录、注册以及控制台右上角都提供 **English / 简体中文** 按钮。切换后继续停留在当前页面，筛选条件、页码和语言偏好可以保留。

管理员登录后进入访问日志，可查看六张业务表及「用户用量」「模型用量」两张报表。普通用户可签发和撤销自己的密钥、查看自己的访问日志并核对模拟账单。示例配置中的域名使用 `router.example.com`。启用自己有权使用的上游时，通过环境变量或本地授权文件提供凭证。

[项目功能与数据设计](docs/requirements.md) · [本地演示步骤](docs/live-demo.md) · [浏览器复测](evidence/README.md)
