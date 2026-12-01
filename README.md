# 织梭纹样·多综织机错综复穿

按织台和优先级交接需要复穿的样片，签发后提供第一轮可返拆编号。

织梭工坊 · 5 人负责三台多综小织机的打样复穿。换梭后操作员录入经线张力、开口空隙与织纹重复长度。上一班按单项超线挑样，错综样需要反向找回穿线路径。

- 高张力和窄开口联动，单阈值反复漏报。
- 历史返拆标签和新批样片需分开。
- 仅能返拆两组，班长需要按风险分配织台。

**上游** 试织样片编号、织台、张力、开口与花纹周期，历史样片附拆解真值。

**下游** 按织台和优先级交接需要复穿的样片，签发后提供第一轮可返拆编号。

## 业务接口

| 模块 | 接口 |
|---|---|
| 试织批 | `GET /api/datasets` 查询，`POST /api/datasets` 按内容哈希登记 CSV |
| 织台校表 | `GET /api/calibrations` 查询各织台零点偏差范围，`PUT /api/calibrations/{loom}` 录入/更新校表 |
| 错综校验 | `POST /api/runs` 提交异步计算，`GET /api/runs/{id}` 读取状态、结果和指标 |
| 返穿优先次序 | `GET /api/domain/rethread-board/{run_id}` 提供下游结构化数据，`GET /api/runs/{id}/csv` 导出明细 |
| 织台返穿单 | `POST /api/runs/{id}/review` 复核签发，`GET /api/runs/{id}/handoff.csv` 导出已签发项目 |
| 审计 | `GET /api/audit` 读取导入、计算、签发、校表、失效、退回记录 |

## 模型与输入

**显式对角特征交叉与独立温标校准逻辑回归**

对张力、开口和重复长度保留主项，同时加入张力×开口和开口×重复的中心化交叉项。仅训练历史样片拟合缩放与分类，在独立校准批对分类 logit 拟合一元 sigmoid。留出比较交叉模型与主项基线的 Brier 与 ROC AUC。

## 换梭校表与可签规则

换梭后张力计和开口尺只能测得各自的**零点偏差范围**（各为 min/max 两个端点）。同一织台的待处理样片共用一组校表，模型与历史样片拟合结果保持不变，仅对待处理样片按偏差重算风险：

1. 对每条待处理样片，取张力偏差 min/max 与开口偏差 min/max 组合出的 **4 个角点情景**，用原模型各算一次校准概率。
2. **可签**必须同时满足：四个情景的概率都达到概率线（稳进且过线），且在所属织台的每个情景排序中都居前两名；同分时按样片编号升序。
3. 全部待处理样片都列入结果：满足可签且未被本台两席占满的为「当班复穿」，稳进过线但被挤占的为「候补复穿」，任一情景未过线的为「保留织样」。结果同时给出最差/最好情景风险与四角风险明细。
4. **校表失效**：校表数据一旦修改，涉及该织台的所有未签发计算单（含排队、计算中、已完成）立即标记为 `invalidated`，须按新校表重新计算；**已签发单保留原判定**，不受影响。
5. **并发口径**：签发与校表更新通过校表行锁串行化，签发以生效时刻的校表版本为准；计算期间校表被改的单子在落库前复查版本并转失效。

| CSV 字段 | 含义 | 格式 |
|---|---|---|
| `sample_id` | 记录编号 | text |
| `split` | 用途 | 训练 / 校准 / 留出 / 待处理 |
| `loom` | 织台 | ZS-1 / ZS-2 / ZS-3 |
| `tension` | 经线张力相对值 | 0–12 |
| `opening` | 开口间隙 mm | 1–25 |
| `repeat` | 纹样周期 cm | 1–30 |
| `fault` | 历史错综标签 | 0–1 · 可空 |

运行参数 `risk` 默认 0.7，范围 0.5–0.99。四角偏差下都达到阈值且处于织台每个情景首两位时列入当班复穿。提交计算前，涉及织台必须已有生效校表数据。

数据不足或输入口径不成立时，任务返回 `failed` 及诊断信息。演示使用固定种子；可用数据版本 SHA-256、运行参数与依赖版本复现。

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19525/healthz
```

API `http://127.0.0.1:19525`，OpenAPI 入口 `/docs`，数据库端口 `18025`（loopback）。
网关、FastAPI、计算 worker、MySQL 8、Redis 均由 Compose 管理。SQLAlchemy 负责持久化，scikit-learn/NumPy 与 SciPy 用于计算。

默认演示账号的邮箱为 `analyst@demo.local`、`reviewer@demo.local` 和 `viewer@demo.local`，统一密码 `Yangfan-demo-2026`。

| 角色 | 权限 |
|---|---|
| 分析员 `analyst` | 导入 CSV、提交计算、读取结果与导出 |
| 复核员 `reviewer` | 检查业务结果、签发或退回复核 |
| 观察员 `viewer` | 读取数据、计算、交接与审计 |

```bash
curl -fsS http://127.0.0.1:19525/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"Yangfan-demo-2026"}'
```

携带返回的 `token`，以 `Authorization: Bearer <token>` 访问业务接口。

## 演示班次

种子数据 `织梭纹样_rethread-board_2026-11-29.csv` 的文件可从数据版本接口导出。

1. 07:45 交班导入 织梭纹样_rethread-board_2026-11-29.csv 与历史拆解标签，并录入三台织机的零点偏差校表。
2. 08:00 批内核对训练、校准与留出来源。
3. 08:10 按 70% 概率线开始计算，待处理样按四角偏差情景评估。
4. 08:12 对照仅主效应模型的留出表现。
5. 08:20 复核高张力窄开口与低风险对照样，确认稳进过线与候补、保留判定。
6. 08:30 签发返穿，织台按每台两席安排；若校表再改，未签旧单自动失效并重算。

## 维护

- 在容器内重播 seed，执行 `docker compose exec -T backend python -m scripts.seed_demo`。同内容只登记一次；seed 同时为三台织机写入初始校表（张力 ±0.5、开口 ±1.5，版本 1）。
- 本地测试在 `backend/` 下执行 `python -m pytest`，业务规则与接口集成测试使用隔离内存库，无需 MySQL/Redis；测试依赖见 `requirements-dev.txt`。
- 本地开发可安装 `backend/requirements.txt`，进入 `backend/` 后为 API 与 worker 设置相同的数据库和 Redis 连接，再分别运行 `uvicorn src.main:app` 和 `python -m src.worker`。
- `backend/src/business` 存放数据生成、核心算法和业务交接，`models/routes/services` 管理存储、认证、任务和复核，`scripts/seed_demo.py` 与 `migrations` 负责初始化。
- `BACKEND_PORT`、`DB_PORT` 控制本机端口，`SEED_DEMO` 控制启动演示数据，`DB_PASSWORD` 和 `JWT_SECRET` 配置连接与签名。部署时使用独立签名密钥及数据库密码，并关闭演示数据。
- `Role`、`Stage`、`Decision` 位于 `src/constants/workflow.py`，用于 JWT、运行响应和复核接口。
- 停止本项目用 `docker compose down`，保留数据库与计算产物命名卷。

本项目采用 MIT 许可，详见 LICENSE。
