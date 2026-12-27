"""Stands in for helpers/bridge.ps1 in the tests: fake_helper.py <behaviour> <marker file>.

Only the first process misbehaves; it creates the marker, and a restarted one answers normally.
Every process adds "started" to the marker, and "bios <type> <byte>" for each command it carried out."""
import json
import os
import sys
import time

behaviour, marker = sys.argv[1], sys.argv[2]
if os.path.exists(marker):
    behaviour = "ok"
with open(marker, "a") as f:
    f.write("started\n")


def send(obj):
    sys.stdout.buffer.write(json.dumps(obj).encode() + b"\n")
    sys.stdout.buffer.flush()


if behaviour == "dead_start":
    time.sleep(60)
if behaviour == "slow_start":
    time.sleep(1)
if behaviour == "no_start":
    send({"id": 0, "ok": False, "error": "init: no such class"})
    sys.exit(1)
send({"id": 0, "ok": True})

for n, line in enumerate(sys.stdin, 1):
    request = json.loads(line)
    if request["op"] == "exit":
        with open(marker, "a") as f:
            f.write("exit\n")
        break
    if behaviour == "exit":
        sys.exit(1)
    if behaviour == "hang":
        time.sleep(60)
    if behaviour == "flood":
        while True:
            print("WARNING: noise", flush=True)
    if behaviour == "slow":
        time.sleep(0.25)
    if behaviour == "late" and n == 1:
        time.sleep(0.8)
    if behaviour == "noise":
        sys.stdout.buffer.write(b"WARNING: \xff\xfe\n[1]\n\n7\n")
        send({"id": request["id"] - 1, "ok": True, "rc": 9, "temps": {"cpu.cpu_package": 1.0}, "extra": {}})
        send({"ok": True})
    if request["op"] == "bios":
        with open(marker, "a") as f:
            f.write("bios 0x%02X %d\n" % (request["type"], request["data"][0]))
    reply = {"id": request["id"], "ok": True}
    if behaviour == "error":
        reply = {"id": request["id"], "ok": False, "error": "sensor broke"}
    elif behaviour == "wrong_types":
        reply.update(rc="0", temps=[], extra=None)
    elif behaviour != "empty" and request["op"] == "sample":
        # the id in the value shows which request the answer belongs to
        reply.update(temps={"cpu.cpu_package": 50.0 + request["id"]}, extra={"load.cpu.cpu_total": 7})
    elif behaviour != "empty":
        reply.update(rc=0, data=[request["type"], request["id"], 0, 0] if request["out"] else None)
    send(reply)
    if behaviour == "exit_after":
        sys.exit(1)
