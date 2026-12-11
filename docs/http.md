# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。

## 班报字段

`/v1/measurements?generation=N` 返回某一代公告的领证统计，并按发布父代给出 `previous` 和 `delta`。
一次咨询只有拿到办理出处（非空结果）才进入办成率的分母；同一咨询在两个窗口都办成，按 `event_impression_counts`
只计一次，而 `receipt_counts` 保留逐件回执数。`completion_rate` 为办成率，`completion_ratio` 同时给出精确分子分母。

- `rejected_receipts`：该代收到的退回件数；`previous.rejected_receipts` 为上一代的退回件数。
- `delta.completion_ratio`：新旧两代办成率之差的精确比例，可由原始回执重算；`delta.completion_rate` 为其浮点值，
  二者相差不超过十亿分之一。
- 办成回执按曝光时所属的 `generation` 归属，因此换班后才到站的旧公告回执仍计在旧公告名下；确认后再次查询即可看到新的差值。
- 退回回执重试由 `(impression, item, event)` 主键去重，件数不会重复累加。
- 统计计数与回执在同一事务内维护，单次查询读取同一时刻的回执，四个并发接待席的 95% 答复耗时至多 80 毫秒。

