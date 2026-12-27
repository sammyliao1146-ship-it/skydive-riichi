"""Offline acceptance test of the installed app's exact stdin -> MCP -> reply path."""
import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import time


def read_result(process):
    line=process.stdout.readline()
    if not line.strip():
        raise RuntimeError(f"App exited before its MCP response, status {process.wait(timeout=5)}")
    return json.loads(line)


def run(app, skill, rounds, launches=20):
    if min(rounds, launches) < 1:
        raise ValueError("rounds and launches must be positive")
    js = re.findall(r"```json\n(.*?)\n```",(skill/"references/direct.md").read_text(),re.S)
    first, second = map(json.loads,js)
    executable = app/"Contents/MacOS/TableAssistant"
    for script in ("local_human.py","river_delta.py"):
        assert (app/"Contents/Resources"/script).read_bytes() == (skill/"scripts"/script).read_bytes()
    result = {}
    timings = {"cold":[],"open":[],"append":[],"reaction":[],"preview":[],"draw":[]}
    cmd = [str(executable), "--check-local"]
    probe_hand = dict(hand="12356m456p78s1123z", seat="2z", round_wind="1z")
    for _ in range(launches - 1):
        start = time.perf_counter()
        with subprocess.Popen(cmd, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as cold:
            cold.stdin.write(json.dumps(probe_hand)+"\n")
            cold.stdin.flush()
            response = read_result(cold)
            timings["cold"].append((time.perf_counter()-start)*1000)
            assert response["ok"] and response["discard"] == "3z" and response["baseline"] == "2z"
            assert response["model"] == "jade-throne-2019-v2"
            cold.stdin.close()
            assert cold.wait(timeout=5)==0
    boot = time.perf_counter()
    with subprocess.Popen(cmd,text=True,
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        def check(data, *, ok=True, sample=None):
            start = time.perf_counter()
            proc.stdin.write(json.dumps(data,ensure_ascii=False)+"\n")
            proc.stdin.flush()
            response = read_result(proc)
            if sample:
                timings[sample].append((time.perf_counter()-start)*1000)
            assert response["ok"] == ok, response
            return response

        probe = check(probe_hand)
        timings["cold"].append((time.perf_counter()-boot)*1000)
        assert probe["model"]=="jade-throne-2019-v2"
        assert probe["discard"]=="3z" and probe["baseline"]=="2z" and probe["reason"]=="rerank"
        result["probe"]={k:probe[k] for k in ("model","tool","summary","baseline","discard")}
        turn = check(dict(my_river="3z", draw="7s",
                          opponents=dict(left=dict(river="4m"),opposite=dict(river="6m"),right=dict(river="2z"))))
        assert turn["revision"] == 1 and turn["model"] == probe["model"] and turn["discard"] == "2z"
        assert turn["draw_advice"]==dict(action="tedashi",drawn_tile="7s",discard="2z")
        assert "摸到七索，手切南" in turn["summary"]
        assert turn["river_lengths"] == dict(me=1, left=1, opposite=1, right=1)
        assert check(dict(op="get"))["hand"] == "1m2m3m5m6m4p5p6p7s8s1z1z2z7s"
        check({"op":"end"})
        for _ in range(rounds):
            opened = check(first,sample="open")
            assert opened["model"]==probe["model"] and opened["revision"]==0 and opened["discard"]=="3z"
            after = check(second,sample="append")
            assert after["model"]==probe["model"] and after["revision"]==1 and after["discard"]=="2z"
            assert after["river_lengths"]==dict(me=3,left=4,opposite=3,right=3)
            assert check({"op":"end"})["revision"] is None
        result["boxes"] = [opened["summary"], after["summary"]]
        check(first)
        check(second)
        check(second,ok=False)
        check(dict(draw="?",my_river="2z"),ok=False)
        check(dict(strategy="auto",draw="4m",my_river="2z"),ok=False)
        check(dict(revision=0,draw="4m",my_river="2z"),ok=False)
        assert check(dict(op="get"))["revision"]==1
        assert check(dict(boxes=second["boxes"]))["revision"]==1
        check(dict(op="end"))
        # Replay the two UI modes through the exact signed application bundle.
        boxes={s:{"river":"无","melds":"无"} for s in ("left","opposite","right")}
        watch={"marks":{s:[] for s in boxes},"ready":[]}
        observation=dict(boxes=boxes,watch=watch)
        assert check(dict(**probe_hand,**observation))["revision"]==0
        boxes["left"]["river"]="4m"
        watch["ready"]=["left"]
        observed=check(observation)
        assert observed["revision"]==1 and "上家立直" in observed["caution"]
        assert "上家 筋" in observed["risk_rows"]["1m"] and "3z" in observed["risky"]
        assert check(observation)["revision"]==1
        added=check(dict(increment=True,revision=1,boxes={"left":{"river":"4m"}}))
        assert added["current"]["left.river"]=="4m4m" and added["revision"]==2
        boxes["left"]["river"]="44m"
        assert check(observation)["revision"]==2
        corrected={**added["current"],"left.river":"9m","hand":"12356m456p78s1124z"}
        fix=check(dict(op="correct",current=corrected,revision=2))
        assert fix["revision"]==3 and fix["current"]["hand"].endswith("4z")
        check(dict(op="correct",current={**corrected,"hand":"2m"},revision=3),ok=False)
        assert check(dict(op="get"))["current"]==fix["current"]
        check(dict(op="end"))
        result["watch"]="stable snapshot, manual append, risk, correction and rollback passed"
        result["reactions"]={}
        for i in range(rounds):
            hand,action,consume=(("56p","chi",["5p","6p"]),("77p","pon",["7p","7p"]))[i%2]
            idle=check(dict(hand=hand+"345m456s66m239s"),sample="preview")
            assert "等待摸牌" not in idle["summary"] and not idle.get("pending")
            assert idle["plan"]["revision"]==0 and idle["plan"]["hypothetical"]
            assert len(idle["plan"]["draws"])==37
            predicted=next(row for row in idle["plan"]["calls"] if row["from_seat"]=="left" and row["tile"]=="7p")
            assert predicted["action"]==action and "append_on_confirmation" not in predicted
            turn=check(dict(opponents={"left":{"river":"7p"}}),sample="reaction")
            event=turn["reaction"]
            assert event["action"]==action and event["consume"]==consume and event["discard"]=="9s"
            assert event["revision"]==1 and event["river_index"]==0 and event["automatic"]
            assert not turn["current"]["me.melds"] and not turn["current"]["me.river"]
            result["reactions"][action]=turn["summary"]
            approval=dict(op="confirm",decision_id=event["id"],revision=1)
            check(dict(op="confirm"),ok=False)
            check(dict(approval,decision_id="old"),ok=False)
            recorded=check(approval)
            assert recorded["claimed"]==1 and recorded["current"]["me.river"]=="9s"
            assert recorded["current"]["left.river"]==""
            check(approval,ok=False)
            check(dict(op="end"))
        result["draw_examples"]={}
        for i in range(rounds):
            tile,kind,cut=(("9s","tsumogiri","9s"),("4p","tedashi","9s"))[i%2]
            preview=check(dict(hand="56p345m456s66m239s"))
            before=check(dict(op="plan",revision=0))
            assert before["plan"]==preview["plan"] and before["revision"]==0
            real=check(dict(draw=tile,revision=0),sample="draw")
            assert real["draw_advice"]==before["plan"]["draws"][tile]
            assert real["draw_advice"]==dict(action=kind,drawn_tile=tile,discard=cut)
            assert real["revision"]==1 and not real["current"]["me.river"] and "plan" not in real
            result["draw_examples"][kind]=real["summary"]
            check(dict(op="plan",revision=0),ok=False)
            check(dict(op="end"))
        fresh=check(dict(hand="56p345m456s66m239s",draw="4z"))
        assert "摸到北，摸切北" in fresh["summary"] and fresh["revision"]==0
        check(dict(op="end"))
        check(dict(hand="56p345m456s66m239s"))
        other=check(dict(opponents={"opposite":{"river":"7p"}}))
        assert other["action"]=="pass" and not other["pending"]
        assert "对家打七筒，过" in other["summary"] and "plan" not in other
        assert check(dict(op="plan",revision=1))["plan"]["revision"]==1
        assert check(dict(op="dismiss",revision=1,decision_id=other["reaction"]["id"]))["revision"]==1
        check(dict(op="end"))
        for action,opening,delta in [
            ("daiminkan",dict(hand="555z123456m78p22s"),dict(opponents={"right":{"river":"5z"}})),
            ("ankan",dict(hand="111z123456m78p22s"),dict(draw="1z")),
            ("kakan",dict(hand="123456m78p22s",my_melds=["555z"]),dict(draw="5z"))]:
            check(opening)
            assert check(delta)["action"]=="need_remaining_tiles"
            turn=check(dict(remaining_tiles=31))
            assert turn["action"]==action and turn["pending"]
            result["reactions"][action]=turn["summary"]
            recorded=check(dict(op="confirm",revision=2,decision_id=turn["reaction"]["id"]))
            assert not recorded["current"]["me.river"] and recorded["revision"]==3
            assert "牌形已完成" in check(dict(draw="6p",remaining_tiles=30))["summary"]
            check(dict(op="end"))
        check(dict(op="call",from_seat="right"),ok=False)
        check(dict(op="start",hand="123m456p78s1155z9p",opponents={"right":{"river":"3s5z"}},
                   seat="2z",round_wind="1z",remaining_tiles=38))
        call = check(dict(op="call",from_seat="right"))
        assert call["action"]=="pon" and call["pending"] and call["revision"]==0
        assert check(dict(op="confirm"))["revision"]==1
        check(dict(op="confirm"),ok=False)
        check(dict(op="end"))
        check(dict(hand="1111z123456m78p22s",remaining_tiles=31))
        assert check(dict(op="kan",drawn_tile="1z"))["action"]=="ankan"
        assert check(dict(op="confirm"))["revision"]==1
        assert "牌形已完成" in check(dict(draw="6p",remaining_tiles=30))["summary"]
        check(dict(op="end"))
        check(dict(players=3,hand="19m456p789s112233z"),ok=False)
        check(dict(op="run_command"),ok=False)
        assert "1300" in check(dict(op="score",hand="123m456p789s11222z",win_tile="2z",
                                    method="ron",seat="2z",round_wind="1z"))["summary"]
        proc.stdin.close()
        assert proc.wait(timeout=5)==0
    result["transport"]="macOS app --check-local / bundled client / MCP stdio"
    result["cold_first_ms"]=round(timings["cold"][0],3)
    for name,values in timings.items():
        p90=sorted(values)[math.ceil(.90*len(values))-1]
        result[name]=dict(n=len(values),p90_ms=round(p90,3),max_ms=round(max(values),3))
        assert p90<1000, (name, result[name])
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app",type=Path,default=Path.home()/"Desktop/雀魂助手.app")
    parser.add_argument("--skill",type=Path,default=Path.home()/".codex/skills/skydive-play-riichi")
    parser.add_argument("--rounds",type=int,default=50)
    parser.add_argument("--launches",type=int,default=20)
    args=parser.parse_args()
    print(json.dumps(run(args.app,args.skill,args.rounds,args.launches),indent=2,ensure_ascii=False))
