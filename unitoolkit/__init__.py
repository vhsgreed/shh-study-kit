__version__ = "0.9.0"


def _load_env_file():
    """Read KEY=VALUE lines from ~/.config/unitoolkit/env into os.environ.

    The toolkit's settings (LADOK_AUTOLOGIN, UNITOOLKIT_GROUP, KOHA_PROXY, ...) used to live only
    in the MCP host's config, which an agent may not be allowed to edit, and which the CLI and cron
    scripts never see. This file is the toolkit's own: the CLI, the MCP server and the cron jobs
    all read it. Values already in the environment win, so a host or a test can still override.
    UNITOOLKIT_ENV_FILE points elsewhere; set it to an empty string to read nothing.
    No secrets here: credentials stay in ~/.secrets/, referenced by path.
    """
    import os
    from pathlib import Path
    path = os.environ.get('UNITOOLKIT_ENV_FILE', str(Path.home() / '.config' / 'unitoolkit' / 'env'))
    if not path:
        return
    try:
        lines = Path(path).read_text(encoding='utf-8').splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, _, value = line.partition('=')
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


_load_env_file()
