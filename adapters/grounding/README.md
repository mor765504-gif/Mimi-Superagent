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

区间形状遵循已集成的 G0 `moodle-gateway/v1` 契约
（`attendance/moodle/gateway/contracts.mjs` 与 `adapters/moodle_gateway/contract.py`）：

- `weeks` 元素严格为 `{week, start_date, end_date}`。
- `explicit_breaks` 元素严格为 `{start_date, end_date, evidence_refs}`，其中
  `evidence_refs` 必须非空，且每项是有效的 G0 EvidenceRef。
- 顶层 `evidence_refs` 也使用 G0 EvidenceRef；所有数组必须是 JSON list。
- 不接受旧 `start/end` 别名，也不接受额外字段、重复教学周或重叠区间。

`week_for` 将只读端口的六字段提取为快照；mapping 保留全部字段交给
`adapters.moodle_gateway.contract.validate_teaching_calendar` 校验，使用其独立副本
进行查询。非法快照在查询区间前抛 `ValueError`（G0 `ContractError` 为其子类），
不会因查询日期缺覆盖而绕过校验，也不另造一套日历校验规则。
测试中的完整日历和 EvidenceRef 均为合成数据，见 `tests/test_calendar_port.py`。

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

以下为首轮施工历史证据，不代表本次修复基线：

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
无 F0 契约变更/新依赖请求。I0 接线后仍需工具注册烟测与 GC 跨语言日历一致性验证。

### RW-R3-shape 修复证据

基线 `8253ccef`；先将所有区间 fixture 改为 G0 形状、补齐合成 EvidenceRef，
增加旧形状拒绝及 G0 非法快照拒绝测试，再修改实现。上述 grounding 完整命令的 RED：
`Ran 35 tests in 0.012s` / `FAILED (failures=2, errors=15)`。
旧形状拒绝测试单独 RED：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest adapters.grounding.tests.test_calendar_port.CalendarTests.test_legacy_start_end_shape_is_rejected -v
```

尾部：`AssertionError: ValueError not raised`；`Ran 1 test in 0.002s` /
`FAILED (failures=1)`。合成日历已独立通过 G0 校验器。
修改实现后，上述 grounding 完整命令 GREEN：`Ran 35 tests in 0.030s` / `OK`。
G0 回归命令及 GREEN：

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s adapters/moodle_gateway/tests -t .
```

`Ran 120 tests in 0.063s` / `OK`。两组均零失败/错误/跳过；保留全部原有日期、
break、unknown 与 revision 断言。仅证明本票离线 Python 行为及 G0 契约回归，
不证明 V4 全门、真实校历、GC 跨语言共用 fixture、Hermes 接线或部署。
本票按指令不 commit/push。回滚仅恢复本票三个文件到 `8253ccef` 的版本。
