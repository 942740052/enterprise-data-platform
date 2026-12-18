# 通用企业数据中台

面向一家企业内部的多个工作空间和业务域，统一交付数据接入、加工、目录、质量、权限、发布、消费和运维。工作空间管理资产和权限边界，业务域组织本域的数据模型与指标。

## 本地启动

启动 Docker 引擎，在仓库根目录运行以下命令。首次构建会下载 Java、Node 和容器依赖。

```powershell
docker compose up --build --detach --wait --wait-timeout 180
docker compose run --build --rm pipeline seed-techops
docker compose --profile schedule up --build -d scheduler
```

打开 [工作台](http://localhost:5173)，用演示账号登录。调度器启动后会从 PostgreSQL 和 S3 各运行一次，随后每小时执行。「零售经营」显示交易指标，「技术运营」显示 IT 工单指标。工作台和对象存储只绑定本机回环地址。这套环境用于本地开发与验收。

| 账号 | 本地演示密码 | 可见空间 |
| --- | --- | --- |
| `demo-owner` | `LocalOwner!2026` | 零售经营的 A/B 门店，技术运营 |
| `demo-retail` | `LocalRetail!2026` | 零售经营的 A 门店 |

可在 [健康检查](http://localhost:5173/actuator/health) 验证应用与数据库，在 [OIDC 配置](http://localhost:5173/auth/realms/platform/.well-known/openid-configuration) 验证登录服务。自定义端口和本地容器参数可以从 `.env.example` 复制到 `.env` 后调整。停止环境用 `docker compose --profile pipeline --profile schedule down`，本地数据卷会保留。

默认查询 2026 年 11 月 1–2 日。零售的两个演示账号分别可核对实付 250.00 元和 170.00 元，退款均为 30.00 元。使用 `demo-owner` 打开技术运营，可以核对 4 个创建工单、3 个解决工单和平均解决用时 560.00 分钟。相同快照复用原发布版本。[当前 API 合同](contracts/openapi.yaml) · [验收明细](docs/04-双业务域验收样例.md)

```powershell
# 从终端查看最近 10 次运行，每行是一条批次记录
docker compose run --rm pipeline history --limit 10
# 手动重新提取、校验和发布指定数据集
docker compose run --rm pipeline run retail
docker compose run --rm pipeline run techops
```

也可以用 `demo-owner` 进入工作空间，点击「批次运维」按状态筛选运行记录。完成入仓的批次会显示同步方式、记录条数和可用的入仓位点。发布版本单独显示，便于区分入仓成功和质量通过。工作空间通过独立的运维授权开放此入口。

点击「质量中心」查看逐批规则结果、异常数量、处理建议和项目版本，也可从「批次运维」打开对应报告。勾选「仅看异常」可以定位被质量规则拦截的批次。普通门店账号只能在看板查看数据是否过期或缺失。

用 `demo-owner` 打开「发布管理」，可以核对版本、查看质量报告、填写原因并回滚。回滚后，该数据集的看板和 API 都会使用选中的历史版本，定时与手动更新暂停。点「恢复发布」切回原版本后允许继续更新。初次部署只有一个版本，可按[本地联动示例](docs/05-系统联动指南.md#在本地验证一次联动)生成第二个版本。每次操作以「最近操作」里的处理结果为准。[发布操作与恢复说明](docs/05-系统联动指南.md#发布回滚与恢复)

演示样本的源数据截至 2026 年 11 月 3 日。超过 90 分钟后，即便重新运行成功，也会看到「数据已过期」。这是在提示源数据时间，历史指标仍可用于验收。接入方请处理新增的 [STALE 状态](docs/05-系统联动指南.md#指标时效与质量报告)。

零售首次接入使用一致性快照，后续只读取上次入仓位点之后的新增、更新与删除。工单按完整分区清单接入。两个域都把原始批次和清单保留在本地对象存储，可在临时表重建数据并逐行对比当前入仓结果。以下核验使用已有的数仓和对象存储，不连接业务源。请在对应数据集空闲时运行。

```powershell
docker compose run --rm --no-deps pipeline verify-archive retail
docker compose run --rm --no-deps pipeline verify-archive techops
```

## 项目入口

| 文档 | 用途 |
| --- | --- |
| [立项与需求](docs/01-立项与需求.md) | 通用范围、业务流程、角色、源数据调研和首期规格 |
| [技术设计](docs/02-技术设计.md) | 平台对象、连接器契约、数据发布、权限、前后端设计和运维 |
| [实施与验收](docs/03-实施与验收.md) | 开工步骤、10 张工单、双域验收、发布与回滚 |
| [双业务域验收样例](docs/04-双业务域验收样例.md) | PostgreSQL 零售交易与 S3 CSV IT 工单的接入配置、预期和复用检查 |
| [系统联动指南](docs/05-系统联动指南.md) | 业务项目供数、消费项目查指标、API 示例和联调顺序 |

## 第一阶段交付

先通过 PostgreSQL 接通一个零售主题，从源数据到已发布指标打通一条链路。随后通过 S3 CSV 注册 IT 工单主题，复用已有目录、质量、权限、发布和查询。IT 工单的交付应只增加域配置、模型、指标定义和测试样例。平台改动进入通用组件工单，并通过两域回归验证。

当前交付 PostgreSQL 一致性快照与有序增量、S3 CSV 清单快照、原始批次归档与重放核验、质量中心、版本化发布、受控回滚与恢复、指标看板，以及 Docker Compose 环境中的小时调度、失败重试和批次历史。后续工单包括受控补数、服务身份、目录与血缘、生产编排接入。[调度规则与联动方式](docs/05-系统联动指南.md)
