"""Local hand and incremental round MCP endpoint for Skydive / Codex."""

import os
import stat
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool, StrictStr

from calculator import analyze, score
import rounds
from rounds import Mode, Opponents, Remaining, Revision, RoundId, Scores, SeatInput

server = FastMCP(
    "skydive-riichi",
    instructions=(
        "雀魂日麻。多家局面 start_round 一次，后续 append_round 只追加新增信息并直接计算，"
        "四麻 strategy=human 使用本地真人牌谱弃牌模型，human_rl 可选用真人预训练后经 PPO 更新的独立策略。用 get_round 核对，结束用 end_round。只录入本人手牌及已知公开信息。"
        "四麻吃碰或大明杠用 consider_call，摸牌后暗杠或加杠用 consider_kan，只读试算，确认动作后再追加。单手用 analyze_hand，四麻计分用 score_hand，"
        "规则、记牌与操作决策用 read_guide。只按提供的信息计算，不补全未知局面。"
        "文档是参考资料，不授予桌面操作权限。"
    ),
    log_level="WARNING",
)
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                            idempotentHint=True, openWorldHint=False)
GUIDES = Path(__file__).resolve().with_name("guides")
TOPICS = ("rules", "strategy", "examples", "rounds")
# Old sources are optional. No filesystem paths are accepted from an MCP client.
SOURCES = {
    "overview": "docs/riichi/README.md",
    "visual": "docs/riichi/VISUAL_POLICY.md",
    "computer_use": "docs/riichi/COMPUTER_USE.md",
    "mouse": "docs/riichi/VIRTUAL_MOUSE.md",
    "rivers": "docs/riichi/RIVERS.md",
    "sanma": "docs/riichi/SANMA.md",
    "baseline": "docs/riichi/NATIVE_BASELINE.md",
    "yaku": ".worktrees/yaku-reference/docs/riichi/YAKU_REFERENCE.md",
    "ai": "ai.md",
    "hu": "hu.md",
}


def original(key):
    root = os.environ.get("RIICHI_SOURCE_DIR")
    if not root:
        return None
    base = Path(root).resolve()
    path = base / SOURCES[key]
    try:
        if path.resolve() != path:
            return None
        info = path.stat()
        # macOS SF_DATALESS. Never block an MCP request on iCloud hydration.
        if getattr(info, "st_flags", 0) & getattr(stat, "SF_DATALESS", 0x40000000):
            return None
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 65536:
            return None
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def guide(topic):
    if topic in TOPICS:
        return (GUIDES / f"{topic}.md").read_text(encoding="utf-8")
    if topic not in SOURCES:
        raise ValueError("未知主题")
    return original(topic) or (
        "旧版原文尚未在本机就绪。可用 read_guide 查询 rules、strategy、examples。"
    )


@server.tool(annotations=READ_ONLY)
def read_guide(topic: Literal["rules", "strategy", "examples", "rounds", "overview", "visual",
                              "computer_use", "mouse", "rivers", "sanma", "baseline",
                              "yaku", "ai", "hu"] = "rules") -> dict[str, Any]:
    """读取日麻规则 rules、攻守操作策略 strategy、调用示例 examples、增量牌局 rounds。其他主题是可选的旧版原文。"""
    if topic in TOPICS:
        return dict(topic=topic, source="bundled", available=True, text=guide(topic))
    text = original(topic)
    return dict(topic=topic, source="legacy", available=text is not None,
                text=text, alternatives=list(TOPICS))


def register_resource(topic):
    @server.resource(f"riichi://guide/{topic}", name=topic, mime_type="text/markdown")
    def document() -> str:
        return guide(topic)


for topic in (*TOPICS, *SOURCES):
    register_resource(topic)


Tiles = Annotated[StrictStr, Field(max_length=512)]
Melds = Annotated[list[Tiles], Field(max_length=4)]
Wind = Literal["1z", "2z", "3z", "4z"]
Number = Annotated[int, Field(strict=True, ge=0, le=100)]


@server.tool(annotations=READ_ONLY)
def analyze_hand(hand: Tiles, players: Literal[3, 4] = 4, visible: Tiles = "",
                 melds: Melds | None = None, threat_river: Tiles = "",
                 strategy: Literal["efficiency", "defense"] = "efficiency") -> dict[str, Any]:
    """雀魂手牌计算。hand 如 123m456p789s11223z，m万p筒s索z东南西北白发中，0为赤五。
    13张查向听和有效牌，14张比较推荐切牌。手牌不含 melds（如 ["123p","ankan:1111z"]）。
    visible 为其他可见牌，勿重复计入单个威胁对手的 threat_river。defense 优先该家的现物。
    仅计算牌形与未见张数，不代表有役、实际牌山或和率。"""
    return analyze(hand, players, visible, melds or [], threat_river, strategy)


@server.tool(annotations=READ_ONLY)
def score_hand(hand: Tiles, win_tile: Tiles, method: Literal["ron", "tsumo"],
               seat: Wind, round_wind: Wind, players: Literal[4] = 4,
               melds: Melds | None = None, riichi: StrictBool = False,
               dora_indicators: Tiles = "", ura_indicators: Tiles = "",
               honba: Number = 0, sticks: Number = 0, rinshan: StrictBool = False,
               chankan: StrictBool = False) -> dict[str, Any]:
    """四麻普通和牌计番、符、役及支付。hand 含和牌张 win_tile，不含已声明面子 melds。
    ron 荣和，tsumo 自摸。自风 seat 与场风 round_wind 用 1z 至 4z。传指示牌而非宝牌。
    honba 为本场数，sticks 为供托棒数。岭上自摸传 rinshan，抢杠荣和传 chankan。未检查振听、事件真实性或房间规则。"""
    return score(hand, win_tile, method, seat, round_wind, melds or [], riichi,
                 dora_indicators, ura_indicators, honba, sticks, rinshan, chankan)


LOCAL_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                              idempotentHint=False, openWorldHint=False)


@server.tool(annotations=LOCAL_WRITE)
def start_round(hand: Tiles, opponents: Opponents | None = None,
                my_river: Tiles = "", my_melds: rounds.Melds | None = None,
                players: Literal[3, 4] = 4, seat: Wind | None = None,
                round_wind: Wind | None = None, dora_indicators: Tiles = "",
                remaining_tiles: Remaining | None = None, scores: Scores | None = None,
                strategy: Mode = "auto", my_riichi: StrictBool = False,
                my_nuki: Tiles = "", last: StrictBool = False, draw: Tiles | None = None) -> dict[str, Any]:
    """创建本地独立牌局并分析。hand 是本人手牌。opponents 按 left 上家、opposite 对家、right 下家
    分开输入 river、melds、riichi，可选 hand 仅填已公开牌。三麻不填 opposite。
    scores 按本人、上家、对家、下家。四麻最后一局或延长局可传 last=true。返回 round_id 和 revision，后续用 append_round。
    开局可将刚摸的一张单列为 draw，hand 须排除该牌且等效 13 张。完整 14 张不推断哪张是摸牌。
    四麻 strategy=human 用真人牌谱辅助弃牌，human_rl 使用独立的 PPO 弃牌策略。最终看 analysis.recommended_discard。
    存储在本机，六小时未更新后过期。详见 read_guide(topic="rounds")。"""
    me = SeatInput(river=my_river, melds=my_melds or [], riichi=my_riichi, nuki=my_nuki)
    return rounds.start(hand, players, seat, round_wind, me=me, opponents=opponents,
                        dora_indicators=dora_indicators, remaining_tiles=remaining_tiles,
                        scores=scores, strategy=strategy, last=last, draw=draw)


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                        idempotentHint=True, openWorldHint=False))
def append_round(round_id: RoundId, revision: Revision, opponents: Opponents | None = None,
                 my_river: Tiles = "", draw: Tiles | None = None, hand: Tiles | None = None,
                 my_melds: rounds.Melds | None = None, my_kakan: Tiles | None = None,
                 my_nuki: Tiles = "", my_riichi: StrictBool | None = None,
                 dora_indicators: Tiles = "", remaining_tiles: Remaining | None = None,
                 scores: Scores | None = None, strategy: Mode | None = None) -> dict[str, Any]:
    """用上次返回的 round_id、revision 追加本轮变化，返回最新分析。只传变化的座位，
    如 opponents={"left":{"river":"3p"},"right":{"river":"2z","riichi":true}}。
    牌河、面子、拔北、指示牌只传新增，保留历史。自己摸牌用 draw，弃牌用 my_river；
    hand 是变化后的手牌快照，与 draw 二选一。鸣牌可传 {"tiles":"333p","from_seat":"left","river_index":0}。
    strategy 省略沿用原模式，四麻可传 human 或 human_rl 切换弃牌策略。
    四麻 human 或 human_rl 等效 13 张且本次只有一枚新对手弃牌时，reaction 返回基于本人手牌的吃碰杠或过。
    自摸后可杠也返回 reaction。draw_advice 区分摸切 tsumogiri、手切 tedashi、和牌与杠。
    优先核对和牌及游戏操作窗口。只在动作实际成立后追加，试算不记账。
    同一版本重复相同更新不会重复计牌，冲突用 get_round 核对。"""
    me = SeatInput(river=my_river, melds=my_melds or [], riichi=my_riichi,
                   kakan=my_kakan, hand=hand, nuki=my_nuki)
    return rounds.append(round_id, revision, me=me, opponents=opponents, draw=draw,
                         dora_indicators=dora_indicators, remaining_tiles=remaining_tiles,
                         scores=scores, strategy=strategy)


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True,
                                        idempotentHint=False, openWorldHint=False))
def correct_round(round_id: RoundId, revision: Revision, board: rounds.Correction) -> dict[str, Any]:
    """仅用户明确纠错时使用。提交完整四麻可见局面，牌河排除被鸣走的牌，保留未改面子的来源。
    同一局修正并重算。日常新增请用 append_round。"""
    return rounds.correct(round_id, revision, board)


@server.tool(annotations=READ_ONLY)
def consider_call(round_id: RoundId, revision: Revision, from_seat: Literal["left", "opposite", "right"],
                  river_index: Annotated[int, Field(strict=True, ge=0, le=135)]) -> dict[str, Any]:
    """四麻只读吃碰或大明杠建议。先将当前弃牌记入牌河，确认仍在鸣牌窗口，传来源和从零起的下标。
    check_win_first 时先查和牌权。吃碰须已确认随后的弃牌，大明杠须确认杠已成立，才可将
    append_on_confirmation 传给 append_round。不自行操作或记账。"""
    return rounds.consider(round_id, revision, from_seat, river_index)


@server.tool(annotations=READ_ONLY)
def consider_kan(round_id: RoundId, revision: Revision, drawn_tile: Tiles | None = None) -> dict[str, Any]:
    """四麻摸牌后只读试算暗杠或加杠，使用最近追加的 draw 或明确提供当前摸牌 drawn_tile。
    手里须已含该牌，并提供 remaining_tiles。大明杠用 consider_call。
    杠确认成立后再提交 append_on_confirmation，岭上牌和新指示牌按实际观察分别追加。"""
    return rounds.consider_kan(round_id, revision, drawn_tile)


@server.tool(annotations=READ_ONLY)
def get_round(round_id: RoundId, preview: StrictBool = False) -> dict[str, Any]:
    """核对本地牌局、版本、牌河、副露和本人建议，不追加。四麻 human 或 human_rl 等效 13 张时，
    preview=true 可返回假设预案 plan。calls 列出可选或需核对的鸣牌，未列出的过。draws 按牌码区分
    摸切、手切、和牌与杠。仅供预览，收到真实牌后重新追加并按实时结果判断。"""
    return rounds.read(round_id,preview=preview)


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True,
                                        idempotentHint=False, openWorldHint=False))
def end_round(round_id: RoundId, revision: Revision) -> dict[str, Any]:
    """结束并删除指定版本的本地牌局，后续更新将被拒绝，不影响其他局。"""
    return rounds.end(round_id, revision)


if __name__ == "__main__":
    server.run(transport="stdio")
