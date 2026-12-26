import sys

if __name__ == "__main__":
    if sys.argv[1:2] == ["--ops-plugin-runner"]:
        # 插件进程：不载入界面，出错也不弹窗
        from src.application.plugin_runner import run
        sys.exit(run(sys.argv[2:]))
    from src.utils.installation import guard_startup
    if not guard_startup():
        sys.exit(1)

from src.main import main

if __name__ == "__main__":
    sys.exit(main())
