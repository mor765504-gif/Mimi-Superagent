# Grounding（R3）

Python 3.11、标准库 `datetime/zoneinfo`；运行环境须有 IANA tzdata。
时间结果直接使用 F0 `adapters.capability_contracts.CapabilityResult`，无新同义类型、
网络、模型、数据库、日历加载器或真实学校数据。

## 时间接口

```python
now(tz: str | None, *, clock: Callable[[], datetime] | None = None) -> CapabilityResult
weekday(date_str: str) -> CapabilityResult
convert(datetime_str: str, from_tz: str | None, to_tz: str | None) -> CapabilityResult
```

- `now` 默认读取一次系统 UTC 时钟；注入时钟必须返回 aware datetime。时区必须由
  参数或宿主绑定的已确认用户偏好提供；不使用机器本地时区、地理位置或模型猜测。
  空/未知时区返回 `status=unknown`、`gaps=[timezone_unspecified]`、
  `data.reason=needs_clarification`，且不读取时钟。
- `weekday` 输入严格 `YYYY-MM-DD`；返回 `iso`、ISO 星期编号（周一=1）与英文星期名。
- `convert` 支持 `YYYY-MM-DD` 或 `YYYY-MM-DDTHH:MM[:SS[.ffffff]][Z|±HH:MM[:SS]]`。
  带 offset 的输入仍须提供 `from_tz`，offset 必须匹配该地该时刻；可用匹配的 offset
  选择 fold。无 offset 的重复本地时间返回 `unknown`、`reason=ambiguous`、
  `gap=ambiguous_local_time`，并按 UTC 顺序给两个候选。不存在的时间返回 `unknown`、
  `reason=nonexistent`、`gap=nonexistent_local_time`、空候选，不生成平移后的目标时间。
- datetime 的 `source/target` 含 ISO 字符串、日期、timezone、UTC offset、`is_dst`、`fold`。
  `day_delta` 是目标日期减源日期的有符号天数，`crosses_day` 明确表示是否跨日。
  `now` 的日期差相对同一瞬间的 UTC 日期。`weekday` 的日期差为 0。
- date-only 保持输入日期，源/目标 `iso` 均为该日期，`day_delta=0`；不补午夜。
  date-only 的 offset、DST 为 null，因为日期不确定一个瞬间。
- 非法 ISO 日期/时间、offset 与源时区冲突、naive 注入时钟抛 `ValueError`。
  `CapabilityResult.to_dict()` 可直接 JSON 序列化；usage/evidence/job 均为空，不伪造来源。

`TOOL_SCHEMAS` 是可 JSON 序列化的三个 `{name, description, inputSchema}` 对象。
description 只陈述能力；无关键词路由。I0 负责 Hermes 原生可见性/MCP 注册、工具名冲突
及异常映射，时钟注入参数不暴露给模型。

## 教学日历端口

```python
@runtime_checkable
class TeachingCalendarPort(Protocol):
    # read-only properties: period, timezone, revision, weeks, explicit_breaks, evidence_refs
    ...

week_for(date: datetime.date | str, calendar: TeachingCalendarPort | Mapping) -> dict
FakeTeachingCalendar(period, timezone, revision, weeks, explicit_breaks, evidence_refs)
```

端口是 GC TeachingCalendar 的结构化只读视图，也接受同字段 JSON mapping；
没有 provider 加载方法、持久化或第二份校历。Fake 仅容纳调用方传入的合成数据，无默认校历。
输入必须含 Moodle DESIGN §7.1 的六字段；revision 原样回传、不自行生成。
`week_for` 按设计直接返回 `{week: int|null, reason, calendar_revision}`；不是另一种能力 envelope。

GC 尚未施工，设计未规定 `weeks/explicit_breaks` 的内部字段。本包使用以下最小区间约定，
**接线时须由 GC/I0 对齐，不代表已验证 GC 实现**：

```json
{
  "period": "synthetic-period",
  "timezone": "Asia/Kuala_Lumpur",
  "revision": "synthetic-r1",
  "weeks": [{"week": 42, "start": "2026-10-01", "end": "2026-10-02"}],
  "explicit_breaks": [{"start": "2026-10-03", "end": "2026-10-04"}],
  "evidence_refs": ["synthetic:example"]
}
```

起止均包含；不要求区间恰好七天，不向前后推算。覆盖的教学区间 reason=`teaching`；
明确 break 区间 week=null/reason=`break`；缺覆盖 week=null/reason=`unknown`，不称 holiday。
调用方负责选择 period/course scope、验证来源证据；默认时区由 GC 提供，本端口要求显式字段。
输入只接受日期，不把 datetime 自动裁剪为日期。缺字段/revision、坏区间、未知时区或任何
区间重叠抛 `ValueError`，不选一个冲突周次。不缓存，下一次调用直接消费新的 revision。

## 实际验证与边界

仓库根执行（禁止零测试或跳过代替通过）：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/grounding/tests -t . -v
```

在 F0 基线 `0f1a9532` 上，先仅写测试和两个空实现模块：
`Ran 32 tests in 0.010s` / `FAILED (errors=53)`（subtest 导致 error 数大于测试数）。
首轮实现：`Ran 32 tests in 2.622s` / `OK`，零跳过。
复核新增相同边界的 week/break 冲突回归测试，单测 RED：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest adapters.grounding.tests.test_calendar_port.CalendarTests.test_identical_week_and_break_range_is_rejected_as_conflict -v
```

实际尾部：`TypeError: '<' not supported between instances of 'NoneType' and 'int'`；
`Ran 1 test in 0.034s` / `FAILED (errors=1)`。修复排序只比较日期后，最终完整命令
33 测试通过，零失败/错误/跳过。

覆盖指定星期、伦敦↔吉隆坡跨日、2026 伦敦 fold/gap、显式 offset 消歧、date-only、
未知时区、F0 序列化，以及 Moodle 9/20–10/05 边界、无证据间隙、revision 更新与冲突拒绝。
本包离线测试不证明 V4 全门、GC Node/Python 共用 fixture、真实校历、Hermes 可见性或部署。
无 F0 契约变更/新依赖请求。I0 接线后仍需工具注册烟测，GC 到位后仍需跨语言日历一致性验证。
本票按指令不 commit/push。回滚：删除本票新增的 `adapters/grounding/` 目录。
