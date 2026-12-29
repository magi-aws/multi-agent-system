"""Linux child bootstrap. Set limits after fork, outside the threaded worker."""
import os
import resource
import sys

if __name__ == "__main__":
    for kind, limit in ((resource.RLIMIT_AS, 3 * 1024**3), (resource.RLIMIT_CPU, 35),
                        (resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 1024**3)):
        resource.setrlimit(kind, (limit, limit))
    os.execv(sys.argv[1], sys.argv[1:])
