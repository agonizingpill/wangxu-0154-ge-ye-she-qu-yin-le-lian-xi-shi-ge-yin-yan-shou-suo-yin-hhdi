# 隔页 · 社区音乐练习室隔音验收索引值班交接

上游提供练习室隔音验收报告及索引事件序号，下游采用可灰度切换且阻止撤回报告回显的实时报表检索。

报告撤销晚于索引代际仍禁止旧代或回滚重新展示。在线计算依据为验收日志游标增量倒排、稳定流量桶与回滚后当前资格重验。

## 模块和业务规则

- 练习室结构验收台账。登记练习室隔音上限与构造。封闭房间时撤回所有验收查询中的可使用提示。
- 隔音验收报告。报告保留现场平均噪声读数与描述，以房间版及报告状态裁决是否具备上线依据。
- 索引事务日志。发布记录读写按实际验收事件顺序；报告版与日志行为一致，生成新索引按连续游标回放。
- 索引代际与增量倒排。每代复制父代已验收文档，再按游标差异更新倒排。完成后代不可直接编辑；可对比热词和覆盖度。
- 灰度线上查询与回滚。稳定请求桶控制索引切流，回滚只切指针；旧代仍需逐验实时报告和房间资格。
- 补编版与欠件。交班版之外按积压变更出补编版，一班修三份，未修的报告留作下一班欠件。

## 补编版工作流

交班版的词条和截至交班那一笔的送编、撤件记录决定哪些报告欠修。`repair-backlog` 报告当前欠件：

```sh
python3 -m app call repair-backlog --role viewer --body '{"generation": "base"}'
```

- 欠件来自交班游标之后的变更记录，按每份报告的最新一笔判断。旧报告撤了仍挂着词，记 `remove`；有效的新报告等着登词，记 `post`；两边都有记 `mixed`。
- 没入版就撤掉的报告既没有已登词条，也没有应登词条，因此不占工。无论来了多少份都一样。
- 同一份报告里同一个词出现多次只算一条。
- 一份报告的词要一起修完，不会只修一半。`capacity` 默认 3，即一班三份。
- 两边都有活时，选择必须同时覆盖清废词和登新词。同样三份工，能多清废词且不少登新词就换；否则能多登新词且不少清废词就换。

出补编版：

```sh
python3 -m app call build-supplement --role admin --request-key shift-1 \
  --body '{"generation": "patch", "parent": "base", "through": 2}'
```

- 结果是新代 `patch`，复制 `base` 的词条，按选中报告整份重写其词条。
- 响应逐份列出 `repaired`（含 `terms`，每项带 `add` 或 `remove`）和 `remaining`；`owed` 是修完后仍欠的报告。
- `supplement-record` 按补编版号查询同样的逐份明细，`report-repair-list` 可按报告过滤。交接结果事后仍可核对当时修了哪几份、留下哪一份。
- 同一 `generation`、`parent`、`through` 重试直接返回原结果，不会重复用工；参数不同则拒绝。HTTP 调用请带 `Idempotency-Key`，断线恢复后用原版号重试即可。
- 欠件多于三份时，未修的报告继续计入下一班。下一班以补编版为父代再出一版，`repair-backlog` 也接受 `generation` 和 `through` 限定范围。
- 晚到的撤件记录按它自己的序号归档。即使它落在上一班已出的补编版之后，上一班的交接记录不变；下一班按新的记录判断这份报告是否还欠。

## 使用演示记录走完整班次

1. `search-reports`（viewer）提交 `{"route": "route-base", "query": "quiet cello", "visitor": "visitor-7"}`。响应状态 200，核对 `{"reason": "matched", "generation": "base"}`。
2. `withdraw-report`（admin）提交 `{"report": "report9", "revision": 1}`。响应状态 200，核对 `{"revision": 2}`。
3. `append-change`（operator）提交 `{"change": "erase", "report": "report9", "revision": 2, "action": "remove"}`。响应状态 200，核对 `{"change": "erase"}`。
4. `build-generation`（admin）提交 `{"generation": "next", "parent": "base", "through": 2}`。响应状态 200，核对 `{"generation": "next"}`。
5. `shift-traffic`（admin）提交 `{"route": "route-base", "revision": 1, "live_generation": "base", "gray_generation": "next", "percent": 100}`。响应状态 200，核对 `{"revision": 2}`。
6. `search-reports`（viewer）提交 `{"route": "route-base", "query": "quiet cello", "visitor": "visitor-7"}`。响应状态 200，核对 `{"reason": "no_current_report", "generation": "next"}`。
7. `shift-traffic`（admin）提交 `{"route": "route-base", "revision": 2, "live_generation": "base", "gray_generation": "next", "percent": 0}`。响应状态 200，核对 `{"revision": 3}`。
8. `search-reports`（viewer）提交 `{"route": "route-base", "query": "quiet cello", "visitor": "visitor-7"}`。响应状态 200，核对 `{"reason": "no_current_report", "generation": "base"}`。
9. `repair-backlog`（viewer）提交 `{"generation": "base"}`。响应状态 200，核对 `{"owed": ["report9"], "owed_count": 1}`：交班版仍挂着三个词，撤件后都该清掉。
10. `build-supplement`（admin）提交 `{"generation": "patch", "parent": "base", "through": 2}`。响应状态 200，核对 `{"repaired_count": 1, "remaining_count": 0, "owed_count": 0}`；`repaired` 中 `report9` 的三个词均为 `remove`。
11. `repair-backlog`（viewer）提交 `{"generation": "patch"}`。响应状态 200，核对 `{"owed": [], "owed_count": 0}`。
