"""Project path resolution shared with the dashboard."""
import os


def local_path(path):
    """Resolve local aliases without traversing /Volumes, including symlink aliases.

    Conservatively leave every /Volumes path unchecked: Git's list can mention an
    unavailable network checkout and inspecting it can mount or scan that share.
    """
    if not isinstance(path, str) or not path or "\0" in path:
        return None
    path = os.path.abspath(path)
    for _ in range(40):
        parts = path.split(os.sep)
        cur = os.sep
        for i, part in enumerate(parts[1:], 1):
            cur = os.path.join(cur, part)
            if cur == "/Volumes" or cur.startswith("/Volumes/"):
                return None
            if os.path.islink(cur):
                target = os.readlink(cur)
                if not os.path.isabs(target):
                    target = os.path.join(os.path.dirname(cur), target)
                path = os.path.abspath(os.path.join(target, *parts[i + 1:]))
                break
        else:
            return path
    return None
