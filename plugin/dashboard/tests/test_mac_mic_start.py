#!/usr/bin/env python3
"""Test that a microphone that can't start doesn't end the Mac app (mac/macos/AudioRecorder.swift, guarded()):
AVAudioEngine raises Objective-C exceptions, which Swift can't catch, e.g. when the mic changes while it starts.
Builds the recorder's own code with a small main and gives AVAudioEngine the calls it raises on. Uses the engine's
mixer, never a microphone: nothing is recorded and no permission is asked. Needs a Mac with swiftc (else skipped).

    python3 -I test_mac_mic_start.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

MAC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "mac")
SH = open(os.path.join(MAC, "v2", "install.sh"), encoding="utf-8").read()
SRC = open(os.path.join(MAC, "macos", "AudioRecorder.swift"), encoding="utf-8").read()
MAIN = '''
@main struct MicStartTest {
    static func main() {
        let engine = AVAudioEngine(), node = engine.mainMixerNode
        let has = node.outputFormat(forBus: 0)
        func tap() -> String {   // a second one on the same bus raises
            do { try guarded("tap") { node.installTap(onBus: 0, bufferSize: 4096, format: has) { _, _ in } }; return "ok" }
            catch { return "caught \\(error)" }
        }
        if CommandLine.arguments.contains("unguarded") {
            signal(SIGABRT) { _ in _exit(99) }   // no macOS crash report from the test
            for _ in 0..<2 { node.installTap(onBus: 0, bufferSize: 4096, format: has) { _, _ in } }
        }
        print("first:", tap())
        for _ in 0..<50 { _ = tap() }
        print("second:", tap())
        node.removeTap(onBus: 0)
        print("after:", tap())
        do { try guarded("start") { throw AudioError("no such device", -1) } } catch { print("swift error:", error) }
        print("value:", (try? guarded("value") { 7 }) ?? 0)
    }
}
'''
fails = 0


def ok(cond, what):
    global fails
    print(("ok   " if cond else "FAIL ") + what)
    fails += not cond


ok(re.search(r"^HASH=.*ObjCCatch\.m", SH, re.M) and re.search(r"^\s*clang .*ObjCCatch\.m", SH, re.M)
   and re.search(r'Transcriber\.swift" "\$BUILD/ObjCCatch\.o"', SH), "1 install.sh builds ObjCCatch.m into the app")
bare = [l.strip() for l in SRC.splitlines() if re.search(r"\.installTap\(|engine\.start\(\)", l) and "guarded(" not in l]
ok(not bare, "2 every tap and engine start is guarded" + "".join("\n       " + l for l in bare))
if sys.platform != "darwin" or not shutil.which("swiftc"):
    print("skip 3-7: needs a Mac with swiftc")
    sys.exit(1 if fails else 0)
TMP = tempfile.mkdtemp()
try:
    one, obj, app = (os.path.join(TMP, n) for n in ("Test.swift", "ObjCCatch.o", "test"))
    with open(one, "w", encoding="utf-8") as fh:   # one file, so the test can reach the recorder's private guarded()
        fh.write(SRC + MAIN)
    subprocess.run(["clang", "-c", "-O2", "-fobjc-arc", "-o", obj, os.path.join(MAC, "macos", "ObjCCatch.m")], check=True)
    subprocess.run(["swiftc", "-O", "-swift-version", "5", "-parse-as-library", "-suppress-warnings", "-o", app, one,
                    os.path.join(MAC, "macos", "Transcriber.swift"), obj], check=True)
    r = subprocess.run([app], capture_output=True, text=True, timeout=60)
    out = dict(l.split(": ", 1) for l in r.stdout.splitlines() if ": " in l)
    ok(r.returncode == 0, "3 the app survives AVAudioEngine's exceptions")
    ok(out.get("first") == "ok" and out.get("second", "").startswith("caught tap: com.apple.coreaudio.avfaudio"),
       "4 an exception becomes an error that says what happened")
    ok(out.get("after") == "ok", "5 and the next try can work")
    ok(out.get("swift error") == "no such device (OSStatus -1)" and out.get("value") == "7", "6 ordinary errors and results pass through")
    r = subprocess.run([app, "unguarded"], capture_output=True, text=True, timeout=60)
    ok(r.returncode == 99, "7 the same call without guarded() does end it")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
