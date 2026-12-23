import sys

try:
    from autopublish.cli import main
except ModuleNotFoundError as e:
    if e.name not in ("yaml", "paramiko"):
        raise
    sys.exit("Something autopublish needs isn't installed here. In the autopublish folder, run:\n"
             "    bash setup.sh\n    source venv/bin/activate")

if __name__ == "__main__":
    main()
