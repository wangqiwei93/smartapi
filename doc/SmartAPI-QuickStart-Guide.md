# SmartAPI-Test 快速上手指南

> 智能声明式 API 自动化测试平台 | 10 分钟从零到执行

---

## 1. 安装

**前提**: Python 3.10+

    pip install -e .

带 Web 管理界面:

    pip install -e ".[web]"

验证:

    smartapi --version

## 2. 初始化项目

    mkdir my-api-tests && cd my-api-tests
    smartapi init

生成目录结构:

    my-api-tests/
    ├── testcases/       # 测试用例 (YAML)
    ├── environments/    # 环境配置
    ├── mock/            # Mock 配置
    ├── reports/         # 测试报告
    └── conftest.py

## 3. 编写第一个用例

创建 `testcases/hello.yaml`:

    name: "Hello SmartAPI"
    base_url: "https://httpbin.org"
    tags: [smoke]

    steps:
      - name: "GET 请求"
        request:
          method: GET
          url: "/get"
          params:
            hello: "smartapi"
        asserts:
          - target: status_code
            operator: eq
            expected: 200
          - target: body
            expression: "$.args.hello"
            operator: eq
            expected: "smartapi"

## 4. 执行测试

    # CLI 执行
    smartapi run testcases/hello.yaml

    # 按标签筛选
    smartapi run testcases/ --tags smoke

    # 指定环境
    smartapi run testcases/ --env dev

    # pytest 执行
    pytest testcases/ -v

    # 并发执行
    smartapi run testcases/ --workers 4

## 5. 核心概念速查

### 用例结构

| 字段 | 说明 | 必填 |
|------|------|------|
| `name` | 用例名称 | 是 |
| `base_url` | 接口基础地址 | 否(可由环境配置提供) |
| `tags` | 标签筛选 | 否 |
| `variables` | 用例级变量 | 否 |
| `steps` | 测试步骤列表 | 是 |

### 请求配置

    steps:
      - name: "POST 请求"
        request:
          method: POST          # GET/POST/PUT/DELETE/PATCH
          url: "/api/users"
          headers:
            Authorization: "Bearer ${token}"
          params:               # Query 参数
            page: 1
          body:                 # 请求体 (JSON)
            username: "admin"
        timeout: 10             # 超时秒数

### 断言

| target | 说明 | expression |
|--------|------|------------|
| `status_code` | 状态码 | 不需要 |
| `body` | 响应体 | JSONPath 如 `$.data.token` |
| `header` | 响应头 | Header 名称 |
| `response_time` | 响应时间(ms) | 不需要 |

**常用运算符**: `eq` `neq` `gt` `lt` `contains` `not_contains` `regex` `in` `is_null` `is_not_null` `type_is` `length_eq` `length_gt` `length_lt`

### 数据提取 (跨步骤传递)

    steps:
      - name: "登录"
        request: { method: POST, url: "/api/login" }
        extract:
          - name: token
            type: jsonpath
            expression: "$.data.token"
        asserts:
          - { target: status_code, operator: eq, expected: 200 }

      - name: "查询用户"
        request:
          method: GET
          url: "/api/user/info"
          headers:
            Authorization: "Bearer ${token}"    # 引用提取值
        asserts:
          - { target: status_code, operator: eq, expected: 200 }

### 变量与内置函数

    variables:
      order_no: "ORD-${timestamp()}"
      trace_id: "${uuid()}"
      phone: "${random_phone()}"
      email: "${random_email()}"
      sign: "${md5(secret)}"

**函数速查**: `timestamp()` `uuid()` `now()` `random_int()` `random_phone()` `random_email()` `random_name()` `random_id_card()` `md5(v)` `base64_encode(v)`

### 环境配置

创建 `environments/dev.yaml`:

    name: dev
    base_url: "https://dev-api.example.com"
    variables:
      admin_user: "admin"
      admin_pass: "ENC(gAAAAABm...)"    # 加密存储
    headers:
      X-Env: "development"

使用:

    smartapi run testcases/ --env dev

### 鉴权 (7 种)

    # Bearer Token
    auth: { type: bearer, token: "eyJ..." }

    # 自动获取+缓存 Token
    auth:
      type: token
      token_url: "/api/login"
      token_method: POST
      token_body: { username: "admin", password: "123" }
      token_jsonpath: "$.data.access_token"
      token_cache_ttl: 3600

    # Basic / API Key / JWT / OAuth2 / Custom 脚本

### 步骤依赖与条件跳过

    steps:
      - id: "login"
        name: "登录"
        request: { ... }

      - id: "profile"
        name: "查询"
        depends_on: ["login"]          # login 成功后才执行
        skip_if:
          variable: "env_status"
          operator: "neq"
          value: "production"
        request: { ... }

### 循环与重试

    # 固定次数循环
    loop: { times: 5 }
    # 引用 ${loop_index} 和 ${loop_item}

    # 条件循环 (轮询)
    loop:
      max_iterations: 10
      condition: { variable: "status", operator: "neq", value: "done" }
      interval: 2

    # 重试
    retry:
      max_retries: 3
      retry_interval: 1
      retry_on_status: [500, 502, 503]

## 6. 其他功能

### Mock 服务

    smartapi mock-server --port 8000

Mock 配置 (`mock/api.yaml`):

    routes:
      - path: "/api/login"
        method: POST
        status_code: 200
        body: { code: 0, data: { token: "mock_token" } }
        rules:
          - condition: { body.username: "invalid" }
            status_code: 401
            body: { code: 401, msg: "认证失败" }

### Web 管理界面

    smartapi web --port 8100

访问 `http://127.0.0.1:8100`，支持用例管理、在线执行、报告查看、环境配置。

API 文档: `http://127.0.0.1:8100/docs`

### MCP Server (AI 编辑器集成)

    smartapi mcp --transport stdio

在 Cursor/Claude Desktop 配置后，可通过自然语言生成用例、执行测试、分析失败。

### 通知推送

支持钉钉、飞书、企业微信、邮件、WebHook 五种渠道。

### 敏感信息加密

    # 设置密钥
    export SMARTAPI_SECRET_KEY="your_secret_key"

    # CLI 加密
    smartapi encrypt "my_password"

    # YAML 中使用
    variables:
      password: "ENC(gAAAAABm...)"

### Docker 部署

    docker-compose up -d
    # Web API: http://localhost:8100
    # Mock:    http://localhost:8000

## 7. CLI 命令速查

| 命令 | 说明 |
|------|------|
| `smartapi init` | 初始化项目 |
| `smartapi run <path>` | 执行用例 |
| `smartapi validate <path>` | 校验用例格式 |
| `smartapi list <path>` | 列出用例 |
| `smartapi generate` | 根据描述生成用例 |
| `smartapi import-openapi` | 从 OpenAPI 导入 |
| `smartapi schema` | 输出 YAML Schema |
| `smartapi inspect` | 分析用例质量 |
| `smartapi analyze` | 分析失败原因 |
| `smartapi data` | 生成 Mock 数据 |
| `smartapi encrypt/decrypt` | 加密/解密 |
| `smartapi report` | 执行并生成 HTML 报告 |
| `smartapi web` | 启动 Web 服务 |
| `smartapi mock-server` | 启动 Mock 服务 |
| `smartapi mcp` | 启动 MCP Server |

---

> 完整文档: [01-快速入门](01-快速入门.md) → [02-用例编写详解](02-用例编写详解.md) → [03-高级功能](03-高级功能.md) → [04-鉴权与Mock](04-鉴权与Mock.md) → [05-Web管理与MCP](05-Web管理与MCP.md)