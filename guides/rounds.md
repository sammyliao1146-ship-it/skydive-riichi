# 一局只录一次，后续只传变化

每局调用一次 start_round，保存返回的 round_id 和 revision。每次 append_round 成功后使用最新 revision。两个工具都会直接返回 analysis 和每家 river_lengths，无需再调一次分析。开新局用新的 round_id。

## 开局或中途首次录入

```json
{
  "hand":"123m456p789s11223z",
  "my_river":"9m",
  "opponents":{
    "left":{"river":"14m","melds":[],"riichi":true},
    "opposite":{"river":"26p","melds":["555z"]},
    "right":{"river":"78s"}
  },
  "seat":"2z","round_wind":"1z","dora_indicators":"4p",
  "remaining_tiles":38,"scores":[25000,32000,18000,25000]
}
```

left 上家、opposite 对家、right 下家，me 自己。scores 按本人、上家、对家、下家排列。四麻到东风战东四局、半庄南四局或延长局时，开局可传 last=true。三麻用 players=3，省略 opposite 和该家的点数。
hand 是自己的完整暗手，不含已声明面子。对手的 hand 只能填写确实公开的牌（如复盘），不要猜牌。对手有新弃牌、面子或拔北时，若未提供新的公开手牌快照，旧公开手牌会失效。未知的牌河或副露可省略，建议只基于已输入的信息。

## 下一轮调用 append_round

将下方 round_id 替换为上次返回值。未变化的座位、面子和旧弃牌全部省略。

```json
{
  "round_id":"00000000000000000000000000000000","revision":0,
  "my_river":"3z","draw":"7s",
  "opponents":{"left":{"river":"3p"},"opposite":{"river":"6m"},"right":{"river":"2z"}},
  "remaining_tiles":34
}
```

现在上家牌河为 1m、4m、3p，对家为 2p、6p、6m，下家为 7s、8s、2z。刚才相同的请求原样重试返回 replayed=true，不重复追加。新版本即使再次出现相同牌也按新弃牌计。版本冲突时调用 get_round 核对，不盲目重放。

- river、my_river、melds、my_melds、dora_indicators、nuki、my_nuki 都是追加。牌串严格按时间顺序写，不能按花色重排。不要把完整旧牌河再发一次。
- 本人 13 张时先 draw 再 my_river，14 张时先 my_river 再 draw。可以分步发送。若有复杂操作或中途恢复，提交最终 hand 快照和新增 my_river，不同时传 draw。自己鸣牌时必须传最新 hand。
- 各家 riichi 和 my_riichi 立直后保持为真。scores 为最新完整点数。remaining_tiles 有新动作时可重新提供，省略则标为未知，不推测摸牌次数。
- 要保留被鸣的弃牌历史，面子写为 {"tiles":"333p","from_seat":"left","river_index":2}，引用上家第 3 张弃牌（从 0 起）。该牌仍用于现物判断，库存只计一次。普通字符串面子如 "555z" 表示来源弃牌未计入牌河。暗杠用 "ankan:1111z"。加杠传 kakan 或 my_kakan 的第四张，不重复新增面子。三麻拔北单列 "4z"。
- get_round 只需 round_id，返回完整 state、revision 和分析。end_round 传 round_id 和 revision 结束并清除本局。记录存于本机 SQLite，六小时无更新后不可用，下一次开局清理过期记录。请保留 round_id，不对外分享。

## 真人牌谱辅助弃牌

四麻在 start_round 或 append_round 传 `"strategy":"human"`，后续省略 strategy 即沿用。使用玉之间和王座之间的公开四麻牌谱训练的本地模型，不访问线上账号。13 张手牌先给出进张，实际摸牌后用 draw 告知新牌，若只传手牌快照，模型不把最后一张当作摸牌。切回原策略传 `"strategy":"auto"`。

```json
{"hand":"12356m456p78s1123z","seat":"2z","round_wind":"1z","strategy":"human"}
```

此例中原策略切南 2z，选用真人模式后建议切西 3z。按以下字段区分预测和最终决策。

- analysis.human_model.top 列出模型预测最可能被打出的前三种牌。share 是对所有候选做归一化的模型权重，前三项之和可能小于 1，不能用来估算和牌率、放铳率或名次。
- baseline 为第四版 auto 的选择，changed 为是否改动。reason 为 agree 表示两个选择一致，rerank 表示采用模型首选。tenpai、fold、push 表示沿用原有听牌、弃和或进攻决策。shanten、ukeire、close、dora、continuation、yaku 分别表示向听不符、损失进张过多、权重太接近、额外损失宝牌、损失后续等待质量或破坏做役路线。
- 最终切牌看 analysis.recommended_discard。已经立直、尚未摸牌、形状已和或已知刚吃碰而待切时，跳过模型。吃碰后的切牌以 consider_call 给出的合法组合为准，开局快照无法识别刚刚发生的吃碰。吃碰、杠牌与计分沿用原有逻辑。三麻和单手 analyze_hand 不支持 human。

### human 的防守估计

- `analysis.defense.opponents` 按家列出副露、明面宝牌、役牌、疑似染手花色 `flush_suit` 和三组以上面子时的单骑警戒 `tanki_alert`。染手信号综合副露花色和早巡舍牌。仅碰字牌时要求早巡集中打出另外两门。信号强度 0、1、2 依次表示无、初步、较强，不能确认听牌或具体役种。
- `analysis.defense.by_tile["6m"].by_seat.opposite` 等分项给出对该家即时放铳的估计概率 `ron_probability`、被荣和时的估计支付点数 `points_if_ron` 和二者乘积 `expected_loss`。各家乘积相加就是每种切法的即时预期失点，多响按家计入。现物只对相应对手计零。筋与壁不能排除单骑。警戒关闭时仍可能有其他危险，包括不足三组面子时的单骑。
- 这些估计依据历史实切。特定牌型和罕见大牌可能偏差较大。未计后续巡目、流局得失、和牌收益。实际放铳点数须看结算。点损与模型首选的 share 分开输出。
- `analysis.defense.before` 是加入失点比较前的 human 建议，`changed` 标记防守层是否改切。`human_model.reason` 为 `expected_loss` 表示因此改切。独自领先至少 4000 点，或在晚巡及末局独自领先时，`protect_lead` 开启。会提高对直击可能逆转排名的牌的警惕，保留有价值的听牌。缺少 scores 不推定领先。点差只改变防守取舍，不改变估计点损。

### 可选四麻策略 human_rl

在 start_round 或 append_round 传 `"strategy":"human_rl"`。只想切换已有牌局时，传 round_id、最新 revision 和新策略即可，无需重录牌河。后续省略 strategy 会沿用当前模式，传 `"strategy":"human"` 可切回原策略。

真人牌谱预训练的弃牌网络经过 100,000 小局 PPO 更新。本地推理固定选择合法候选中权重最高的牌。防守、已听牌或只剩一种可选弃牌时保留规则结果。鸣牌、杠、和牌检查和现有 human 的 reaction 逻辑相同。结果以 `analysis.recommended_discard` 为准。

- `analysis.rl_policy.reference` 是筛选前保留的策略参考切牌，`choices` 是可选切牌数。模式 greedy 表示网络选牌，constrained 表示只有一项可选。已立直、成和形、尚未摸牌、刚吃碰待切等阶段跳过网络。
- `analysis.human_model.top` 只对允许的切法归一化，share 是动作权重。单个候选的权重为 1 只表示没有其他选项。各家风险估计仍见 `analysis.defense`，其中 before 是本模式防守调整前的切牌。

## 如何读分析

analysis.risk_by_tile 对每张可切牌分别列出各家风险提示。genbutsu 表示该家自己的弃牌，也包括该家已经立直后、其他人打出且牌局继续的同种牌。立直和其他座位的弃牌在同一次更新里出现时，没有可靠的先后顺序，这批牌不作为该家立直后通过的牌。后续更新才会在 state.seats 中记录 passed。它不增加可见张数，也不改变原牌河。suji（筋）和 wall（壁）仅削弱两面听风险，partial 表示只覆盖一个方向。early_outside 是前三张弃牌的外侧参考，visible_honor 表示已见至少三张同种字牌。unknown 表示缺少上述信号。这些是启发式排序依据，不能据此断定某家在听什么牌或给出精确放铳概率。

## 自动攻守

四麻 auto 结合立直、副露组数、明面宝牌和牌河长度判断威胁。面对没有立直、恰好两组面子、牌河少于 12 张、面子中可见的宝牌或赤牌合计少于两张的对手，仍考虑危险度，但不会仅因这两组面子就优先弃和。这些条件只基于已知信息。选择切牌时，analysis.decision 返回 reason、最大可得进张 best_ukeire、实际建议进张 selected_ukeire 和相对最高对手的点差 lead。缺少点数时 lead 为空，不推断自己领先。

- develop 表示还未听牌，当前没有明确威胁，优先推进手牌。四麻会在相同向听数下平衡留宝牌、保留中张和进张数。四麻已有副露且没有弃和时，优先在相同向听数内维持可做的役，decision.yaku_route 会提示方向。若要主动弃和，改用 defense。
- tenpai 表示可以维持听牌。自弃振听时所有等待都无法荣和，因此比较切法时将这类等待的进张权重降为四分之一。对外报告的张数始终是实际未见数。
- push 表示面对威胁继续做一向听。通常要求只有一家威胁，并且至少有两张宝牌，或最大进张至少 12 张，牌山剩余 18 张及以下时提高到 16 张。四麻不足两张宝牌且最大进张不到 16 张时，另要求能切相对低风险的牌且保留至少 6 张进张。
- 四麻领先至少 8,000 点、最后一局独自领先，或晚巡最大进张少于 10 张时，面对威胁优先防守一向听。最后一局独自处于第四时，会放宽一向听的进攻条件，即使多家有威胁。缺少 last 或 scores 就不使用相应条件。
- fold 表示优先防守，通常包括同时面对多家威胁且尚未听牌的情况。先比较对威胁家的安全程度，再在同等安全的切法中优先保留牌效。

这些权重只用于切牌排序。可指定 efficiency 先比向听、进张和留宝牌，或 defense 优先多家共同现物，再按各家风险排序。已经立直时不建议自由切牌。

own_discard_waits 仅检查本人已打过的当前等待牌，不覆盖同巡和立直后漏和。四麻提供 seat 与 round_wind 后，听牌或建议切后听牌可查看 ordinary_tsumo_if_drawn，按普通自摸、已有立直、已知表指示牌计算，未见五按普通五估算，不含新增立直、里宝、本场、供托或特殊事件。


## 新版切牌与役种

- 四麻 auto 没有明确威胁、未声明面子且处于一向听时，对进张接近的最多三种切法各看最多八种进张。next_wait_estimate 表示继续摸到有效牌并切牌后，等待质量的加权估计。continuation_score 仅用于排序，不是和牌率。不会读取后续牌山。
- 门清听牌、有自风场风且点数和剩余牌数允许时，会比较最多三种候选在假设立直荣和时的等待、打点和危险度。wait_value_weight 是相对权重，不表示点数或立直指令。
- analysis.yaku_paths.stage 为 potential 时，routes 是可考虑的方向，不保证有役。open_tenpai 表示副露后听牌，waits 列出已实现路线中有役且未见的和牌张。route_ukeire 只统计这些牌。own_discard_wait 会检查全部形状等待，包括已见完或无役的张。它不能判断同巡漏和，实战仍须核对和牌权。
- 候选原始 improving 和 ukeire 始终保留，可能包含无役进张。出现 no_known_live_yaku_wait 时，当前最低向听下未发现已支持路线的有效和牌张。特殊役、临时事件役和打点用 score_hand 复核。

## 在当前弃牌上试算吃碰或大明杠

四麻等待摸牌时，先用 append_round 记入对方刚打的牌。若从当前局面首次录入，直接用 start_round。只有确认仍在鸣牌窗口，才用 consider_call 传 round_id、最新 revision、from_seat 和该张牌在来源牌河里的 river_index（从 0 起，即该家的 river_lengths 减 1）。工具无法从分家牌河判断多家动作的先后，也不检查客户端按钮。

例如，用 `{"hand":"123m456p78s1155z9p","opponents":{"right":{"river":"3s5z"}}}` 开局。传返回的 round_id、revision 和 `"from_seat":"right","river_index":1`，建议碰白，切 9p，进入听牌。第一次录入后不要把 5z 再追加一遍。

- check_win_first 表示可能成和，先核对役、振听、实际和牌权。pass 表示当前策略不推荐吃碰，不能据此认定所有其他动作都不合法。
- chi 或 pon 给出消耗牌 consume、随后切牌 discard、切后 shanten、役种方向 yaku_route 和符合该方向的未见进张 route_ukeire。own_discard_wait 提示切后听牌时的自弃振听。吃只看上家，切牌排除同牌与筋食替。
- 吃碰须降低向听，保留役牌、断幺九、混一色、清一色、对对和、三色同顺、一气通贯、混全带幺九或纯全带幺九等路径。尚未听牌时更谨慎，未确定的顺子组合通常只在能立即听牌时才开门。对手立直时仅考虑切共同现物且立即听牌的吃碰。建议独立于手动切牌模式。
- consider_call 完全只读。仅在实际鸣牌与随后弃牌都和建议一致时，把 append_on_confirmation 原样作为 append_round 的参数，可补充其间新观察到的点数、剩余牌和其他公开变化。实际操作不同则按实际情况追加。没有鸣牌就不要提交这份建议。


## 杠牌决策

摸牌后用 consider_kan 试算暗杠 ankan、加杠 kakan。当前暗手须已含摸牌。若上一笔用 draw 追加了该张牌，传 round_id 和 revision 即可。初次录入或提交完整手牌时，另传 drawn_tile 明确刚摸到的那张牌。对方刚打出的牌则用 consider_call 判断大明杠 daiminkan。三个动作都需提供最新 remaining_tiles，漏填时先通过 append_round 更新。

例如，start_round 输入 `{"hand":"1111z123456m78p22s","seat":"1z","round_wind":"1z","remaining_tiles":31}`。用返回的局号、版本和 `"drawn_tile":"1z"` 调用 consider_kan，预期建议暗杠东。试算不改变牌局。只在确认没有被抢杠且实际成立后才把 append_on_confirmation 交给 append_round。这一步保留 13 张等效状态，不能凭空补牌，也不附带弃牌。随后只追加实际观察到的变化。

1. 暗杠立即追加实际翻出的新指示牌。明杠或加杠在弃牌后或下一杠之前才追加该指示牌。每张只报一次。
2. 用 draw 报实际岭上牌并更新 remaining_tiles。例如实际摸到 6p，提交 `"draw":"6p","remaining_tiles":30`。若形状完成且确认是岭上自摸，score_hand 传 rinshan=true。
3. 若发生抢杠，杠未成立，不追加该杠、补牌或新指示牌。计分传 method=ron、chankan=true。不要从建议推定抢杠、振听或鸣牌窗口是否存在。

已立直时只考虑刚摸第四张、等待不变且原有每一种拆分都保留该暗刻的暗杠。无余牌、超出四杠上限或可能触发多人四杠流局时不建议杠。对手立直、末局独自领先、明显损失牌形或开门后缺少已支持的役种方向时也会放弃。pass 可以是策略性放弃，不等于游戏禁止杠。以客户端合法选项为准。
