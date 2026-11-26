"""Panel-host entrypoint (Enzonic / Pterodactyl Main File)."""
from manabot.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["run", "--host", "127.0.0.1"]))
