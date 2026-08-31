# SmartAPI-Test Jenkins 与系统发布手册

> 版本：v0.2.0
> 更新日期：2026-08-18
> 适用对象：运维人员、测试负责人、发布负责人

---

## 目录

1. [发布总体流程](#1-发布总体流程)
2. [环境信息](#2-环境信息)
3. [SQL 数据库手册](#3-sql-数据库手册)
4. [Jenkins 持续集成](#4-jenkins-持续集成)
5. [系统发布手册](#5-系统发布手册)
6. [回滚方案](#6-回滚方案)
7. [发布后验证](#7-发布后验证)
8. [发布检查清单](#8-发布检查清单)

---

## 1. 发布总体流程

```
代码提交 → 触发 CI（Jenkins）→ 静态检查/单元测试 → 集成测试（真实用例）
   → 构建产物（Python 包 / Docker 镜像）→ 数据库升级（SQL 脚本）
   → 部署（Docker / 裸机）→ 冒烟验证 → 发布完成 → 归档（版本记录）
```

| 阶段 | 负责人 | 产物 |
| --- | --- | --- |
| 开发联调 | 开发/测试 | 代码、用例 |
| 代码评审 | 开发负责人 | MR/PR 通过 |
| CI 自动化测试 | Jenkins | 测试报告（JUnit/Allure） |
| 数据库变更 | DBA/运维 | SQL 脚本 |
| 构建 | Jenkins | whl 包 / Docker 镜像 |
| 发布 | 运维/发布负责人 | 部署完成的服务 |
| 验证 | 测试 | 冒烟测试报告 |

---

## 2. 环境信息

### 2.1 服务部署

| 环境 | 服务器 | 端口 | 说明 |
| --- | --- | --- | --- |
| 开发环境 | dev 服务器 | 8000 | 对应 `environments/dev.yaml` |
| 测试环境 | test 服务器 | 8100 | 对应 `environments/test.yaml` |
| 生产环境 | prod 服务器 | 8100 | 对应 `environments/prod.yaml` |

### 2.2 MySQL 数据库

| 项 | 值 |
| --- | --- |
| 地址 | 192.168.4.143 |
| 端口 | 3306 |
| 数据库名 | `smartapi` |
| 字符集 | `utf8mb4` / `utf8mb4_unicode_ci` |
| 配置位置 | `config/database.json` |

> 数据库配置为**可选**：未配置或连接失败时，系统自动回退 JSON 文件存储。

### 2.3 运行时依赖

- Python 3.10+（推荐 3.12）
- Node.js 18+（仅前端构建需要）
- MySQL 8.0（可选）
- Docker / docker compose（可选）

---

## 3. SQL 数据库手册

### 3.1 建库

```sql
CREATE DATABASE IF NOT EXISTS `smartapi`
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;
```

> 也可通过 `smartapi db init` 命令自动创建库与表（推荐）。

### 3.2 建表脚本

共 6 张业务表：执行记录、压测任务、压测样本、操作日志、报告、Mock 路由。

```sql
USE `smartapi`;

-- 1. 执行记录
CREATE TABLE IF NOT EXISTS `executions` (
    `id`          VARCHAR(32)  NOT NULL COMMENT '执行记录ID',
    `case_file`   VARCHAR(500) NOT NULL COMMENT '用例文件路径',
    `status`      VARCHAR(20)  NOT NULL DEFAULT 'pending' COMMENT '执行状态:pending/running/success/failed',
    `started_at`  DATETIME     NULL COMMENT '开始时间',
    `finished_at` DATETIME     NULL COMMENT '结束时间',
    `result`      MEDIUMTEXT   NULL COMMENT '执行结果(JSON)',
    `error`       TEXT         NULL COMMENT '错误信息',
    `created_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    KEY `idx_status` (`status`),
    KEY `idx_started_at` (`started_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. 压测任务
CREATE TABLE IF NOT EXISTS `load_test_tasks` (
    `id`          VARCHAR(32)  NOT NULL COMMENT '压测任务ID',
    `config`      MEDIUMTEXT   NULL COMMENT '压测配置(JSON)',
    `status`      VARCHAR(20)  NOT NULL DEFAULT 'running' COMMENT '任务状态:running/success/failed',
    `started_at`  DATETIME     NULL COMMENT '开始时间',
    `finished_at` DATETIME     NULL COMMENT '结束时间',
    `result`      MEDIUMTEXT   NULL COMMENT '压测结果(JSON)',
    `error`       TEXT         NULL COMMENT '错误信息',
    `created_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `deleted`     TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除',
    `deleted_at`  DATETIME     NULL COMMENT '软删除时间',
    PRIMARY KEY (`id`),
    KEY `idx_status` (`status`),
    KEY `idx_started_at` (`started_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. 压测样本（请求详情）
CREATE TABLE IF NOT EXISTS `load_test_samples` (
    `id`              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '样本ID',
    `task_id`         VARCHAR(32)  NOT NULL COMMENT '压测任务ID',
    `seq`             INT          NOT NULL DEFAULT 0 COMMENT '样本序号(从0开始)',
    `elapsed_sec`     DOUBLE       NULL COMMENT '相对时间(秒)',
    `latency`         DOUBLE       NULL COMMENT '耗时(毫秒)',
    `success`         TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否通过:1-成功 0-失败',
    `status_code`     VARCHAR(16)  NULL COMMENT 'HTTP状态码',
    `error`           TEXT         NULL COMMENT '失败原因',
    `request_details` MEDIUMTEXT   NULL COMMENT '请求详情(JSON数组)',
    `created_at`      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    PRIMARY KEY (`id`),
    KEY `idx_samples_task` (`task_id`),
    KEY `idx_samples_task_status` (`task_id`, `success`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. 操作日志
CREATE TABLE IF NOT EXISTS `operation_logs` (
    `id`         VARCHAR(64)  NOT NULL COMMENT '日志ID',
    `time`       DATETIME     NOT NULL COMMENT '操作时间',
    `action`     VARCHAR(100) NOT NULL COMMENT '操作动作',
    `target`     VARCHAR(500) NOT NULL COMMENT '操作对象',
    `status`     INT          NOT NULL COMMENT '操作状态',
    `operator`   VARCHAR(100) NOT NULL DEFAULT 'system' COMMENT '操作人',
    `detail`     TEXT         NULL COMMENT '操作详情',
    `cost_ms`    INT          NULL COMMENT '耗时(毫秒)',
    `created_at` DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `deleted`    TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除',
    `deleted_at` DATETIME     NULL COMMENT '软删除时间',
    PRIMARY KEY (`id`),
    KEY `idx_time` (`time`),
    KEY `idx_action` (`action`),
    KEY `idx_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. 报告元数据
CREATE TABLE IF NOT EXISTS `reports` (
    `file`         VARCHAR(255) NOT NULL COMMENT '报告文件名',
    `kind`         VARCHAR(20)  NOT NULL DEFAULT 'execution' COMMENT '报告类型:execution/load_test',
    `execution_id` VARCHAR(32)  NULL COMMENT '关联执行记录ID',
    `size`         INT          NULL COMMENT '文件大小(字节)',
    `modified_at`  DATETIME     NULL COMMENT '文件修改时间',
    `created_at`   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `deleted`      TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除',
    `deleted_at`   DATETIME     NULL COMMENT '软删除时间',
    PRIMARY KEY (`file`),
    KEY `idx_kind` (`kind`),
    KEY `idx_created_at` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 6. Mock 路由
CREATE TABLE IF NOT EXISTS `mock_routes` (
    `id`          INT AUTO_INCREMENT NOT NULL COMMENT '路由ID',
    `config_file` VARCHAR(255) NOT NULL COMMENT 'Mock配置文件',
    `path`        VARCHAR(500) NOT NULL COMMENT '请求路径',
    `method`      VARCHAR(10)  NOT NULL DEFAULT 'GET' COMMENT '请求方法:GET/POST/PUT/DELETE',
    `status_code` INT          NOT NULL DEFAULT 200 COMMENT '响应状态码',
    `body`        MEDIUMTEXT   NULL COMMENT '响应体',
    `headers`     TEXT         NULL COMMENT '响应头(JSON)',
    `delay`       FLOAT        NOT NULL DEFAULT 0 COMMENT '模拟延迟(秒)',
    `rules`       MEDIUMTEXT   NULL COMMENT '匹配规则(JSON)',
    `sort`        INT          NOT NULL DEFAULT 0 COMMENT '排序权重',
    `created_at`  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    `deleted`     TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除',
    `deleted_at`  DATETIME     NULL COMMENT '软删除时间',
    PRIMARY KEY (`id`),
    KEY `idx_config_file` (`config_file`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
```

### 3.3 升级脚本（v0.1.0 → v0.2.0）

旧版本（v0.1.0，仅 JSON 存储）升级到 v0.2.0 启用 MySQL 时，直接执行 3.2 节建表脚本即可（全部为 `CREATE TABLE IF NOT EXISTS`，幂等）。

若数据库中已存在旧表结构，系统启动时会自动执行两类兼容操作：

```sql
-- ① 为旧表补充软删除字段（自动执行，无需手工处理）
ALTER TABLE `load_test_tasks`
  ADD COLUMN `deleted` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '软删除标记:0-正常 1-已删除',
  ADD COLUMN `deleted_at` DATETIME NULL COMMENT '软删除时间';

-- ② 为注释为空的列补充字段注释（自动执行）
ALTER TABLE `executions` MODIFY COLUMN `id` VARCHAR(32) NOT NULL COMMENT '执行记录ID';
```

> 手工执行完建表脚本后，可在应用内执行 `smartapi db init` 完成剩余兼容校验。

### 3.4 常用运维 SQL

```sql
-- 查询最近 50 条执行记录
SELECT id, case_file, status, started_at, finished_at
FROM `executions`
ORDER BY started_at DESC
LIMIT 50;

-- 统计各状态执行记录数量
SELECT status, COUNT(*) AS cnt
FROM `executions`
GROUP BY status;

-- 查看最近 7 天执行量
SELECT DATE(started_at) AS day, COUNT(*) AS cnt
FROM `executions`
WHERE started_at >= DATE_SUB(CURDATE(), INTERVAL 7 DAY)
GROUP BY DATE(started_at)
ORDER BY day DESC;

-- 查询未完成的压测任务
SELECT id, status, started_at
FROM `load_test_tasks`
WHERE deleted = 0 AND status = 'running';

-- 查询失败样本 TOP10（按耗时降序）
SELECT seq, latency, status_code, error
FROM `load_test_samples`
WHERE task_id = 'xxx' AND success = 0
ORDER BY latency DESC
LIMIT 10;

-- 操作日志统计（Top 操作）
SELECT action, COUNT(*) AS cnt
FROM `operation_logs`
WHERE deleted = 0
GROUP BY action
ORDER BY cnt DESC;

-- 磁盘空间占用 TOP 表
SELECT table_name, ROUND(((data_length + index_length) / 1024 / 1024), 2) AS size_mb
FROM information_schema.tables
WHERE table_schema = 'smartapi'
ORDER BY size_mb DESC;

-- 清理：软删除 30 天前的操作日志（物理删除）
DELETE FROM `operation_logs`
WHERE deleted = 1 AND deleted_at < DATE_SUB(NOW(), INTERVAL 30 DAY);

-- 备份（在 MySQL 服务器执行）
mysqldump -h 127.0.0.1 -u root -p smartapi > smartapi_backup_$(date +%Y%m%d_%H%M%S).sql
```

---

## 4. Jenkins 持续集成

### 4.1 前置准备

| 项 | 要求 |
| --- | --- |
| Jenkins 插件 | Pipeline、Git、JUnit、Allure、Docker、Credentials Binding |
| Jenkins Agent | 安装 Python 3.10+、pip、Node.js 18+（或使用 Docker Agent） |
| 凭据 | Git 凭据、Docker Registry 凭据、生产部署服务器凭据 |

### 4.2 Jenkinsfile（声明式流水线）

```groovy
pipeline {
    agent any

    parameters {
        choice(name: 'TARGET_ENV', choices: ['dev', 'test', 'prod'], description: '目标环境')
        choice(name: 'DEPLOY_MODE', choices: ['docker', 'bare'], description: '部署方式')
        string(name: 'CASE_TAG', defaultValue: 'smoke', description: '用例标签过滤（留空跑全部）')
        booleanParam(name: 'RUN_INTEGRATION', defaultValue: true, description: '是否执行集成测试')
    }

    environment {
        PY = 'python'
        PIP = 'pip'
    }

    stages {
        stage('检出代码') {
            steps {
                checkout scm
            }
        }

        stage('安装依赖') {
            steps {
                sh '${PY} -m venv .venv'
                sh '.venv/bin/${PIP} install -e ".[dev]"'
            }
        }

        stage('单元测试') {
            steps {
                sh '.venv/bin/python -m pytest tests/ -v --tb=short --junitxml=report.xml'
            }
            post {
                always {
                    junit testResults: 'report.xml', allowEmptyResults: true
                }
            }
        }

        stage('集成测试') {
            when { expression { return params.RUN_INTEGRATION } }
            steps {
                script {
                    def tagOpt = params.CASE_TAG ? "--tags ${params.CASE_TAG}" : ""
                    sh ".venv/bin/smartapi run testcases/ -e ${params.TARGET_ENV} ${tagOpt} --report --report-dir reports/ || true"
                }
            }
            post {
                always {
                    junit testResults: 'reports/junit/*.xml', allowEmptyResults: true
                }
            }
        }

        stage('前端构建') {
            steps {
                dir('web') {
                    sh 'npm ci'
                    sh 'npm run build'
                }
            }
        }

        stage('构建产物') {
            steps {
                sh '.venv/bin/python -m build --wheel'
                sh 'docker build -t smartapi-test:${BUILD_NUMBER} .'  // DEPLOY_MODE=docker 时
            }
        }

        stage('数据库升级') {
            when { expression { return params.TARGET_ENV == 'prod' } }
            steps {
                sh """
                    mysql -h ${MYSQL_HOST} -u${MYSQL_USER} -p${MYSQL_PASS} \
                        < sql/upgrade_${params.TARGET_ENV}.sql
                """
            }
        }

        stage('部署') {
            steps {
                script {
                    if (params.DEPLOY_MODE == 'docker') {
                        sh 'docker compose up -d --build'
                    } else {
                        sh 'pip install dist/*.whl'
                        sh 'nohup smartapi web --host 0.0.0.0 --port 8100 > smartapi.log 2>&1 &'
                    }
                }
            }
        }

        stage('冒烟验证') {
            steps {
                sh '.venv/bin/python -m pytest smoke_test.py -v'
            }
        }
    }

    post {
        always {
            archiveArtifacts artifacts: 'dist/*.whl, reports/*.html, report.xml', allowEmptyArchive: true
        }
        success {
            echo "发布成功: ${params.TARGET_ENV}"
        }
        failure {
            echo "发布失败，请检查日志或执行回滚"
        }
    }
}
```

### 4.3 GitLab CI 示例（.gitlab-ci.yml 已内置）

项目已内置 `.gitlab-ci.yml`，GitLab CI 可直接使用：

```yaml
test:
  stage: test
  image: python:3.12-slim
  before_script:
    - pip install -e ".[dev]"
  script:
    - python -m pytest tests/ -v --tb=short --junitxml=report.xml
    - python -m pytest testcases/ -v --tb=short --junitxml=integration-report.xml
  artifacts:
    reports:
      junit:
        - report.xml
        - integration-report.xml
    when: always
```

### 4.4 触发方式

| 方式 | 说明 |
| --- | --- |
| 代码推送 | 监听 master/main 分支 push 触发 |
| 定时构建 | 每天凌晨跑回归（`H 2 * * *`） |
| 手动构建 | 发版时手动触发并填参数（环境/部署方式/标签） |

---

## 5. 系统发布手册

### 5.1 发布前检查

- [ ] `pyproject.toml` 版本号已更新
- [ ] `doc/08-版本更新记录.md` 已记录本版变更
- [ ] 单元测试、集成测试全部通过
- [ ] SQL 升级脚本评审通过并已在测试库演练
- [ ] 生产数据库已完成备份
- [ ] 发布窗口已与相关方确认
- [ ] 回滚方案已就绪

### 5.2 发布步骤（Docker 方式）

```bash
# 1. 构建并启动
docker compose up -d --build

# 2. 确认容器健康
docker compose ps
docker logs -f smartapi-test

# 3. 执行数据库初始化（可选，幂等）
docker exec -it smartapi-test smartapi db init

# 4. 冒烟验证
curl http://127.0.0.1:8100/docs
smartapi run testcases/smoke/ -e prod
```

### 5.3 发布步骤（裸机方式）

```bash
# 1. 备份当前版本
pip freeze > backup_requirements_$(date +%Y%m%d).txt

# 2. 安装新版本
pip install dist/smartapi_test-0.2.0-py3-none-any.whl

# 3. 备份旧数据库
mysqldump -h 192.168.4.143 -u root -p smartapi > smartapi_before_v0.2.0.sql

# 4. 执行数据库升级
mysql -h 192.168.4.143 -u root -p < upgrade_0.2.0.sql
# 或
smartapi db init

# 5. 重启服务
# Windows
net stop smartapi-service; net start smartapi-service
# Linux (systemd)
sudo systemctl restart smartapi

# 6. 冒烟验证
curl -s http://127.0.0.1:8100/api/health
```

### 5.4 生产环境注意事项

- 生产环境建议用 `supervisor` 或 `systemd` 托管进程，保证开机自启与崩溃拉起
- MySQL 密码通过环境变量/密钥管理注入，禁止明文入库
- 压测任务避免与生产高峰重叠
- 发布窗口建议：工作日晚间或周末低峰期
- 保留最近 N 个版本的 wheel 包与镜像，便于快速回滚

---

## 6. 回滚方案

### 6.1 代码/服务回滚

```bash
# Docker
docker compose down
git checkout v0.1.0
docker compose up -d --build

# 裸机
pip install smartapi_test-0.1.0-py3-none-any.whl
# 或
pip install -r backup_requirements_$(date +%Y%m%d).txt
sudo systemctl restart smartapi
```

### 6.2 数据库回滚

> 原则：**先备份，后升级；不删除旧表，只做可逆变更**。建表均为 `CREATE TABLE IF NOT EXISTS`，且只增字段、不改删字段，因此 v0.1.0 → v0.2.0 升级可逆。

```sql
-- 如遇异常需回退数据库（示例：删除新增的软删除字段）
ALTER TABLE `load_test_tasks`
  DROP COLUMN `deleted_at`,
  DROP COLUMN `deleted`;

-- 恢复备份
mysql -h 192.168.4.143 -u root -p smartapi < smartapi_before_v0.2.0.sql
```

### 6.3 回滚决策

| 情况 | 处理 |
| --- | --- |
| 功能异常影响测试 | 立即回滚服务，保留数据 |
| 数据库结构异常 | 回滚服务 + 恢复数据库备份 |
| 压测任务异常 | 停止任务，检查样本数据，必要时清理任务 |
| 服务无法启动 | 回滚到上一版本，排查启动日志 |

---

## 7. 发布后验证

### 7.1 服务验证

```bash
# API 文档可访问
curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8100/docs   # 期望 200

# 健康检查
curl -s http://127.0.0.1:8100/api/health
```

### 7.2 功能冒烟

```bash
# 执行冒烟用例集
smartapi run testcases/smoke/ -e prod --report --report-dir reports/

# 压测冒烟（低并发）
smartapi loadtest testcases/load/api.yaml --concurrency 5 --duration 10
```

### 7.3 数据库验证

```sql
-- 确认 6 张表存在
SHOW TABLES FROM `smartapi`;

-- 确认可正常写入（执行一条用例后）
SELECT COUNT(*) FROM `executions`;
SELECT COUNT(*) FROM `operation_logs`;
```

### 7.4 发布后归档

- 更新 `doc/08-版本更新记录.md`
- 打 Tag：`git tag vX.Y.Z && git push --tags`
- 归档构建产物（wheel 包、Docker 镜像、报告）
- 通知相关方发布完成

---

## 8. 发布检查清单

```markdown
## vX.Y.Z 发布检查清单

### 发布前
- [ ] 代码已合入 master/main，CI 全绿
- [ ] 版本号与版本记录已更新
- [ ] SQL 脚本已评审、已备份数据库
- [ ] 回滚方案确认

### 发布中
- [ ] 构建产物生成成功
- [ ] 数据库升级成功
- [ ] 服务部署成功、进程健康

### 发布后
- [ ] 冒烟测试通过
- [ ] 数据库读写验证通过
- [ ] Tag 已打、报告已归档
- [ ] 已通知相关方

负责人：__________  日期：__________
```
