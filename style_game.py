"""Offline four-player match engine with heterogeneous discard, call and riichi policies."""
import random
from functools import partial
from collections import Counter
from mahjong.hand_calculating.hand import HandCalculator
from mahjong.hand_calculating.hand_config import HandConfig
from mahjong.meld import Meld
from mahjong.shanten import Shanten

from calculator import counts, INDEX
from match_distribution import Match, NAMES, OPTIONS, pay, standings, exhaustive
from meld_advice import visible_call
from round_strategy import simple
from simulate import labels, LABELS, waiting
from trial_orders import trial_call, v2_order
import round_strategy
from yaku_paths import choose_call
from kan_policy import kan_options

# Profiles are simulation inputs only; none are passed to the tested player.
LINEUPS = {p: (p,)*3 for p in ("efficiency","attack","cautious","value","silent","speed","balanced")}
LINEUPS["mixed"] = ("speed","cautious","value")
OPENERS = {"speed":"speed", "selective":"selective", "finish":"finish", "river":"selective",
           "potential":"selective", "discipline":"selective", "press":"speed"}


def offline_order(profile):
    def order(state, result, threats, danger, costs, bonuses, hand, own_river):
        def key(c):
            t = c["discard"]
            i = INDEX[t]
            loss = bonuses.count(i) + int(t.startswith("0"))
            if profile == "attack":
                return (c["shanten"],-c["ukeire"],i)
            if profile == "value":
                return (c["shanten"], 6*loss - c["ukeire"], not simple(i), costs[t], i)
            if profile == "cautious" and threats:
                return (sum(danger[t][k]!="genbutsu" for k in threats),costs[t],c["shanten"],-c["ukeire"],i)
            return (c["shanten"],-c["ukeire"],loss,costs[t],i)
        result["candidates"].sort(key=key)
    return order


ORDERS = {p:offline_order(p) for p in ("attack","value","cautious")}
BASELINE = v2_order
PLANNERS = {"adaptive","wide","guarded","plain","current"}
OPENERS.update({p:p for p in PLANNERS})
OPENERS.update(plain="adaptive", current="guarded")
ENHANCED = {"river","potential","discipline","press","discard_only"} | PLANNERS
for profile in ENHANCED - {"current","discard_only"}:
    ORDERS[profile] = partial(round_strategy.order_candidates,
                             value=profile not in ("river","plain"),
                             guard=profile in ("discipline","guarded"))


NEW = {"routes","sprint","race","tactical","rush"}
HUMAN_STYLES = {"human", "human_rl"}
KAN_STYLES = HUMAN_STYLES | {"kan", "drive", "vision", "pace", "guard4", "focus", "value4", "flex4"}
NEW.update(KAN_STYLES)
ENHANCED.update(NEW)


class Table:
    def __init__(self, match, styles, wall, stats):
        self.match, self.styles, self.wall, self.stats = match, styles, wall, stats
        self.hands = [wall[13*i:13*i+13] for i in range(4)]
        self.rivers = [[] for _ in range(4)]
        self.melds = [[] for _ in range(4)]
        self.fixed = [[] for _ in range(4)]
        self.seen = [LABELS[wall[122]]]
        self.indicators = [wall[122]]
        self.kans = 0
        self.pending_dora = False
        self.rinshan = False
        self.passed = [set() for _ in range(4)]
        self.claimed = set()
        self.ready = [-1]*4
        self.ippatsu = [False]*4
        self.double = [False]*4
        self.temporary = [False]*4
        self.shanten = [Shanten.calculate_shanten(counts(labels(h))) for h in self.hands]
        self.waits = [waiting(h) if not s else set() for h,s in zip(self.hands,self.shanten)]
        self.step = -1
        self.calls = 0
        self.wind = 27 + match.round_index//4
        self.seats = [27 + (i-match.dealer)%4 for i in range(4)]
        self.last = match.round_index >= match.length-1

    def public(self, who):
        order = [(who-j)%4 for j in range(4)]
        me = labels(self.hands[who])
        board = {name:dict(hand=me if j==0 else [],river=self.rivers[i],riichi=self.ready[i]>=0,
                           melds=[{"tiles":("" if m.opened else "ankan:")+"".join(g)}
                                  for g,m in zip(self.fixed[i],self.melds[i])],
                           passed=list(self.passed[i]) if self.styles[who] in ENHANCED else [])
                 for j,(name,i) in enumerate(zip(NAMES,order))}
        scores = [self.match.scores[i] for i in order]
        state = dict(players=4,seats=board,remaining_tiles=69-self.step,scores=scores,
                     strategy="auto",dora_indicators=labels(self.indicators),seat=f"{self.seats[who]-26}z",
                     round_wind=f"{self.wind-26}z",last=self.last)
        return state, counts(me+self.seen)

    def choose(self, who):
        style = self.styles[who]
        state, known = self.public(who)
        if style in ("efficiency","silent","speed"):
            state["strategy"] = "efficiency"
        order = ORDERS.get(style, BASELINE)
        if style in NEW:
            if style in HUMAN_STYLES:
                state["strategy"] = style
                state["last_draw"] = LABELS[self.hands[who][-1]]
                style = "focus"
            a = round_strategy.evaluate(state,known,set(),policy=style)
        elif style in ("current", "discard_only"):
            a = round_strategy.evaluate(state,known,set())
        else:
            a = round_strategy.evaluate(state,known,set(),auto_order=order)
        choice = a["candidates"][0]
        # For a hand opened on all simples, don't undo the guaranteed yaku.
        if style == "speed" and self.fixed[who] and all(simple(INDEX[t]) for g in self.fixed[who] for t in g):
            choice = next((c for c in a["candidates"] if not simple(INDEX[c["discard"]])),choice)
        self.stats[who]["turns"] += 1
        if a.get("strategy")=="defense" or (style=="cautious" and a["threats"]):
            self.stats[who]["defend"] += 1
        return choice["discard"],choice["shanten"]

    def hand_value(self, who, tile, tsumo, first, rob=False):
        d = self.ready[who]>=0
        config = HandConfig(
            player_wind=self.seats[who], round_wind=self.wind, is_riichi=d,
            is_daburu_riichi=self.double[who], is_ippatsu=self.ippatsu[who], is_tsumo=tsumo,
            is_tenhou=tsumo and self.step==0 and not self.calls, is_chiihou=tsumo and self.step<4 and not self.calls
            and who!=self.match.dealer, is_haitei=tsumo and self.step==69 and not self.rinshan,
            is_rinshan=tsumo and self.rinshan, is_chankan=rob,
            is_houtei=not tsumo and self.step==69 and not rob, tsumi_number=self.match.honba if first else 0,
            kyoutaku_number=self.match.pot if first else 0, options=OPTIONS)
        tiles=self.hands[who]+[tile]+[t for m in self.melds[who] for t in m.tiles]
        value=HandCalculator.estimate_hand_value(
            tiles,tile,melds=self.melds[who],config=config,dora_indicators=self.indicators,
            ura_dora_indicators=self.wall[123:123+2*len(self.indicators):2] if d else [])
        if value.error=="no_yaku":
            return None
        if value.error:
            raise ValueError(value.error)
        return value.cost

    def claim(self, source, cut):
        face=cut//4
        chi=None
        for offset in (1,2,3):
            who=(source+offset)%4
            style=self.styles[who]
            if (style not in OPENERS and style not in NEW) or self.ready[who]>=0:
                continue
            if style in KAN_STYLES and sum(t//4==face for t in self.hands[who])==3:
                state,known = self.public(who)
                option = kan_options(state,known,discard=LABELS[cut])
                if option["action"]=="daiminkan":
                    return who,option
            if self.shanten[who]<=0:
                continue
            if (offset!=1 or face>=27) and sum(t//4==face for t in self.hands[who])<2:
                continue
            if style in NEW:
                state,known=self.public(who)
                proposal=choose_call(state,known,NAMES[offset],LABELS[cut],
                                     "focus" if style in HUMAN_STYLES else style)
            elif style in PLANNERS:
                state,known=self.public(who)
                proposal=visible_call(state,known,NAMES[offset],LABELS[cut],OPENERS[style])
            else:
                proposal=self.simple_call(who,cut,offset,style)
            if proposal:
                if proposal["action"]=="pon":
                    return who,proposal
                chi=who,proposal
        return chi

    def simple_call(self,who,cut,offset,style):
        fixed=self.fixed[who]
        hold=labels(self.hands[who])
        lead=self.match.scores[who]-max(x for j,x in enumerate(self.match.scores) if j!=who)
        bonus=round_strategy.dora(self.wall[122]//4,4)
        return trial_call(hold,fixed,LABELS[cut],offset==1,{31,32,33,self.seats[who],self.wind},
                           self.shanten[who],any(t>=0 for t in self.ready),OPENERS[style],self.last,lead,
                           sum(INDEX[t]==bonus or t.startswith("0") for t in hold))

    def take(self, who, label):
        hand=self.hands[who]
        idx=next(i for i,t in enumerate(hand) if LABELS[t]==label)
        return hand.pop(idx)

    def declare(self, who):
        style = self.styles[who]
        if style=="silent" or (style=="cautious" and (self.step>52 or max(self.ready)>=0)):
            self.stats[who]["dama"]+=1
            return
        self.ready[who]=self.step
        self.ippatsu[who]=True
        self.double[who]=self.step<4 and not self.calls
        self.match.scores[who]-=1000
        self.match.pot+=1
        self.stats[who]["riichi"]+=1

    def reveal(self):
        face = self.wall[122+2*len(self.indicators)]
        self.indicators.append(face)
        self.seen.append(LABELS[face])
        self.pending_dora = False

    def ron(self, who, cut, rob=None):
        winners = []
        for offset in (1,2,3):
            other = (who+offset)%4
            if (cut//4 not in self.waits[other] or self.temporary[other] or
                    any(INDEX[t] in self.waits[other] for t in self.rivers[other])):
                continue
            if rob == "ankan" and Shanten.calculate_shanten_for_kokushi_hand(
                    counts(labels(self.hands[other]+[cut]))) != -1:
                continue
            cost = self.hand_value(other,cut,False,not winners,rob is not None)
            if cost:
                pay(self.match,other,who,cost)
                self.stats[other]["ron"] += 1
                if rob:
                    self.stats[other]["chankan"] += 1
                winners.append(other)
            else:
                self.temporary[other] = True
        if winners:
            self.stats[who]["deal_in"] += 1
            return ("ron","double_ron","triple_ron")[len(winners)-1],self.match.dealer in winners

    def declare_kan(self, who, proposal, source=None, cut=None):
        kind = proposal["action"]
        if self.pending_dora:
            self.reveal()
        if kind != "daiminkan":
            target = next(t for t in self.hands[who] if LABELS[t]==proposal["tile"])
            robbed = self.ron(who,target,kind)
            if robbed:
                return robbed
        taken = [self.take(who,t) for t in proposal["consume"]]
        self.seen.extend(labels(taken))
        if kind == "kakan":
            pos = next(j for j,m in enumerate(self.melds[who])
                       if m.type==Meld.PON and m.tiles[0]//4==taken[0]//4)
            old = self.melds[who][pos]
            added = sorted(list(old.tiles)+taken)
            self.melds[who][pos] = Meld(Meld.KAN,added,opened=True,called_tile=old.called_tile,
                                         who=who,from_who=old.from_who)
            self.fixed[who][pos] = labels(added)
        else:
            full = sorted(taken + ([cut] if cut is not None else []))
            self.melds[who].append(Meld(Meld.KAN,full,opened=source is not None,
                                          called_tile=cut,who=who,from_who=source))
            self.fixed[who].append(labels(full))
            if source is not None:
                self.claimed.add(source)
        self.stats[who][kind] += 1
        self.ippatsu = [False]*4
        self.calls += 1
        self.kans += 1
        if kind == "ankan":
            self.reveal()
        else:
            self.pending_dora = True
        self.shanten[who] = proposal["shanten_before_rinshan"]
        self.waits[who] = waiting(self.hands[who]) if not self.shanten[who] else set()

    def maybe_kan(self, who, drawn):
        if self.styles[who] not in KAN_STYLES or self.step>=69:
            return None
        faces = Counter(t//4 for t in self.hands[who])
        if max(faces.values()) < 4 and not any(
                m.type==Meld.PON and faces[m.tiles[0]//4] for m in self.melds[who]):
            return None
        state, known = self.public(who)
        option = kan_options(state,known,drawn=LABELS[drawn])
        return option if option["action"] in ("ankan","kakan") else None

    def run(self):
        who = self.match.dealer
        pending = None
        replacement = False
        while self.step<69:
            self.temporary[who] = False
            if pending:
                discard,sh = pending
                pending = None
            else:
                self.step += 1
                self.rinshan = replacement
                # A replacement uses one of the four dead-wall tiles and shortens the live wall.
                tile = self.wall[136-self.kans] if replacement else self.wall[52+self.step-self.kans]
                replacement = False
                if tile//4 in self.waits[who]:
                    cost = self.hand_value(who,tile,True,True)
                    if cost:
                        pay(self.match,who,who,cost)
                        self.stats[who]["tsumo"] += 1
                        if self.rinshan:
                            self.stats[who]["rinshan"] += 1
                        return "tsumo",who==self.match.dealer
                self.hands[who].append(tile)
                option = self.maybe_kan(who,tile)
                if option:
                    result = self.declare_kan(who,option)
                    if result:
                        return result
                    replacement = True
                    continue
                if self.ready[who]>=0 or tile//4 in self.waits[who]:
                    discard,sh = LABELS[tile],0
                else:
                    discard,sh = self.choose(who)
            cut = self.take(who,discard)
            self.rivers[who].append(discard)
            self.seen.append(discard)
            self.ippatsu[who] = False
            if self.pending_dora:
                self.reveal()
            result = self.ron(who,cut)
            if result:
                return result
            if self.kans==4 and sum(any(len(g)==4 for g in row) for row in self.fixed)>1:
                return "four_kans",True
            for j,r in enumerate(self.ready):
                if r>=0 and who!=j:
                    self.passed[j].add(discard)
            if self.ready[who]<0:
                self.shanten[who] = sh
                self.waits[who] = waiting(self.hands[who]) if sh==0 else set()
                closed = not any(m.opened for m in self.melds[who])
                if self.waits[who] and closed and self.step<=65 and self.match.scores[who]>=1000:
                    self.declare(who)
            if min(self.ready)>=0:
                return "four_riichi",True
            if self.step==3 and not self.calls and 27<=cut//4<=30 and all(r[0]==discard for r in self.rivers):
                return "four_winds",True
            call = self.claim(who,cut) if self.step<69 else None
            if call is None:
                who = (who+1)%4
                continue
            source = who
            who,proposal = call
            if proposal["action"]=="daiminkan":
                self.declare_kan(who,proposal,source,cut)
                replacement = True
                continue
            taken = [self.take(who,t) for t in proposal["consume"]]
            self.seen.extend(labels(taken))
            self.melds[who].append(Meld(proposal["action"],sorted(taken+[cut]),opened=True,
                                          called_tile=cut,who=who,from_who=source))
            self.fixed[who].append(labels(sorted(taken+[cut])))
            self.stats[who][proposal["action"]] += 1
            if self.styles[who] in NEW:
                self.stats[who]["route_"+proposal["yaku_route"]] += 1
            self.claimed.add(source)
            self.calls += 1
            self.ippatsu = [False]*4
            pending = proposal["discard"],proposal["shanten"]
        rows=[[] if i in self.claimed else [4*INDEX[t] for t in river] for i,river in enumerate(self.rivers)]
        return exhaustive(self.match,self.waits,rows)


def match_game(length, seed, hero, opponents, profile):
    if profile not in {"baseline","discard_only",*OPENERS,*NEW}:
        raise ValueError(f"Unknown strategy: {profile}")
    styles=[profile]*4
    for j,opponent in enumerate(opponents,1):
        styles[(hero+j)%4]=opponent
    stats=[Counter() for _ in range(4)]
    match=Match(length)
    for hand_count in range(1,201):
        # Align independent shuffled walls on round index and honba, even if prior actions diverge.
        rng=random.Random(f"{seed}/{match.round_index}/{match.honba}")
        wall=list(range(136))
        rng.shuffle(wall)
        event,repeat=Table(match,styles,wall,stats).run()
        abort=event in ("four_riichi","four_winds","four_kans")
        end=match.advance(repeat,abort or event in ("draw","nagashi"),abort)
        if end:
            assert sum(match.scores)==100000
            return dict(rank=standings(match.scores).index(hero)+1, scores=match.scores,
                        hands=hand_count,stats=stats)
    raise RuntimeError(seed)
