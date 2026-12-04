# 新配包排法的对照与换版

维修角可以在不动维修台开单的前提下，试运行一套新的配包排法。排法只决定**三路证据如何融合**，三路证据本身不变：维修词召回（`wording`）、接口余量（`clearance`）、同布况历史试缝（`known_fit`）。

| 排法代码 | 融合口径 |
|---|---|
| `RRF-12` | 现行排法，每路贡献 `1/(12+名次)`，即原 RRF 常量 12 |
| `BORDA-V1` | 试用排法，按 Borda 计数：每路贡献 `该路候选数-名次`，未入路为零 |

两种排法的物理门槛、库存门槛和三路召回完全一致，因此一次对照只隔离“融合方式”这一个变量。

## 开单时冻结证据

每次 `recommend-kit` 都会随推荐单冻结：当站已审核可用库存（`recommendation_stock`）、每个在档候选在三路中的名次（`recommendation_route_evidence`），以及推荐单自身记录的指南版、指南指纹和实测版本。对照重放只读这些冻结证据，因此对照期间维修台照常开新单，新单不会混进正在跑的旧对照。

推荐响应和 `recommendation-note` 同时给出 `arrangement`（本单使用的排法）和 `arrangement_slip`（启用该排法的主管签字号；默认旧排法为 `null`）。

## 对照流程

1. 管理员 `open-trial`：登记一个对照号，收纳**当前指南下**已开的全部推荐单，逐单落 `pending`。没有推荐单不能开对照；新排法已启用后不能再以旧排法为基线开对照。
2. 操作员 `process-trial`（可带 `limit`，默认每批 5 单）：按冻结证据重放两种排法。中途中断后再次调用即从剩余 `pending` 续跑；每单在 `trial_tickets` 只有一行，重跑不会重复计入。后台 worker 每轮自动推进最早的运行中对照一批。
3. 全部处理完后对照转为 `complete`，`trial-note` 汇总总数、待处理、可比较、无法比较及分歧单。
4. 管理员用 `trial-note` 口径的指纹和自己的签字号 `sign-trial`。指纹不匹配、没有一张可比较单、或指南已更新，都不能签署。
5. 管理员 `swap-arrangement` 凭已签对照启用新排法。同一基线排法只允许换出一次：`arrangement_swap` 对基线有唯一索引，两人同时提交时写锁下必有一方被约束挡回。

## 无法比较的老单

重放时按冻结库存重算门槛。若一张老单没有任何一个有料候选，记为无法比较而不是计入胜负：

- `material_shortage`：存在因缺料被拒的候选（库存不足）；
- `no_candidate`：仅因物理接口不符而无候选；
- `missing_freeze`：早于冻结机制、缺少重放证据的历史单。

无法比较的单保留原因，不计入 `comparable`，也不参与分歧统计；一张可比较单都没有的对照不能签署。

## 指南更新与作废

`publish-guide` 发布新指南时，旧指南下所有 `running/complete/signed` 的对照一律置为 `void`，已作废的对照不能签署也不能换版。已经完成的换版仍保留在 `arrangement_swap` 历史中。需要在新指南下重新开对照、重新签署后才能再次换版。

```sh
python3 -m app call open-trial --role admin --body '{"trial":"TRIAL-1"}'
python3 -m app call process-trial --role operator --body '{"trial":"TRIAL-1"}'
python3 -m app call trial-note --body '{"trial":"TRIAL-1"}'
python3 -m app call sign-trial --role admin --body '{"trial":"TRIAL-1","fingerprint":"<note 中的口径指纹>","slip":"SIGN-SWAP-1"}'
python3 -m app call swap-arrangement --role admin --body '{"trial":"TRIAL-1"}'
```

## 角色

| 命令 | admin | operator | viewer |
|---|---|---|---|
| `open-trial` / `sign-trial` / `swap-arrangement` | ✓ | | |
| `process-trial` | ✓ | ✓ | |
| `trial-note` | ✓ | ✓ | ✓ |
