#!/usr/bin/env python3
"""Test of the Mac app installer's login item step (mac/v2/install.sh, step 5): an update leaves an unchanged one alone,
since registering it again makes macOS say "Delegate can run in the background" again. A throwaway home and a
stand-in launchctl: the real one is never called.

    python3 -I test_mac_login_item.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SH = open(os.path.join(ROOT, "mac", "v2", "install.sh"), encoding="utf-8").read()
STEP = SH[SH.index("# ---- 5."):SH.index('step "Opens at every login"')]
TMP = tempfile.mkdtemp()
AGENT, CALLS, LOADED = (os.path.join(TMP, n) for n in ("agent.plist", "calls", "loaded"))
fails = 0


def ok(cond, what):
    global fails
    print(("ok   " if cond else "FAIL ") + what)
    fails += not cond


def install(app="/Applications/Delegate.app"):
    open(CALLS, "w").close()
    r = subprocess.run(["/bin/sh", "-c", f'set -e\nNAME=Delegate LABEL=com.local.delegate BASE="{TMP}" APP="{app}" AGENT="{AGENT}"\n' + STEP],
                       env={"PATH": TMP + ":/usr/bin:/bin", "HOME": TMP}, capture_output=True, text=True, timeout=30)
    return r.returncode, open(CALLS).read().split()


try:
    with open(os.path.join(TMP, "launchctl"), "w") as fh:
        fh.write(f'''#!/bin/sh
echo "$1" >> "{CALLS}"
case "$1" in
  print) [ -f "{LOADED}" ] ;;
  bootstrap) touch "{LOADED}" ;;
  bootout) rm -f "{LOADED}" ;;
  kickstart) [ ! -f "{TMP}/stuck" ] ;;
esac
''')
    os.chmod(os.path.join(TMP, "launchctl"), 0o755)
    code, c = install()
    ok(code == 0 and "bootstrap" in c and os.path.isfile(AGENT), "1 a first install registers it")
    os.utime(AGENT, (1, 1))
    code, c = install()
    ok(code == 0 and "kickstart" in c and "bootstrap" not in c and "bootout" not in c and os.path.getmtime(AGENT) == 1,
       "2 an update restarts the app and leaves the login item untouched")
    ok(not os.path.exists(os.path.join(TMP, "agent.new")), "3 and leaves nothing behind")
    code, c = install("/Users/x/Applications/Delegate.app")
    ok(code == 0 and "bootstrap" in c and "/Users/x/" in open(AGENT).read(), "4 one that changed is registered again")
    os.remove(LOADED)
    code, c = install("/Users/x/Applications/Delegate.app")
    ok(code == 0 and "bootstrap" in c, "5 so is one that isn't registered")
    open(os.path.join(TMP, "stuck"), "w").close()
    code, c = install("/Users/x/Applications/Delegate.app")
    ok(code == 0 and c.index("kickstart") < c.index("bootstrap"), "6 a restart that fails falls back to registering it")
finally:
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
