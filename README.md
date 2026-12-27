# 给 Skydive 用的雀魂麻将助手

Skydive 可以在 Mac 上直接读取三家牌河和副露，调用本机 MCP 的 `human` 策略，判断该不该吃碰杠、摸牌后该手切还是摸切。**计算在本机完成，逐巡使用无需经过聊天窗口。** 助手提供建议和记牌功能，应用本身不会点击游戏。

| 牌桌变化 | 助手给出的信息 |
| --- | --- |
| 自己在等摸牌 | 按出牌家列出值得鸣的牌，按可能摸到的牌列出手切、摸切、和牌或杠的预案 |
| 对手打出一张牌 | 结合本人暗手、来源和局况，提示吃、碰、大明杠或过，列出用牌和吃碰后切牌 |
| 自己摸到一张牌 | 按实牌重算，标明手切或摸切，并检查暗杠、加杠和和牌机会 |
| 对手立直或加快副露 | 提示危险牌、威胁来源和预计放铳失点。风险估计只基于已知信息 |

## 先试一手

在「雀魂直算」中输入 `56p345m456s66m239s`，使用四麻 `human` 策略。下面是从同一副暗手分别出发的三种情况。

| 新信息 | 建议 |
| --- | --- |
| 上家打出 `7p` | 吃，用五筒、六筒，切九索 |
| 自己摸到 `4p` | 手切九索，留下四筒 |
| 自己摸到 `9s` | 摸切刚摸到的九索 |

`m p s z` 依次为万、筒、索、字，`1z–7z` 依次为东南西北白发中，`0m 0p 0s` 为赤五。第一次录入已摸牌的局面可以写 `56p345m456s66m239s+4p`。只给 14 张牌时，助手无法确定哪张是刚摸的。

## 首次安装

桌面版 2.3 适用于 Apple 芯片的 Mac，需 macOS 14 或更新版本、Swift 编译器和 Python 3.12。仅使用 MCP 时可跳过桌面版构建。运行模型无需安装训练依赖。

### 1. 安装本地计算服务

```sh
git clone https://github.com/sammyliao1146-ship-it/skydive-riichi.git
cd skydive-riichi
target="$HOME/.local/share/skydive-riichi"
mkdir -p "$target/guides"
python3.12 -m venv "$target/venv"
"$target/venv/bin/python" -m pip install -r requirements.txt
cp calculator.py human_defense.py human_loss.json human_discard.json human_policy.py \
   human_rl.py human_rl.json meld_advice.py yaku_paths.py kan_policy.py \
   rounds.py round_strategy.py server.py "$target/"
cp guides/*.md "$target/guides/"
```

### 2. 构建并打开雀魂助手

```sh
bash build_direct.sh "$HOME/Desktop"
open "$HOME/Desktop/雀魂助手.app"
```

构建脚本会检查本机客户端与 Skill 中的脚本是否一致。若桌面已有同名应用，脚本会停止。更新时可先构建到新的空目录，完成测试后再替换旧版。

1. 手动模式下，开局填本人暗手、已知牌河和副露，按 `⌘↩` 计算。以后每家只填新增牌。
2. 自动模式下，按 `⌘R` 框选三家牌河和副露，按系统提示授予屏幕录制权限，选择「自动」。画面稳定后，助手会比较六区变化并追加。重复帧会跳过，新位置的同名牌仍会记入。
3. 本人的新摸牌和实际弃牌要单独录入。确认吃碰杠已发生后再记账。检查下方「当前局面」可以修正误读，保存修正后会转回手动模式。

[窗口操作与快捷键](ThreeRivers/使用说明.txt) · [本机输入格式](ThreeRivers/skydive-play-riichi/references/direct.md)

### 3. 让 Skydive 读取 Skill

优先使用 [skydive-riichi-turns](ThreeRivers/skydive-riichi-turns/SKILL.md) 读取本巡建议。另有 [skydive-three-rivers](ThreeRivers/skydive-three-rivers/SKILL.md) 用于六区识别，[skydive-play-riichi](ThreeRivers/skydive-play-riichi/SKILL.md) 用于整局打牌与记账。把对应的完整目录放入宿主的 Skills 目录。使用 `~/.codex/skills` 的环境可以执行以下命令，已有同名目录会保留。

```sh
mkdir -p "$HOME/.codex/skills"
for skill in skydive-riichi-turns skydive-three-rivers skydive-play-riichi; do
  if [ ! -e "$HOME/.codex/skills/$skill" ]; then
    cp -R "ThreeRivers/$skill" "$HOME/.codex/skills/"
  fi
done
```

重新加载 Skill 后可以这样请求 Skydive。

> 使用 skydive-riichi-turns，读取雀魂助手当前局面。对手出牌时告诉我要不要吃碰杠，自己摸牌后说手切还是摸切。只给动作和简短理由。

## 直接接入 MCP

桌面版已内置客户端。同一局只用一个客户端记牌，避免重复追加。希望直接使用 MCP 的宿主可以用 stdio 启动 `$HOME/.local/share/skydive-riichi/venv/bin/python`，参数为 `$HOME/.local/share/skydive-riichi/server.py`。配置时把 `$HOME` 展开为实际路径。使用 Codex CLI 可以这样注册。

```sh
target="$HOME/.local/share/skydive-riichi"
codex mcp add skydive-riichi -- "$target/venv/bin/python" "$target/server.py"
codex mcp get skydive-riichi
```

第一次调用 `start_round` 时明确选用四麻 `human`。保存返回的 `round_id` 和 `revision`。

```json
{"hand":"56p345m456s66m239s","players":4,"strategy":"human"}
```

上家打七筒时调用 `append_round`。将示例局号和版本替换为服务返回的值。

```json
{
  "round_id":"00000000000000000000000000000000",
  "revision":0,
  "opponents":{"left":{"river":"7p"}}
}
```

- 从 `reaction` 读取吃碰杠建议。从 `draw_advice` 读取本人实际摸牌后的动作。普通弃牌看 `analysis.recommended_discard`。
- `get_round` 配合 `preview=true` 可以在等效 13 张时只读查看预案。预案不会写入实牌。版本冲突时先读回局面。
- `consider_call` 和 `consider_kan` 用于单独试算。明确纠错用 `correct_round`，小局结束用 `end_round`。
- 单手分析、计分与规则查询分别使用 `analyze_hand`、`score_hand`、`read_guide`。详见[增量牌局](guides/rounds.md)、[规则](guides/rules.md)、[策略](guides/strategy.md)和[示例](guides/examples.md)。

## 测试和性能

在仓库根目录执行以下命令。桌面测试会启动本机计算进程，无需打开游戏。

```sh
py="$HOME/.local/share/skydive-riichi/venv/bin/python"
"$py" -B -m unittest discover
"$py" -B verify_direct.py --app "$HOME/Desktop/雀魂助手.app" \
  --skill ThreeRivers/skydive-play-riichi --launches 20 --rounds 50
```

[2.3 版基准记录](turn-benchmark.json)中，常驻进程处理一次对手出牌、一次摸牌和一整张来牌预案的 P90 分别为 4.5 ms、10.1 ms 和 311.2 ms，每组 50 次。以上数字只覆盖本机应用到 MCP 的计算与返回，不含实时采集、Skydive 读取或游戏操作。冷启动和机器负载会影响实际耗时。

## 模型、数据与许可

- 四麻桌面版使用 [human 弃牌模型](simulation/human/README.md)，结合[防守评估](simulation/defense/README.md)和[做役与杠牌策略](simulation/routes/README.md)。MCP 另提供实验性 [human_rl](simulation/ppo/README.md)。[模拟对局](simulation/README.md)的排名仅反映所测规则和对手。
- 仓库附带模型参数、离线模拟记录和用于识别回归的局部牌面示例。原始训练牌谱、本机牌局数据库和用户桌面截图不随仓库发布。
- 本项目与雀魂官方无关联，供学习、复盘和允许使用助手的练习环境使用。请遵守所在平台和房间的规则。
- 项目代码采用 [MIT License](LICENSE)。第三方商标、游戏画面、依赖与原始数据各自的权利归原权利人所有。
