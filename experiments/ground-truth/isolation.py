"""Read allowlist inherited by the CLI and every descendant (Linux Landlock)."""
import ctypes as c
import os
from pathlib import Path
import shutil


def restrict(directory, *files):
    libc = c.CDLL(None, use_errno=True)
    def checked(ret):
        if ret < 0:
            raise OSError(c.get_errno(), 'Landlock failed')
        return ret
    read_file, read_dir = 4, 8
    mask = c.c_uint64(read_file | read_dir)
    fd = checked(libc.syscall(444, c.byref(mask), 8, 0))
    paths = [*files, directory, '/usr', '/etc', '/run/systemd/resolve/stub-resolv.conf', '/dev', '/sys', '/lib','/lib64',
             Path(shutil.which('codex')).resolve().parent,
             *[p for p in (Path(os.environ['CODEX_HOME'])/name for name in ('auth.lock','auth.json.lock','models_cache.json','installation_id','tmp','plugins','cache','skills')) if p.exists()],
             Path(os.environ['CODEX_HOME'])/'auth.json']
    for path in paths:
        handle = os.open(path,os.O_PATH)
        rule = (c.c_uint64*2)(mask.value if Path(path).is_dir() else read_file,handle)
        checked(libc.syscall(445,fd,1,c.byref(rule),0))
        os.close(handle)
    checked(libc.prctl(38,1,0,0,0))
    checked(libc.syscall(446,fd,0))
    os.close(fd)
