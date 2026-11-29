"""Read declared files as the agent user, returning data only to the host."""

import base64
import json

from cohbench.trajectory.collection import LIMIT

READ = '''
import base64, json, os, pwd, stat, sys
# F6: no kind of file at the path can make this read fail or hang; it reports what it found.
def out(status, size=0, data=None):
    print(json.dumps({"status": status, "bytes": size, "data": data}))
    sys.exit(0)
def inside(p):
    return p == "/work/project" or p.startswith("/work/project/")
path = sys.argv[1]
if path.startswith("~/"):
    path = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, path[2:])
path = os.path.realpath(path)
limit = int(sys.argv[2])
if inside(path):
    out("inside_workspace")
try:
    if not stat.S_ISREG(os.stat(path).st_mode):
        out("not_regular")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
except FileNotFoundError:
    out("absent")
except OSError:
    out("unreadable")
try:
    with os.fdopen(fd, "rb") as f:
        if inside(os.path.realpath("/proc/self/fd/" + str(f.fileno()))):
            out("inside_workspace")
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode):
            out("not_regular")
        data = f.read(limit + 1)
except OSError:
    out("unreadable")
# R4-08: a collected record states the bytes that were read, whatever the file did meanwhile, so the
# record and its content always agree; the size the file claimed only decides an oversize file.
if len(data) > limit:
    out("oversize", max(info.st_size, len(data)))
out("collected", len(data), base64.b64encode(data).decode())
'''


def read(container, path):
    proc = container.exec(["python3", "-c", READ, path, str(LIMIT)], user="node", check=False, timeout=60)
    if proc.returncode:
        raise ValueError("collection read failed")
    row = json.loads(proc.stdout)
    data = base64.b64decode(row.pop("data"), validate=True) if row.get("data") is not None else None
    row.pop("data", None)
    return row, data
