# 示例调用

## 等待摸牌

analyze_hand
```json
{"hand":"123m456p789s1122z","visible":"1z"}
```
向听 0。东剩 1，南剩 2，共 3 张未见。

## 摸牌后选择

analyze_hand
```json
{"hand":"123m456p789s11223z"}
```
切西 3z，听东南。若改用下面的防守输入，优先切目标对手打过的一万。
```json
{"hand":"123m456p789s11223z","strategy":"defense","threat_river":"1m"}
```

## 三麻副露

analyze_hand
```json
{"players":3,"hand":"123p789s1122z","melds":["555z"],"visible":"44z"}
```

## 四麻计分

score_hand
```json
{"hand":"123m456p789s11222z","win_tile":"2z","method":"ron","seat":"2z","round_wind":"1z"}
```
南家东场，荣和南。自风一番 40 符，1300 点。
points.total 是总收入。荣和看 main，自摸时 main 是庄家支付额，additional 是其他闲家各自支付额。庄家自摸时每家付 main。另看对应 bonus 本场加算及 kyoutaku_bonus 供托。
未传的立直、宝牌、本场、供托默认均不计。赤五必须用 0 明示。未建模一发、海底、河底、抢杠、岭上等特殊条件。
