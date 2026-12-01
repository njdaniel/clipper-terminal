#!/usr/bin/env python3
# Send keystrokes to the clipper-0b console (libvirt session). Used to drive the installer and the greeter.
"""keys.py key KEY_A [KEY_B ...]  (one chord)   |   keys.py type 'text'"""
import subprocess, sys, time
V = ["virsh", "-c", "qemu:///session", "send-key", "clipper-0b"]
SHIFT = {'!':'1','@':'2','#':'3','$':'4','%':'5','^':'6','&':'7','*':'8','(':'9',')':'0','_':'MINUS','+':'EQUAL',
         '{':'LEFTBRACE','}':'RIGHTBRACE','|':'BACKSLASH',':':'SEMICOLON','"':'APOSTROPHE','<':'COMMA','>':'DOT','?':'SLASH','~':'GRAVE'}
PLAIN = {' ':'SPACE','-':'MINUS','=':'EQUAL','[':'LEFTBRACE',']':'RIGHTBRACE','\\':'BACKSLASH',';':'SEMICOLON',"'":'APOSTROPHE',
         ',':'COMMA','.':'DOT','/':'SLASH','`':'GRAVE','\n':'ENTER','\t':'TAB'}
def send(*k): subprocess.run(V + ["--holdtime", "60"] + list(k), check=True, stdout=subprocess.DEVNULL); time.sleep(0.15)
if sys.argv[1] == "key":
    send(*sys.argv[2:])
else:
    for c in sys.argv[2]:
        if c.isalpha(): send(*(["KEY_LEFTSHIFT"] if c.isupper() else []), "KEY_" + c.upper())
        elif c.isdigit(): send("KEY_" + c)
        elif c in PLAIN: send("KEY_" + PLAIN[c])
        elif c in SHIFT: send("KEY_LEFTSHIFT", "KEY_" + SHIFT[c])
        else: raise SystemExit(f"no mapping for {c!r}")
